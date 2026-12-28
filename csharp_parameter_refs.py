"""Find lexical method-parameter reference candidates in C# source."""
import argparse
import hashlib
import json
from pathlib import Path

from csharp_syntax import parse_source, source_position
from csharp_type_catalog import type_catalog
from csharp_type_uses import TYPE_DECLARATIONS


def parameter_refs(project, evaluated, root=None):
    project = Path(project).resolve()
    root = Path(root).resolve() if root else project.parent
    catalog = type_catalog(project, evaluated, root)
    owners = {}
    for row in catalog['types']:
        if not row['conflict']:
            for declaration in row['declarations']:
                owners.setdefault(declaration['file'], {})[declaration['start_byte']] = row['key']
    uses, issues = [], list(catalog['issues'])
    for entry in catalog['files']:
        file = entry['file']
        path = (root / file).resolve()
        if not path.is_relative_to(root):
            issues.append({'file': file, 'reason': 'outside_root'})
            continue
        try:
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != entry['sha256']:
                raise ValueError('Source changed after catalog creation.')
            codec, tree = parse_source(raw)
        except (OSError, ValueError) as error:
            issues.append({'file': file, 'reason': str(error)})
            continue

        def text(node):
            return raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')

        def owner(node):
            while node.parent:
                node = node.parent
                if node.type in TYPE_DECLARATIONS:
                    name = node.child_by_field_name('name')
                    return owners.get(file, {}).get(name.start_byte) if name else None
            return None

        def expression_use(node):
            parent = node.parent
            if not parent:
                return False
            if parent.type in ('binary_expression', 'assignment_expression', 'prefix_unary_expression',
                               'postfix_unary_expression', 'return_statement', 'arrow_expression_clause',
                               'parenthesized_expression', 'conditional_expression'):
                return True
            if parent.type in ('argument', 'variable_declarator'):
                return parent.child_by_field_name('name') != node
            if parent.type in ('member_access_expression', 'element_access_expression'):
                return parent.child_by_field_name('expression') == node
            if parent.type == 'invocation_expression':
                return parent.child_by_field_name('function') == node
            if parent.type in ('if_statement', 'while_statement', 'do_statement', 'for_statement'):
                return parent.child_by_field_name('condition') == node
            return False

        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type != 'method_declaration':
                stack.extend(reversed(node.named_children))
                continue
            declaring = owner(node)
            parameters = node.child_by_field_name('parameters')
            body = node.child_by_field_name('body')
            if not declaring or not parameters or not body:
                continue
            names = {}
            for parameter in parameters.named_children:
                if parameter.type == 'parameter':
                    name = parameter.child_by_field_name('name')
                    if name:
                        key = text(name)
                        names[key] = None if key in names else source_position(raw, name, codec, file)
            pending = [body]
            while pending:
                child = pending.pop()
                if child.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement') or child.type in TYPE_DECLARATIONS:
                    continue
                if child.type == 'identifier' and expression_use(child):
                    name = text(child)
                    if names.get(name):
                        uses.append({'owner': declaring, 'name': name, 'position': source_position(raw, child, codec, file),
                                     'declaration': names[name], 'context': child.parent.type,
                                     'preprocessor_present': entry['preprocessor_present']})
                pending.extend(reversed(child.named_children))
    return {'semantic': False, 'scope': 'Method parameters in supported expression contexts. Nested functions are skipped.',
            'msbuild_sha256': catalog['msbuild_sha256'], 'uses': uses, 'issues': issues}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--owner')
    parser.add_argument('--name')
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('--offset', type=int, default=0)
    args = parser.parse_args()
    if min(args.limit, args.offset) < 0:
        parser.error('Limit and offset must be non-negative.')
    try:
        result = parameter_refs(args.project, args.evaluated, args.root)
    except (ImportError, OSError, ValueError) as error:
        parser.exit(1, 'Parameter reference analysis failed: ' + str(error) + '\n')
    rows = [row for row in result['uses'] if (not args.owner or row['owner'] == args.owner) and
            (not args.name or row['name'] == args.name)]
    result['total'] = len(rows)
    result['offset'] = args.offset
    result['uses'] = rows[args.offset:args.offset + args.limit] if args.limit else rows[args.offset:]
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    raise SystemExit(int(bool(result['issues'])))
