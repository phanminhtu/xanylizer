"""List same-type method candidates for unqualified and this-qualified calls."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from csharp_preprocessor import preprocess
from csharp_syntax import analyze, parse_source, source_position
from csharp_type_catalog import type_catalog
from csharp_type_uses import TYPE_DECLARATIONS

IDENTITY_TYPES = {'int', 'string', 'bool', 'char'}
SCALAR_TYPES = IDENTITY_TYPES | {'long', 'float', 'double', 'decimal'}
WIDENING = {'char': {'int', 'long', 'float', 'double', 'decimal'},
            'int': {'long', 'float', 'double', 'decimal'},
            'long': {'float', 'double', 'decimal'}, 'float': {'double'}}
OBJECT_METHODS = {'Equals', 'GetHashCode', 'ToString', 'GetType', 'MemberwiseClone', 'Finalize', 'ReferenceEquals'}


def scalar_best(arguments, signatures):
    """Find a unique better scalar signature in a restricted, non-generic group."""
    if arguments is None or not signatures or any(s is None for s in signatures):
        return None

    def converts(source, target):
        return source == target or target in WIDENING.get(source, ())

    applicable = [i for i, signature in enumerate(signatures)
                  if len(signature) == len(arguments) and
                  all(converts(a, p) for a, p in zip(arguments, signature))]

    def better(left, right):
        comparisons = [(a, p, q) for a, p, q in zip(arguments, signatures[left], signatures[right]) if p != q]
        return bool(comparisons) and all(p == a or (q != a and converts(p, q) and not converts(q, p))
                                         for a, p, q in comparisons)

    winners = [i for i in applicable if all(i == j or better(i, j) for j in applicable)]
    return winners[0] if len(winners) == 1 else None


def method_candidates(project, evaluated, root=None, include_edits=False, index=None, scalar_hints=False):
    if index is not None and include_edits:
        raise ValueError('Indexed inheritance candidates cannot authorize edits.')
    if scalar_hints and index is None:
        raise ValueError('Scalar hints require a fresh compiler index.')
    project = Path(project).resolve()
    root = Path(root).resolve() if root else project.parent
    catalog = type_catalog(project, evaluated, root, index=index)
    source_types = {row['key'] for row in catalog['types'] if not row['conflict']}
    bases = {}
    if index is not None:
        from query_index import Index
        manifest = Index(index).data
        if scalar_hints and (manifest.get('CompilerErrors') or manifest.get('WorkspaceDiagnostics')):
            raise ValueError('Scalar hints require an index without compiler or workspace errors.')
        bases = manifest.get('TypeBases')
        if not isinstance(bases, dict):
            raise ValueError('Index lacks type inheritance metadata. Rebuild the index.')
    owners = {}
    conditional_owners = set()
    for row in catalog['types']:
        if any(d['preprocessor_present'] for d in row['declarations']):
            conditional_owners.add(row['key'])
        if not row['conflict']:
            for declaration in row['declarations']:
                owners.setdefault(declaration['file'], {})[declaration['start_byte']] = row['key']
    methods, calls, issues = {}, [], list(catalog['issues'])
    for entry in catalog['files']:
        path = (root / entry['file']).resolve()
        if not path.is_relative_to(root):
            issues.append({'file': entry['file'], 'reason': 'outside_root'})
            continue
        try:
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != entry['sha256']:
                raise ValueError('Source changed after catalog creation.')
            if index is not None:
                raw, _ = preprocess(raw, catalog['configuration']['define_constants'])
            syntax = analyze(raw)
            if not syntax['parse_ok']:
                raise ValueError('Source contains parser errors.')
        except (OSError, ValueError) as error:
            issues.append({'file': entry['file'], 'reason': str(error)})
            continue
        codec = syntax['encoding']
        _, tree = parse_source(raw)
        file = entry['file']

        def text(node):
            return raw[node.start_byte:node.end_byte].decode(codec) if node else None

        def position(node):
            return source_position(raw, node, codec, file)

        def owner(node):
            while node.parent:
                node = node.parent
                if node.type in TYPE_DECLARATIONS:
                    name = node.child_by_field_name('name')
                    return owners.get(file, {}).get(name.start_byte) if name else None
            return None

        def method_name(node):
            if node and node.type == 'identifier':
                return node, None
            if node and node.type == 'generic_name':
                name = next((c for c in node.named_children if c.type == 'identifier'), None)
                args = next((c for c in node.named_children if c.type == 'type_argument_list'), None)
                return name, 1 + sum(c.type == ',' for c in args.children) if args else None
            return None, None

        def identity_parameters(node):
            if node.child_by_field_name('type_parameters') or any(
                    text(c) == 'static' for c in node.named_children if c.type == 'modifier'):
                return None
            parameters = node.child_by_field_name('parameters')
            if not parameters or any(c.type == 'params' for c in parameters.children):
                return None
            types = []
            for parameter in parameters.named_children:
                if parameter.type == 'comment':
                    continue
                if parameter.type != 'parameter' or any(c.type in ('modifier', '=') for c in parameter.children):
                    return None
                type_name = parameter.child_by_field_name('type')
                if not type_name or type_name.type != 'predefined_type' or text(type_name) not in IDENTITY_TYPES:
                    return None
                types.append(text(type_name))
            return types

        def parameter_types(node, allowed=IDENTITY_TYPES):
            while node.parent:
                node = node.parent
                if node.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement'):
                    return {}
                if node.type == 'method_declaration':
                    parameters = node.child_by_field_name('parameters')
                    result = {}
                    for parameter in parameters.named_children if parameters else ():
                        if parameter.type != 'parameter' or any(c.type == 'modifier' for c in parameter.children):
                            continue
                        name = parameter.child_by_field_name('name')
                        type_name = parameter.child_by_field_name('type')
                        if name and type_name and type_name.type == 'predefined_type' and text(type_name) in allowed:
                            result[text(name).removeprefix('@')] = text(type_name)
                    return result
            return {}

        def scalar_variables(node):
            """Resolve explicitly typed locals in enclosing blocks and method parameters."""
            parameters = parameter_types(node, SCALAR_TYPES)
            blocks, current = [], node
            while current.parent:
                current = current.parent
                if current.type in ('lambda_expression', 'anonymous_method_expression',
                                    'local_function_statement', 'switch_statement', 'for_statement',
                                    'foreach_statement', 'using_statement', 'catch_clause'):
                    return {}
                if current.type == 'block':
                    blocks.append(current)
                if current.type == 'method_declaration':
                    break
            else:
                return {}
            locals_seen = {}
            for block in blocks:
                for statement in block.named_children:
                    if statement.type != 'local_declaration_statement':
                        continue
                    declaration = next((c for c in statement.named_children if c.type == 'variable_declaration'), None)
                    if not declaration:
                        continue
                    kind = declaration.named_children[0]
                    supported = (kind.type == 'predefined_type' and text(kind) in SCALAR_TYPES and
                                 all(c.type in ('variable_declaration', ';') for c in statement.children))
                    for variable in declaration.named_children:
                        if variable.type != 'variable_declarator':
                            continue
                        name = variable.child_by_field_name('name')
                        if name:
                            key = text(name).removeprefix('@')
                            if key not in locals_seen:
                                locals_seen[key] = text(kind) if supported and statement.end_byte <= node.start_byte else None
            return {**{key: value for key, value in parameters.items() if key not in locals_seen},
                    **{key: value for key, value in locals_seen.items() if value}}

        def argument_types(arguments, invocation):
            parameters = parameter_types(invocation)
            types = []
            has_parameter = False
            for argument in arguments.named_children:
                if argument.type == 'comment':
                    continue
                if (argument.type != 'argument' or argument.child_by_field_name('name') or
                        any(c.type in ('ref', 'out', 'in') for c in argument.children)):
                    return None, None
                values = argument.named_children
                if len(values) != 1:
                    return None, None
                value = values[0]
                if value.type == 'identifier':
                    kind = parameters.get(text(value).removeprefix('@'))
                    if not kind:
                        return None, None
                    types.append(kind)
                    has_parameter = True
                    continue
                if value.type in ('string_literal', 'verbatim_string_literal', 'raw_string_literal') and text(value).lower().endswith('u8'):
                    return None, None
                kind = {'string_literal': 'string', 'verbatim_string_literal': 'string',
                        'raw_string_literal': 'string', 'boolean_literal': 'bool',
                        'character_literal': 'char'}.get(value.type)
                if value.type == 'integer_literal':
                    number = text(value).replace('_', '')
                    if len(number) <= 10 and re.fullmatch(r'[0-9]+', number) and int(number) <= 2147483647:
                        kind = 'int'
                if not kind:
                    return None, None
                types.append(kind)
            return types, None if has_parameter else types

        def scalar_parameters(node):
            if node.child_by_field_name('type_parameters') or any(
                    text(c) == 'static' for c in node.named_children if c.type == 'modifier'):
                return None
            parameters = node.child_by_field_name('parameters')
            if not parameters or any(c.type == 'params' for c in parameters.children):
                return None
            result = []
            for parameter in parameters.named_children:
                if parameter.type == 'comment':
                    continue
                if parameter.type != 'parameter' or any(c.type in ('modifier', '=') for c in parameter.children):
                    return None
                kind = parameter.child_by_field_name('type')
                if not kind or kind.type != 'predefined_type' or text(kind) not in SCALAR_TYPES:
                    return None
                result.append(text(kind))
            return result

        def scalar_expression(value, parameters):
            while value.type == 'parenthesized_expression':
                children = [c for c in value.named_children if c.type != 'comment']
                if len(children) != 1:
                    return None
                value = children[0]
            if value.type == 'cast_expression':
                kind = value.child_by_field_name('type')
                return text(kind) if kind and kind.type == 'predefined_type' and text(kind) in SCALAR_TYPES else None
            spelling = text(value)
            if value.type == 'identifier':
                return parameters.get(spelling.removeprefix('@'))
            if value.type == 'integer_literal' and len(spelling) <= 24 and re.fullmatch(
                    r'[0-9]+[lL]?', spelling.replace('_', '')):
                spelling = spelling.replace('_', '')
                number = int(spelling.rstrip('lL'))
                return ('long' if number <= 9223372036854775807 else None) if spelling[-1] in 'lL' else (
                    'int' if number <= 2147483647 else None)
            if value.type == 'real_literal' and re.fullmatch(
                    r'(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?[fFdDmM]?', spelling):
                return {'f': 'float', 'm': 'decimal'}.get(spelling[-1].lower(), 'double')
            kind = {'string_literal': 'string', 'verbatim_string_literal': 'string',
                    'raw_string_literal': 'string', 'boolean_literal': 'bool',
                    'character_literal': 'char'}.get(value.type)
            return None if kind == 'string' and spelling.lower().endswith('u8') else kind

        def scalar_arguments(arguments, invocation):
            parameters = scalar_variables(invocation)
            result = []
            for argument in arguments.named_children if arguments else ():
                if argument.type == 'comment':
                    continue
                if (argument.type != 'argument' or argument.child_by_field_name('name') or
                        any(c.type in ('ref', 'out', 'in') for c in argument.children) or
                        len(argument.named_children) != 1):
                    return None
                kind = scalar_expression(argument.named_children[0], parameters)
                if kind is None:
                    return None
                result.append(kind)
            return result if arguments else None

        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type == 'method_declaration':
                declaring = owner(node)
                name = node.child_by_field_name('name')
                if declaring and name and not any(c.type == 'explicit_interface_specifier' for c in node.named_children):
                    generic = node.child_by_field_name('type_parameters')
                    arity = sum(c.type == 'type_parameter' for c in generic.named_children) if generic else 0
                    method = {'name': text(name).removeprefix('@'), 'arity': arity,
                              'parameters': text(node.child_by_field_name('parameters')),
                              'returns': text(node.child_by_field_name('returns')),
                              'identity_parameters': identity_parameters(node),
                              'position': position(name), 'preprocessor_present': entry['preprocessor_present']}
                    if index is not None:
                        modifiers = {text(c) for c in node.named_children if c.type == 'modifier'}
                        method['declaring_type'] = declaring
                        method['inherited_accessible'] = bool(modifiers & {'public', 'protected', 'internal'})
                        method['static'] = 'static' in modifiers
                    if scalar_hints:
                        method['scalar_parameters'] = scalar_parameters(node)
                    if include_edits and method['identity_parameters'] is not None:
                        method['parameter_names'] = [text(p.child_by_field_name('name'))
                                                     for p in node.child_by_field_name('parameters').named_children
                                                     if p.type == 'parameter']
                    methods.setdefault((declaring, method['name']), []).append(method)
            elif node.type == 'invocation_expression':
                declaring = owner(node)
                function = node.child_by_field_name('function')
                receiver_kind = 'unqualified'
                if function and function.type == 'member_access_expression':
                    receiver = function.child_by_field_name('expression')
                    receiver_kind = 'this'
                    function = function.child_by_field_name('name') if text(receiver) == 'this' else None
                name, arity = method_name(function)
                if declaring and name:
                    arguments = node.child_by_field_name('arguments')
                    types, literals = argument_types(arguments, node) if arguments else (None, None)
                    call = {'owner': declaring, 'name': text(name).removeprefix('@'), 'arity': arity,
                            'receiver': receiver_kind, 'position': position(name), 'arguments': text(arguments),
                            'argument_types': types, 'literal_types': literals,
                            'preprocessor_present': entry['preprocessor_present']}
                    if scalar_hints:
                        call['scalar_argument_types'] = scalar_arguments(arguments, node)
                    if include_edits and arguments:
                        call['argument_starts'] = [a.start_byte for a in arguments.named_children if a.type == 'argument']
                    calls.append(call)
            stack.extend(reversed(node.named_children))
    for call in calls:
        candidates = list(methods.get((call['owner'], call['name']), ()))
        if index is not None:
            if call['receiver'] == 'this':
                candidates = [m for m in candidates if not m['static']]
            chain, seen, current = [], {call['owner']}, call['owner']
            while re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', current) and current in bases:
                parent = bases[current]
                if not parent or parent in seen:
                    break
                seen.add(parent)
                chain.append(parent)
                if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', parent) or parent not in bases:
                    break
                current = parent
            for parent in chain:
                candidates.extend(m for m in methods.get((parent, call['name']), ())
                                  if m['inherited_accessible'] and not (call['receiver'] == 'this' and m['static']))
            call['base_chain'] = chain
            call['base_chain_complete'] = bool(current in bases and bases[current] is None)
            call['unavailable_source_bases'] = [parent for parent in chain if parent not in source_types]
        call['candidates'] = [m for m in candidates if call['arity'] is None or m['arity'] == call['arity']]
        call['identity_hint'] = None
        group = call['candidates']
        if index is not None:
            reason = 'indexed_candidates_only'
        elif call['receiver'] != 'this' or call['arity'] is not None:
            reason = 'unsupported_call'
        elif issues or call['owner'] in conditional_owners:
            reason = 'incomplete_catalog'
        elif call['argument_types'] is None or not group or any(m['identity_parameters'] is None for m in group):
            reason = 'unsupported_types'
        else:
            matches = [m for m in group if m['identity_parameters'] == call['argument_types']]
            if len(matches) == 1:
                call['identity_hint'] = matches[0]['position']
                reason = 'identity_match'
            else:
                reason = 'no_unique_identity'
        call['identity_reason'] = reason
        if scalar_hints:
            call['scalar_hint'] = None
            group = call['candidates']
            if (not issues and call['receiver'] == 'this' and call['arity'] is None and call['name'] not in OBJECT_METHODS and
                    call['base_chain_complete'] and
                    all(m['declaring_type'] == call['owner'] for m in group) and
                    all(base in ('object', 'System.Object') for base in call['unavailable_source_bases'])):
                winner = scalar_best(call['scalar_argument_types'], [m['scalar_parameters'] for m in group])
                if winner is not None:
                    call['scalar_hint'] = group[winner]['position']
    result = {'semantic': False, 'scope': 'Same-type methods for unqualified and this-qualified calls only.',
              'msbuild_sha256': catalog['msbuild_sha256'], 'calls': calls, 'issues': issues}
    if index is not None:
        result['scope'] = ('Source methods in indexed base types for unqualified and this-qualified calls. '
                           'Accessibility, hiding, generic substitution and overload binding are unverified.')
        result['configuration'] = catalog['configuration']
    if include_edits:
        result['source_hashes'] = {entry['file']: entry['sha256'] for entry in catalog['files']}
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--index', type=Path, help='Include source base methods using a fresh Roslyn index')
    parser.add_argument('--scalar-hints', action='store_true', help='Report restricted scalar overload hints')
    parser.add_argument('--owner')
    parser.add_argument('--name')
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('--offset', type=int, default=0)
    args = parser.parse_args()
    if min(args.limit, args.offset) < 0:
        parser.error('Limit and offset must be non-negative.')
    try:
        result = method_candidates(args.project, args.evaluated, args.root, index=args.index, scalar_hints=args.scalar_hints)
    except (ImportError, OSError, ValueError) as error:
        parser.exit(1, 'Method candidate analysis failed: ' + str(error) + '\n')
    rows = [call for call in result['calls'] if (not args.owner or call['owner'] == args.owner) and
            (not args.name or call['name'] == args.name)]
    result['total'] = len(rows)
    result['offset'] = args.offset
    result['calls'] = rows[args.offset:args.offset + args.limit] if args.limit else rows[args.offset:]
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    raise SystemExit(int(bool(result['issues'])))
