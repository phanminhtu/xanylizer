"""Find source type candidates from C# type syntax and a declaration catalog."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from csharp_preprocessor import preprocess
from csharp_syntax import parse_source
from csharp_type_catalog import type_catalog

TYPE_DECLARATIONS = {'class_declaration', 'struct_declaration', 'interface_declaration',
                     'record_declaration', 'enum_declaration', 'delegate_declaration'}


def candidate_index(keys):
    index = {}
    for key in keys:
        if key.startswith('file:'):
            continue
        parts = []
        for segment in re.split(r'[.+]', key):
            name, sep, arity = segment.partition('`')
            parts.append((name, int(arity) if sep else 0))
        for i in range(len(parts)):
            index.setdefault(tuple(parts[i:]), set()).add(key)
    return index


def spelling_index(keys):
    spellings = {}
    for key in keys:
        if not key.startswith('file:'):
            spellings.setdefault(key.replace('+', '.'), []).append(key)
    return spellings


def source_type_uses(raw, keys, names=None, owners=None, aliases=False, scopes=False, spellings=None,
                     declared_names=None):
    from csharp_syntax import analyze

    syntax = analyze(raw)
    if not syntax['parse_ok']:
        raise ValueError('Source contains parser errors.')
    codec = syntax['encoding']
    _, tree = parse_source(raw)
    names = candidate_index(keys) if names is None else names
    if declared_names is None:
        declared_names = {key.split('+')[-1].split('.')[-1].split('`')[0] for key in keys} if aliases else set()
    if spellings is None:
        spellings = spelling_index(keys) if aliases or scopes else {}
    alias_scopes = {}

    def text(node):
        return raw[node.start_byte:node.end_byte].decode(codec)

    def parts(node, named_alias=False):
        if node.type == 'identifier':
            name = text(node)
            return [(name.removeprefix('@'), 0, node)] if '\\' not in name else None
        if node.type == 'generic_name':
            name = next((c for c in node.named_children if c.type == 'identifier'), None)
            arguments = next((c for c in node.named_children if c.type == 'type_argument_list'), None)
            if not name or not arguments or '\\' in text(name):
                return None
            arity = 1 + sum(child.type == ',' for child in arguments.children)
            return [(text(name).removeprefix('@'), arity, name)]
        if node.type == 'alias_qualified_name':
            alias = node.child_by_field_name('alias')
            name = node.child_by_field_name('name')
            if not alias or not name:
                return None
            if text(alias) == 'global':
                return parts(name, named_alias)
            suffix = parts(name, named_alias) if named_alias else None
            return [(text(alias).removeprefix('@'), 0, alias)] + suffix if suffix else None
        if node.type == 'qualified_name':
            left = parts(node.child_by_field_name('qualifier'), named_alias)
            right = parts(node.child_by_field_name('name'), named_alias)
            return left + right if left and right else None
        return None

    def global_name(node):
        while node.type == 'qualified_name':
            node = node.child_by_field_name('qualifier')
        return node.type == 'alias_qualified_name' and text(node.child_by_field_name('alias')) == 'global'

    def named_qualifier(node):
        while node.type == 'qualified_name':
            node = node.child_by_field_name('qualifier')
        return node.type == 'alias_qualified_name' and text(node.child_by_field_name('alias')) != 'global'

    def type_context(node):
        parent = node.parent
        while parent and parent.type in ('nullable_type', 'array_type', 'pointer_type', 'ref_type',
                                         'tuple_element', 'tuple_type'):
            node, parent = parent, parent.parent
        if not parent:
            return None
        roles = {'base_list': 'base', 'type_argument_list': 'type_argument', 'type_constraint': 'constraint'}
        if parent.type in roles:
            return roles[parent.type]
        return 'type' if any(parent.child_by_field_name(field) == node for field in ('type', 'returns')) else None

    def owner(node):
        if not owners:
            return None
        while node.parent:
            node = node.parent
            if node.type in TYPE_DECLARATIONS:
                name = node.child_by_field_name('name')
                return owners.get(name.start_byte) if name else None
        return None

    def candidates(segments, global_qualified):
        if not global_qualified:
            return sorted(names.get(tuple((name, arity) for name, arity, _ in segments), ()))
        found = set()
        for split in range(len(segments)):
            if any(arity for _, arity, _ in segments[:split]):
                continue
            namespace = '.'.join(name for name, _, _ in segments[:split])
            types = '+'.join(name + ('`' + str(arity) if arity else '') for name, arity, _ in segments[split:])
            key = (namespace + '.' if namespace else '') + types
            if key in keys:
                found.add(key)
        return sorted(found)

    def scope_aliases(current):
        body = current.child_by_field_name('body')
        scope = body if body and body.type == 'declaration_list' else current
        if scope.id not in alias_scopes:
            entries = {}
            for child in scope.named_children:
                if child.type == 'using_directive':
                    name = child.child_by_field_name('name')
                    if name:
                        entries.setdefault(text(name).removeprefix('@'), []).append(child)
            alias_scopes[scope.id] = entries
        return alias_scopes[scope.id]

    def alias_hint(node, segments):
        # Restrict targets to explicitly global, non-generic names in this file.
        alias = segments[0][0]
        if segments[0][1] or alias in declared_names:
            return None
        current = node.parent
        while current:
            parameters = (next((c for c in current.named_children if c.type == 'type_parameter_list'), None)
                          if current.type in TYPE_DECLARATIONS or current.type in
                          ('method_declaration', 'local_function_statement') else None)
            if parameters and any(text(c.child_by_field_name('name')).removeprefix('@') == alias
                                  for c in parameters.named_children
                                  if c.type == 'type_parameter' and c.child_by_field_name('name')):
                return None
            if current.type in ('compilation_unit', 'namespace_declaration', 'file_scoped_namespace_declaration'):
                targets = scope_aliases(current).get(alias, [])
                matches = []
                for declaration in targets:
                    if any(c.type == 'global' for c in declaration.children):
                        return None
                    target = declaration.named_children[-1]
                    target_parts = parts(target)
                    if not target_parts or not global_name(target) or any(a for _, a, _ in target_parts):
                        return None
                    matches.append(target_parts)
                if matches:
                    if len(matches) != 1:
                        return None
                    target_name = '.'.join(p[0] for p in matches[0])
                    if named_qualifier(node) and target_name in spellings:
                        return None
                    combined = matches[0] + segments[1:]
                    spelling = '.'.join(name + ('`' + str(arity) if arity else '')
                                        for name, arity, _ in combined)
                    return {'alias': alias, 'target': target_name, 'candidates': sorted(spellings.get(spelling, []))}
            current = current.parent
        return None

    def scope_hints(node, segments):
        # Report direct declarations in lexical scopes. Imports and inherited
        # members require binding and are deliberately left unresolved.
        first = segments[0][0]
        current, types, namespaces = node.parent, [], []
        while current:
            if current.type in TYPE_DECLARATIONS:
                name = current.child_by_field_name('name')
                key = owners.get(name.start_byte) if owners and name else None
                if key:
                    types.append(key.replace('+', '.'))
            if current.type in ('namespace_declaration', 'file_scoped_namespace_declaration'):
                name = current.child_by_field_name('name')
                if name:
                    namespaces.append('.'.join(p.removeprefix('@') for p in text(name).split('.')))
            if current.type in TYPE_DECLARATIONS or current.type in ('method_declaration', 'local_function_statement'):
                parameters = next((c for c in current.named_children if c.type == 'type_parameter_list'), None)
                if parameters and any(text(c.child_by_field_name('name')).removeprefix('@') == first
                                      for c in parameters.named_children
                                      if c.type == 'type_parameter' and c.child_by_field_name('name')):
                    return []
            if current.type in ('compilation_unit', 'namespace_declaration', 'file_scoped_namespace_declaration'):
                if first in scope_aliases(current):
                    return []
            current = current.parent
        namespace = '.'.join(reversed(namespaces))
        parts_namespace = namespace.split('.') if namespace else []
        tiers = types + ['.'.join(parts_namespace[:i]) for i in range(len(parts_namespace), -1, -1)]
        spelling = '.'.join(name + ('`' + str(arity) if arity else '') for name, arity, _ in segments)
        result = []
        for tier in dict.fromkeys(tiers):
            key = tier + '.' + spelling if tier else spelling
            found = sorted(spellings.get(key, []))
            if found:
                result.append({'scope': tier or '<global>', 'candidates': found})
        return result

    result, stack = [], [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type in ('identifier', 'generic_name', 'qualified_name', 'alias_qualified_name'):
            parent = node.parent
            nested = parent and parent.type in ('qualified_name', 'alias_qualified_name', 'generic_name')
            role = type_context(node) if not nested else None
            if role:
                segments = parts(node, aliases)
                if segments:
                    name = segments[-1][2]
                    row = {'text': text(node), 'line': name.start_point.row + 1,
                                   'byte_column': name.start_point.column, 'start_byte': name.start_byte,
                                   'end_byte': name.end_byte, 'global_qualified': global_name(node),
                                   'role': role, 'owner': owner(node),
                                   'candidates': [] if named_qualifier(node) else candidates(segments, global_name(node))}
                    if aliases and not global_name(node):
                        hint = alias_hint(node, segments)
                        if hint:
                            row['alias_hint'] = hint
                    if scopes and not global_name(node) and not named_qualifier(node):
                        row['scope_hints'] = scope_hints(node, segments)
                    result.append(row)
        stack.extend(reversed(node.named_children))
    return {'uses': result, 'opaque_regions': syntax['opaque_regions'], 'semantic': False}


def type_uses(project, evaluated, root=None, file=None, include_types=False, configured=False, aliases=False,
              scopes=False, index=None):
    project = Path(project).resolve()
    root = Path(root).resolve() if root else project.parent
    configured = configured or index is not None
    catalog = type_catalog(project, evaluated, root, configured, index)
    keys = {row['key'] for row in catalog['types'] if not row['conflict']}
    names = candidate_index(keys)
    spellings = spelling_index(keys) if aliases or scopes else None
    declared_names = {key.split('+')[-1].split('.')[-1].split('`')[0] for key in keys} if aliases else set()
    owners = {}
    for row in catalog['types']:
        for declaration in row['declarations']:
            owners.setdefault(declaration['file'], {})[declaration['start_byte']] = row['key']
    selected = (root / file).resolve() if file else None
    if selected and not selected.is_relative_to(root):
        raise ValueError('File is outside the evidence root.')
    rows, issues = [], list(catalog['issues'])
    matched = False
    for entry in catalog['files']:
        path = (root / entry['file']).resolve()
        if selected and path != selected:
            continue
        matched = True
        if not path.is_relative_to(root):
            issues.append({'file': entry['file'], 'reason': 'outside_root'})
            continue
        try:
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != entry['sha256']:
                raise ValueError('Source changed after catalog creation.')
            if configured:
                raw, _ = preprocess(raw, catalog['configuration']['define_constants'])
            result = source_type_uses(raw, keys, names, owners.get(entry['file']), aliases, scopes,
                                      spellings, declared_names)
        except (OSError, ValueError) as error:
            issues.append({'file': entry['file'], 'reason': str(error)})
            continue
        rows.extend(dict(use, file=entry['file'], preprocessor_present=entry['preprocessor_present'])
                    for use in result['uses'])
    if selected and not matched:
        issues.append({'file': str(selected), 'reason': 'not_in_compile_catalog'})
    result = {'semantic': False, 'scope': 'Name candidates only. Scope, accessibility and binding are not resolved.',
              'msbuild_sha256': catalog['msbuild_sha256'], 'uses': rows, 'issues': issues}
    if configured:
        result['configuration'] = catalog['configuration']
    if aliases:
        result['alias_scope'] = ('File-local using aliases with explicitly global, non-generic targets. '
                                 'Namespace qualifiers are supported. Binding is unverified.')
    if scopes:
        result['scope_hint_limitations'] = 'Direct lexical declarations only. Imports, inheritance and binding are unverified.'
    if include_types:
        result['type_keys'] = sorted(keys)
        result['preprocessor_types'] = sorted({row['key'] for row in catalog['types']
                                               if any(d['preprocessor_present'] for d in row['declarations'])})
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--configured', action='store_true', help='Project branches using evaluated DefineConstants')
    parser.add_argument('--index', type=Path, help='Use compiler symbols and verify source hashes from a fresh Roslyn index')
    parser.add_argument('--aliases', action='store_true', help='Include hints for supported using aliases')
    parser.add_argument('--scopes', action='store_true', help='Include direct lexical scope candidates')
    parser.add_argument('--file', type=Path, help='Path relative to the evidence root')
    parser.add_argument('--bases', action='store_true', help='Show base-list candidates only')
    parser.add_argument('--owner', help='Filter by the declaring type key')
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('--offset', type=int, default=0)
    args = parser.parse_args()
    if min(args.limit, args.offset) < 0:
        parser.error('Limit and offset must be non-negative.')
    try:
        result = type_uses(args.project, args.evaluated, args.root, args.file,
                           configured=args.configured, aliases=args.aliases, scopes=args.scopes, index=args.index)
    except (ImportError, OSError, ValueError) as error:
        parser.exit(1, 'Type usage analysis failed: ' + str(error) + '\n')
    rows = [row for row in result['uses'] if (not args.bases or row['role'] == 'base') and
            (not args.owner or row['owner'] == args.owner)]
    result['total'] = len(rows)
    result['offset'] = args.offset
    result['uses'] = rows[args.offset:args.offset + args.limit] if args.limit else rows[args.offset:]
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    raise SystemExit(int(bool(result['issues'])))
