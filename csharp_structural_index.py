"""Compact structural evidence for exact, unresolved C# comparison positions.

The five facets are syntax evidence, not semantic binding. Build from a verified
comparison; queries read the resulting JSON only, without reparsing source.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re

from csharp_syntax import parse_source, source_position
from csharp_preprocessor import preprocess


SCOPES = {'block', 'switch_section', 'switch_body', 'switch_statement', 'foreach_statement',
          'for_statement', 'using_statement', 'fixed_statement', 'catch_clause',
          'lambda_expression', 'anonymous_method_expression', 'local_function_statement',
          'method_declaration', 'constructor_declaration', 'accessor_declaration',
          'class_declaration', 'struct_declaration', 'record_declaration', 'interface_declaration'}
CONTROL_STATEMENTS = {'if_statement', 'while_statement', 'do_statement', 'lock_statement',
                      'try_statement', 'checked_statement', 'unsafe_statement'}
FUNCTIONS = {'method_declaration', 'constructor_declaration', 'local_function_statement',
             'lambda_expression', 'anonymous_method_expression', 'indexer_declaration'}
VALUE_TYPES = {'bool', 'byte', 'sbyte', 'char', 'short', 'ushort', 'int', 'uint', 'long',
               'ulong', 'float', 'double', 'decimal', 'nint', 'nuint'}


def ancestors(node):
    while node is not None:
        yield node
        node = node.parent


def nodes(root):
    pending = [root]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(node.named_children))


def text_of(raw, codec, node):
    return raw[node.start_byte:node.end_byte].decode(codec) if node is not None else None


def field(node, name):
    return node.child_by_field_name(name) if node is not None else None


def nearest(node, kinds):
    return next((n for n in ancestors(node) if n.type in kinds), None)


def receiver_of(node):
    parent = node.parent
    if parent is not None and parent.type == 'generic_name':
        parent = parent.parent
    if parent is not None and parent.type == 'member_access_expression' and field(parent, 'name') in (node, node.parent):
        return field(parent, 'expression'), 'member'
    if parent is not None and parent.type == 'member_binding_expression':
        conditional = nearest(parent.parent, {'conditional_access_expression'})
        return field(conditional, 'condition'), 'conditional'
    if parent is not None and parent.type == 'assignment_expression' and field(parent, 'left') == node:
        container = parent.parent
        if container is not None and container.type == 'initializer_expression':
            creation = container.parent
            if creation is not None and creation.type in ('object_creation_expression', 'implicit_object_creation_expression'):
                return creation, 'object_initializer'
    return None, 'unqualified'


def receiver_root(node):
    depth = 0
    while node is not None and node.type in ('member_access_expression', 'element_access_expression',
                                              'invocation_expression', 'conditional_access_expression',
                                              'parenthesized_expression'):
        depth += 1
        node = (field(node, 'expression') or field(node, 'function') or field(node, 'condition') or
                (node.named_children[0] if node.type == 'parenthesized_expression' and node.named_children else None))
    return node, depth


def scope_inventory(all_nodes, raw, codec):
    result = defaultdict(list)
    for node in all_nodes:
        name, typ, scope, evidence, initializer = None, None, None, None, None
        if node.type == 'variable_declarator' and node.parent is not None:
            name, typ = field(node, 'name'), field(node.parent, 'type')
            # Fields are visible regardless of order; local declarations are not.
            declaration = node.parent.parent
            if declaration is not None and declaration.type == 'field_declaration':
                scope = nearest(declaration.parent, {'class_declaration', 'struct_declaration', 'record_declaration'})
                evidence = 'field'
            else:
                scope, evidence = nearest(node.parent, SCOPES), 'local'
            initializer = next((c for c in node.named_children if c != name), None)
        elif node.type == 'parameter':
            name, typ = field(node, 'name'), field(node, 'type')
            scope, evidence = nearest(node.parent, FUNCTIONS), 'parameter'
        elif node.type == 'foreach_statement':
            name, typ = field(node, 'left'), field(node, 'type')
            scope, evidence, initializer = field(node, 'body'), 'foreach', field(node, 'right')
        elif node.type == 'declaration_pattern':
            name, typ = field(node, 'name'), field(node, 'type')
            scope, evidence = nearest(node.parent, SCOPES), 'pattern_candidate'
        elif node.type == 'implicit_parameter':
            name, scope, evidence = node, nearest(node.parent, FUNCTIONS), 'implicit_parameter'
        if name is None or name.type not in ('identifier', 'implicit_parameter') or scope is None:
            continue
        result[text_of(raw, codec, name)].append((name, typ, scope, evidence, initializer))
    return result


def lexical_candidate(index, root, anchor, raw, codec, file):
    if root is None or root.type != 'identifier':
        return {'evidence': 'unknown'}
    candidates = [row for row in index.get(text_of(raw, codec, root), ())
                  if row[2].start_byte <= anchor.start_byte < row[2].end_byte and
                  (row[3] in ('field', 'parameter', 'implicit_parameter') or row[0].start_byte < anchor.start_byte)]
    if not candidates:
        return {'evidence': 'unknown'}
    size = min(row[2].end_byte - row[2].start_byte for row in candidates)
    nearest_rows = [row for row in candidates if row[2].end_byte - row[2].start_byte == size]
    if len(nearest_rows) != 1:
        return {'evidence': 'ambiguous_lexical_candidate'}
    name, typ, _, evidence, initializer = nearest_rows[0]
    declared = text_of(raw, codec, typ)
    position = source_position(raw, name, codec, file)
    # This records syntax, not a resolution (patterns, flow and overloads may differ).
    return {'evidence': evidence + '_candidate', 'declared': declared,
            'mode': 'implicit' if declared == 'var' or declared is None else 'explicit',
            'initializer_kind': initializer.type if initializer is not None else None,
            'declaration': [position['line'], position['column']]}


def argument_facet(call, raw, codec):
    arguments = field(call, 'arguments') or field(call, 'subscript')
    if arguments is None:
        return {'count': None, 'items': []}
    items = []
    for node in arguments.named_children:
        if node.type != 'argument':
            continue
        name = field(node, 'name')
        mode = next((c.type for c in node.children if c.type in ('ref', 'out', 'in')), None)
        expr = next((c for c in reversed(node.named_children) if c != name), None)
        items.append({'name': text_of(raw, codec, name), 'mode': mode,
                      'expression_kind': expr.type if expr is not None else None})
    return {'count': len(items), 'items': items}


def facets(anchor, call, raw, codec, file, inventory, block_counts=None):
    receiver, form = receiver_of(anchor)
    if call is not None and call.type == 'element_access_expression':
        receiver, form = field(call, 'expression'), 'indexer'
    root, depth = receiver_root(receiver)
    typ = lexical_candidate(inventory, root, anchor, raw, codec, file)
    if form == 'object_initializer':
        typ = {'evidence': 'object_creation_syntax', 'declared': text_of(raw, codec, field(receiver, 'type')),
               'mode': 'explicit' if field(receiver, 'type') is not None else 'implicit'}
    declared = typ.get('declared')
    typ['category'] = ('value' if declared in VALUE_TYPES else 'reference' if declared in ('string', 'object')
                       else 'unknown')
    parents = list(ancestors(anchor.parent))
    statement = next((n for n in parents if n.type.endswith('_statement')), None)
    block = next((n for n in parents if n.type == 'block'), None)
    if block is None:
        block_count = None
    elif block_counts is None:
        block_count = sum(c.type.endswith('_statement') for c in block.named_children)
    else:
        if block.id not in block_counts:
            block_counts[block.id] = sum(c.type.endswith('_statement') for c in block.named_children)
        block_count = block_counts[block.id]
    return {
        'argument': argument_facet(call, raw, codec),
        'expression': {'form': form, 'kind': receiver.type if receiver is not None else None,
                       'root_kind': root.type if root is not None else None, 'chain_depth': depth},
        'identifier': {'name': 'this[]' if form == 'indexer' else text_of(raw, codec, anchor) if anchor.type == 'identifier' else None,
                       'receiver': text_of(raw, codec, root) if root is not None and root.type == 'identifier' else None},
        'statement': {'kind': statement.type if statement is not None else None,
                      'scopes': [n.type for n in parents if n.type in SCOPES or n.type in CONTROL_STATEMENTS],
                      'block_count': block_count},
        'type': typ,
    }


def collect_file(raw, file, positions, symbols=None):
    projected = preprocess(raw, symbols)[0] if symbols is not None else raw
    codec, tree = parse_source(projected)
    all_nodes = list(nodes(tree.root_node))
    inventory = scope_inventory(all_nodes, raw, codec)
    # Avoid calculating UTF-16 positions for tokens outside the relevant lines.
    lines = {line for line, _ in positions}
    anchors, calls, indexers = defaultdict(list), defaultdict(list), defaultdict(list)
    for node in all_nodes:
        if node.type == 'identifier' and node.start_point.row + 1 in lines:
            pos = source_position(raw, node, codec, file)
            key = (pos['line'], pos['column'])
            if key in positions:
                anchors[key].append(node)
        if node.type == 'invocation_expression':
            function = field(node, 'function')
            name = field(function, 'name') if function is not None and function.type in ('member_access_expression', 'member_binding_expression') else function
            if name is not None and name.type == 'generic_name':
                name = next((c for c in name.named_children if c.type == 'identifier'), None)
            if name is not None and name.type == 'identifier' and name.start_point.row + 1 in lines:
                pos = source_position(raw, name, codec, file)
                key = (pos['line'], pos['column'])
                if key in positions:
                    calls[key].append((name, node))
        if node.type == 'element_access_expression' and node.start_point.row + 1 in lines:
            pos = source_position(raw, node, codec, file)
            key = (pos['line'], pos['column'])
            if key in positions:
                indexers[key].append(node)
    output = {}
    for key in positions:
        for operation, anchor_kind in positions[key].items():
            if operation == 'Invocation':
                choices = calls[key]
            elif anchor_kind == 'indexer':
                choices = [(node, node) for node in indexers[key]]
            elif anchor_kind == 'mixed':
                choices = [(node, node) for node in indexers[key]] + [(node, None) for node in anchors[key]]
                if len(choices) == 1:
                    output[key + (operation,)] = {'anchor': 'ambiguous'}
                    continue
            else:
                choices = [(node, None) for node in anchors[key]]
            if len(choices) == 1:
                anchor, call = choices[0]
                output[key + (operation,)] = {'anchor': 'matched', **facets(anchor, call, raw, codec, file, inventory)}
            else:
                output[key + (operation,)] = {'anchor': 'ambiguous' if choices else 'unmatched'}
    return output


def build_structural_index(syntax, roslyn, missed, invocation_targets, access_missed, access_targets):
    root = (syntax.path.parent / syntax.data['SourceRoot']).resolve()
    by_file, targets = defaultdict(lambda: defaultdict(dict)), {}
    for keys, mapping, invocation in ((missed, invocation_targets, True), (access_missed, access_targets, False)):
        for key in keys:
            file, line, col, operation = (*key, 'Invocation') if invocation else key
            actual = mapping.get(key, set())
            kinds = {'indexer' if name.lstrip('.').startswith('this[') else 'identifier'
                     for _, name, _ in actual}
            by_file[file][(line, col)][operation] = 'mixed' if len(kinds) > 1 else next(iter(kinds), 'identifier')
            targets[(file, line, col, operation)] = actual
    symbols = (roslyn.data.get('CSharpOptions') or {}).get('PreprocessorSymbols')
    records = []
    for file, positions in sorted(by_file.items()):
        path = (root / file).resolve()
        if not path.is_relative_to(root):
            raise ValueError('Source is outside the index root.')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != syntax.data['PythonSyntaxSources'][file]:
            raise ValueError('Source changed: ' + file)
        try:
            evidence = collect_file(raw, file, positions, symbols)
        except (ValueError, UnicodeError) as error:
            # A verified file can still use a syntax/encoding the projection does
            # not support. Keep every missed position, without inventing a facet.
            evidence = {(line, col, operation): {'anchor': 'unavailable', 'reason': str(error)}
                        for (line, col), operations in positions.items() for operation in operations}
        for (line, col, operation), record in sorted(evidence.items()):
            actual = targets[(file, line, col, operation)]
            members = [{'owner': owner, 'name': name, 'flags': flags}
                       for owner, name, flags in sorted(actual, key=lambda x: (x[0], x[1], x[2] or 0))]
            records.append({'file': file, 'line': line, 'column': col, 'operation': operation,
                            'targets': members, **record})
    return {'format': 1, 'source_commit': syntax.data.get('SourceCommit'),
            'source_fingerprint': syntax.data['SourceFingerprint'],
            'analysis_level': 'StructuralEvidence', 'source_freshness': 'verified_at_build',
            'preprocessor_symbols_known': symbols is not None, 'records': records}


def write_structural_index(path, data):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, separators=(',', ':'))


def query(data, *, operation=None, argument_min=None, argument_max=None, expression=None,
          expression_kind=None, identifier=None, statement=None, statement_min=None, statement_max=None,
          declared_type=None, type_mode=None, type_category=None, target_owner=None,
          limit=20, offset=0, group_limit=20):
    if data.get('format') != 1 or min(limit, offset, group_limit) < 0:
        raise ValueError('Expected structural index format 1 and non-negative paging.')
    for low, high in ((argument_min, argument_max), (statement_min, statement_max)):
        if any(v is not None and v < 0 for v in (low, high)) or (
                low is not None and high is not None and low > high):
            raise ValueError('Invalid count range.')
    matcher = re.compile(identifier) if identifier is not None else None
    groups, rows, examples = Counter(), [], {}
    for row in data['records']:
        args, expr = row.get('argument', {}), row.get('expression', {})
        ident, stmt, typ = row.get('identifier', {}), row.get('statement', {}), row.get('type', {})
        count, statements = args.get('count'), stmt.get('block_count')
        if (operation and row['operation'] != operation or expression and expr.get('form') != expression
                or expression_kind and expr.get('kind') != expression_kind
                or argument_min is not None and (count is None or count < argument_min)
                or argument_max is not None and (count is None or count > argument_max)
                or matcher and not matcher.search(ident.get('name') or '')
                or statement and statement != stmt.get('kind') and statement not in stmt.get('scopes', [])
                or statement_min is not None and (statements is None or statements < statement_min)
                or statement_max is not None and (statements is None or statements > statement_max)
                or declared_type and typ.get('declared') != declared_type
                or type_mode and typ.get('mode') != type_mode
                or type_category and typ.get('category') != type_category
                or target_owner and not any(t['owner'] == target_owner for t in row['targets'])):
            continue
        rows.append(row)
        scopes = tuple(s for s in stmt.get('scopes', []) if s not in ('block', 'class_declaration', 'struct_declaration', 'method_declaration'))
        key = (row['operation'], row['anchor'], expr.get('form'), expr.get('kind'), count, scopes, typ.get('mode'), typ.get('evidence'))
        groups[key] += 1
        examples.setdefault(key, [row['file'], row['line'], row['column']])
    group_names = ('operation', 'anchor', 'form', 'expression_kind', 'argument_count', 'scopes', 'type_mode', 'type_evidence')
    return {'source_fingerprint': data['source_fingerprint'], 'source_freshness': 'unverified_since_build',
            'total': len(rows), 'offset': offset,
            'group_total': len(groups),
            'groups': [{**dict(zip(group_names, key)), 'count': count, 'example': examples[key]}
                       for key, count in groups.most_common(group_limit or None)],
            'items': rows[offset:offset + limit] if limit else rows[offset:]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    parser.add_argument('--operation', choices=('Invocation', 'Read', 'Write', 'ReadWrite'))
    parser.add_argument('--argument-min', type=int)
    parser.add_argument('--argument-max', type=int)
    parser.add_argument('--expression')
    parser.add_argument('--expression-kind')
    parser.add_argument('--identifier', help='Regular expression over the indexed member name')
    parser.add_argument('--statement')
    parser.add_argument('--statement-min', type=int)
    parser.add_argument('--statement-max', type=int)
    parser.add_argument('--declared-type')
    parser.add_argument('--type-mode', choices=('explicit', 'implicit'))
    parser.add_argument('--type-category', choices=('value', 'reference', 'unknown'))
    parser.add_argument('--target-owner')
    parser.add_argument('--group-limit', type=int, default=20)
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--offset', type=int, default=0)
    args = vars(parser.parse_args())
    try:
        data = json.loads(args.pop('path').read_text(encoding='utf-8'))
        print(json.dumps(query(data, **args), ensure_ascii=False, separators=(',', ':')))
    except (OSError, ValueError, re.error) as error:
        parser.error(str(error))
