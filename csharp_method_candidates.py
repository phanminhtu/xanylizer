"""List same-type method candidates for unqualified and this-qualified calls."""
import argparse
import hashlib
import json
from pathlib import Path

from csharp_syntax import analyze, create_parser
from csharp_type_catalog import type_catalog
from csharp_type_uses import TYPE_DECLARATIONS


def method_candidates(project, evaluated, root=None):
    project = Path(project).resolve()
    root = Path(root).resolve() if root else project.parent
    catalog = type_catalog(project, evaluated, root)
    owners = {}
    for row in catalog['types']:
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
            syntax = analyze(raw)
            if not syntax['parse_ok']:
                raise ValueError('Source contains parser errors.')
        except (OSError, ValueError) as error:
            issues.append({'file': entry['file'], 'reason': str(error)})
            continue
        codec = syntax['encoding']
        encoding = {'utf-8': 'utf8', 'utf-16-le': 'utf16le', 'utf-16-be': 'utf16be'}[codec]
        tree = create_parser().parse(raw, encoding=encoding)
        file = entry['file']

        def text(node):
            return raw[node.start_byte:node.end_byte].decode(codec) if node else None

        def position(node):
            start = node.start_byte - node.start_point.column
            prefix = raw[start:node.start_byte].decode(codec)
            if node.start_point.row == 0:
                prefix = prefix.removeprefix('\ufeff')
            return {'file': file, 'line': node.start_point.row + 1,
                    'column': len(prefix.encode('utf-16-le')) // 2 + 1}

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
                              'position': position(name), 'preprocessor_present': entry['preprocessor_present']}
                    methods.setdefault((declaring, method['name']), []).append(method)
            elif node.type == 'invocation_expression':
                declaring = owner(node)
                function = node.child_by_field_name('function')
                if function and function.type == 'member_access_expression':
                    receiver = function.child_by_field_name('expression')
                    function = function.child_by_field_name('name') if text(receiver) == 'this' else None
                name, arity = method_name(function)
                if declaring and name:
                    calls.append({'owner': declaring, 'name': text(name).removeprefix('@'), 'arity': arity,
                                  'position': position(name), 'arguments': text(node.child_by_field_name('arguments')),
                                  'preprocessor_present': entry['preprocessor_present']})
            stack.extend(reversed(node.named_children))
    for call in calls:
        candidates = methods.get((call['owner'], call['name']), ())
        call['candidates'] = [m for m in candidates if call['arity'] is None or m['arity'] == call['arity']]
    return {'semantic': False, 'scope': 'Same-type methods for unqualified and this-qualified calls only.',
            'msbuild_sha256': catalog['msbuild_sha256'], 'calls': calls, 'issues': issues}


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
        result = method_candidates(args.project, args.evaluated, args.root)
    except (ImportError, OSError, ValueError) as error:
        parser.exit(1, 'Method candidate analysis failed: ' + str(error) + '\n')
    rows = [call for call in result['calls'] if (not args.owner or call['owner'] == args.owner) and
            (not args.name or call['name'] == args.name)]
    result['total'] = len(rows)
    result['offset'] = args.offset
    result['calls'] = rows[args.offset:args.offset + args.limit] if args.limit else rows[args.offset:]
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    raise SystemExit(int(bool(result['issues'])))
