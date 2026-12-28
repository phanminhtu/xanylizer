"""List same-type method candidates for unqualified and this-qualified calls."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from csharp_syntax import analyze, create_parser
from csharp_type_catalog import type_catalog
from csharp_type_uses import TYPE_DECLARATIONS

IDENTITY_TYPES = {'int', 'string', 'bool', 'char'}


def method_candidates(project, evaluated, root=None):
    project = Path(project).resolve()
    root = Path(root).resolve() if root else project.parent
    catalog = type_catalog(project, evaluated, root)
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

        def literal_types(arguments):
            types = []
            for argument in arguments.named_children:
                if argument.type == 'comment':
                    continue
                if (argument.type != 'argument' or argument.child_by_field_name('name') or
                        any(c.type in ('ref', 'out', 'in') for c in argument.children)):
                    return None
                values = argument.named_children
                if len(values) != 1:
                    return None
                value = values[0]
                if value.type in ('string_literal', 'verbatim_string_literal', 'raw_string_literal') and text(value).lower().endswith('u8'):
                    return None
                kind = {'string_literal': 'string', 'verbatim_string_literal': 'string',
                        'raw_string_literal': 'string', 'boolean_literal': 'bool',
                        'character_literal': 'char'}.get(value.type)
                if value.type == 'integer_literal':
                    number = text(value).replace('_', '')
                    if len(number) <= 10 and re.fullmatch(r'[0-9]+', number) and int(number) <= 2147483647:
                        kind = 'int'
                if not kind:
                    return None
                types.append(kind)
            return types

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
                    calls.append({'owner': declaring, 'name': text(name).removeprefix('@'), 'arity': arity,
                                  'receiver': receiver_kind, 'position': position(name), 'arguments': text(arguments),
                                  'literal_types': literal_types(arguments) if arguments else None,
                                  'preprocessor_present': entry['preprocessor_present']})
            stack.extend(reversed(node.named_children))
    for call in calls:
        candidates = methods.get((call['owner'], call['name']), ())
        call['candidates'] = [m for m in candidates if call['arity'] is None or m['arity'] == call['arity']]
        call['identity_hint'] = None
        group = call['candidates']
        if call['receiver'] != 'this' or call['arity'] is not None:
            reason = 'unsupported_call'
        elif issues or call['owner'] in conditional_owners:
            reason = 'incomplete_catalog'
        elif call['literal_types'] is None or not group or any(m['identity_parameters'] is None for m in group):
            reason = 'unsupported_types'
        else:
            matches = [m for m in group if m['identity_parameters'] == call['literal_types']]
            if len(matches) == 1:
                call['identity_hint'] = matches[0]['position']
                reason = 'identity_match'
            else:
                reason = 'no_unique_identity'
        call['identity_reason'] = reason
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
