"""Structural C# search and replacement. Preview first, then apply the reviewed digest."""
import argparse
import codecs
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

from replace_code import apply, preview, source

try:
    from tree_sitter import Language, Parser
    import tree_sitter_c_sharp
except ImportError:
    sys.exit('Install dependencies: python -m pip install -r "' +
             str(Path(__file__).with_name('requirements-pattern.txt')) + '"')

parser = Parser(Language(tree_sitter_c_sharp.language()))
hole = re.compile(r'\$([A-Za-z_]\w*)\$')
prefix = '__star_pattern_'
atomic = {'identifier', 'invocation_expression', 'element_access_expression',
          'member_access_expression', 'parenthesized_expression', 'object_creation_expression',
          'this', 'base', 'string_literal', 'character_literal', 'boolean_literal',
          'generic_name', 'predefined_type', 'qualified_name'}


def file_options(cli):
    scope = cli.add_mutually_exclusive_group()
    scope.add_argument('--file', action='append', help='Relative .cs path, repeatable.')
    scope.add_argument('--all-tracked', action='store_true', help='Include tracked files outside the project.')


def source_files(root, args):
    if args.file:
        return args.file
    paths = subprocess.check_output(['git', '-C', str(root), 'ls-files', '-z', '--', '*.cs'])
    tracked = [p.decode() for p in paths.split(b'\0') if p]
    projects = list(root.glob('*.csproj'))
    if args.all_tracked or len(projects) != 1:
        return tracked

    # Legacy MSBuild projects enumerate Compile items. SDK projects use implicit globs.
    project = ET.parse(projects[0]).getroot()
    if 'Sdk' in project.attrib or project.find('{*}Sdk') is not None:
        return tracked
    items = project.findall('{*}ItemGroup/{*}Compile')
    if not items or any('Condition' in group.attrib and group.find('{*}Compile') is not None
                        for group in project.findall('{*}ItemGroup')):
        return tracked
    included = set()
    for item in items:
        name = item.get('Include', '').replace('\\', '/')
        if (not name or 'Condition' in item.attrib or 'Exclude' in item.attrib
                or any(c in name for c in '*?$@%;')):
            return tracked
        included.add(Path(name).as_posix().casefold())
    selected = [name for name in tracked if name.casefold() in included]
    if not selected:
        raise ValueError('No tracked C# files match ' + projects[0].name)
    print(f'{projects[0].name}: {len(selected)} tracked Compile files, '
          f'{len(tracked) - len(selected)} outside the project', file=sys.stderr)
    return selected


def syntax_error(tree):
    node = tree.root_node
    while not (node.is_error or node.is_missing):
        child = next((c for c in node.children if c.has_error), None)
        if child is None:
            break
        node = child
    row, column = node.start_point
    return f'Unsupported or invalid C# syntax at line {row+1}, byte {column+1}'


def nodes(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def template(text):
    if prefix in text:
        raise ValueError('Reserved marker in template')
    def marker(match):
        key = match[1]
        return prefix + key + ('();' if key == 'statement' else '')
    code = hole.sub(marker, text.strip())
    statement = code.endswith((';', '}'))
    start, end = ('class C { void M(){ ', ' } }') if statement else ('class C { object M()=> ', '; }')
    tree = parser.parse((start + code + end).encode())
    if tree.root_node.has_error:
        raise ValueError('Expected a single C# expression or statement: ' + text)
    body = tree.root_node.named_children[0].child_by_field_name('body').named_children[0].child_by_field_name('body')
    if len(body.named_children) != 1:
        raise ValueError('Expected one template root')
    root = body.named_children[0]
    for node in nodes(root):
        if node.type != 'identifier':
            continue
        if node.text == b'__star_pattern_arguments' and (
                node.parent.type != 'argument' or capture(node.parent.parent) != 'arguments'):
            raise ValueError('$arguments$ must occupy the whole argument list')
    found = [n.text.decode()[len(prefix):] for n in nodes(root)
             if n.type == 'identifier' and n.text.startswith(prefix.encode())]
    if sorted(found) != sorted(hole.findall(text)):
        raise ValueError('Placeholders must be complete syntax nodes')
    return root, statement


def capture(pattern):
    if pattern.type == 'identifier':
        name = pattern.text.decode()
        return name[len(prefix):] if name.startswith(prefix) else None
    if pattern.type == 'argument_list' and pattern.text == b'(__star_pattern_arguments)':
        return 'arguments'
    if pattern.type == 'expression_statement' and pattern.text == b'__star_pattern_statement();':
        return 'statement'
    return None


def match(pattern, current, captures):
    key = capture(pattern)
    if key:
        if key == 'arguments':
            if current.type != 'argument_list':
                return False
        elif key == 'statement':
            if not (current.type.endswith('_statement') or current.type == 'block'):
                return False
        elif key == 'identifier':
            if current.type != 'identifier':
                return False
        elif key == 'type':
            if not (current.type.endswith('_type') or current.type in
                    ('identifier', 'generic_name', 'qualified_name', 'alias_qualified_name')):
                return False
        elif not current.is_named and current.type not in ('this', 'base'):
            return False
        if key in captures:
            return captures[key].text == current.text
        captures[key] = current
        return True
    if pattern.type != current.type:
        return False
    if not pattern.child_count:
        return pattern.text == current.text
    return pattern.child_count == current.child_count and all(
        match(a, b, captures) for a, b in zip(pattern.children, current.children))


def render(text, captures):
    def expand(m):
        key = m[1]
        node = captures[key]
        value = node.text.decode()
        if key == 'arguments':
            return value[1:-1]
        if key in ('statement', 'type', 'identifier') or node.type in atomic:
            return value
        return '(' + value + ')'
    return hole.sub(expand, text)


def indexed_types(root, files):
    from query_index import query_index
    path = root / 'analysis-out/index.json'
    status = query_index(path, 'status')
    if not status['fresh']:
        raise ValueError('Type constraints require a fresh Roslyn index: ' + str(status['reasons']))
    manifest = json.loads(path.read_bytes())
    if manifest['Engine'] != 'Roslyn':
        raise ValueError('Expected Roslyn type information')
    result = {}
    for entry in manifest['Types']:
        shard = json.loads((path.parent / entry[1]).read_bytes())
        for target, file, line, column, *_ in shard['References']:
            if target is None or target < 0:
                continue
            if shard['Files'][file] not in files:
                continue
            member = shard['Members'][target]
            if len(member) < 4 or member[3] is None:
                continue
            location = (shard['Files'][file], line, column)
            result.setdefault(location, set()).add(shard['Strings'][member[3]])
    return result


def export_types(root, files, output):
    files = {source(root, f).relative_to(root).as_posix() for f in files}
    hashes = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in files}
    types = indexed_types(root, files)
    rows = [[*key, sorted(values)] for key, values in sorted(types.items())]
    with output.open('x', encoding='utf-8') as stream:
        json.dump(dict(version=1, hashes=hashes, rows=rows), stream, separators=(',', ':'), ensure_ascii=False)


def check_type(file, data, node, expected, types):
    if node.type == 'invocation_expression':
        node = node.child_by_field_name('function')
    if node.type == 'member_access_expression':
        node = node.child_by_field_name('name')
    if node.type not in ('identifier', 'generic_name'):
        raise ValueError(f'{file}: unsupported type constraint on {node.type}')
    line, col = node.start_point
    column = len(data[node.start_byte-col:node.start_byte].decode().encode('utf-16-le')) // 2 + 1
    values = types.get((file, line + 1, column), set())
    if len(values) != 1:
        raise ValueError(f'{file}:{line+1}:{column}: missing or ambiguous Roslyn type')
    return expected in values


def prepare(root, files, search, replacement, constraints, snapshot=None):
    pattern, statement = template(search)
    if capture(pattern):
        raise ValueError('Search requires a concrete outer expression or statement')
    keys = set(hole.findall(search))
    if set(constraints) - keys:
        raise ValueError('Type constraint must name a search placeholder')
    if replacement is not None:
        output, output_statement = template(replacement)
        if output_statement != statement or set(hole.findall(replacement)) - keys:
            raise ValueError('Replacement must use the same root category and known placeholders')
        if not statement and output.type not in atomic:
            replacement = '(' + replacement + ')'
    files = sorted({source(root, f).relative_to(root).as_posix() for f in files})
    if snapshot is not None:
        if not constraints or snapshot['version'] != 1:
            raise ValueError('Use a version 1 type snapshot with --type')
        types = {(f, line, col): set(values) for f, line, col, values in snapshot['rows']}
    else:
        types = indexed_types(root, set(files)) if constraints else {}
    changes, hits = {}, []
    for name in files:
        file = source(root, name)
        if file.suffix.lower() != '.cs':
            raise ValueError('Expected a C# file: ' + name)
        raw = file.read_bytes()
        if snapshot is not None and snapshot['hashes'].get(name) != hashlib.sha256(raw).hexdigest():
            raise ValueError('Stale or missing type snapshot for ' + name)
        bom = codecs.BOM_UTF8 if raw.startswith(codecs.BOM_UTF8) else b''
        data = raw[len(bom):]
        data.decode()
        tree = parser.parse(data)
        if tree.root_node.has_error:
            raise ValueError(f'{name}: {syntax_error(tree)}')
        parts, cursor = [], 0
        for node in nodes(tree.root_node):
            if node.type != pattern.type:
                continue
            captures = {}
            if not match(pattern, node, captures):
                continue
            if any(not check_type(file.relative_to(root).as_posix(), data, captures[key], value, types)
                   for key, value in constraints.items()):
                continue
            if replacement is not None:
                if node.start_byte < cursor:
                    raise ValueError(f'{name}: overlapping matches, narrow the pattern')
                template_text = replacement.replace('\r\n', '\n')
                if b'\r\n' in data:
                    template_text = template_text.replace('\n', '\r\n')
                new = render(template_text, captures).encode()
                if new == node.text:
                    continue
                parts.extend((data[cursor:node.start_byte], new))
                cursor = node.end_byte
            hits.append(dict(file=name, line=node.start_point.row + 1, text=node.text.decode()))
        if parts:
            after = b''.join(parts) + data[cursor:]
            if parser.parse(after).root_node.has_error:
                raise ValueError(f'{name}: replacement produced invalid syntax')
            changes[file] = raw, bom + after
    return changes, hits


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--root', type=Path, default=Path.cwd())
    file_options(cli)
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument('--search')
    action.add_argument('--export-types', type=Path, metavar='NEW_FILE')
    cli.add_argument('--types', type=Path, help='Type snapshot exported for these source files')
    cli.add_argument('--replace')
    cli.add_argument('--type', action='append', default=[], metavar='NAME=TYPE')
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument('--preview', action='store_true')
    mode.add_argument('--apply', metavar='PREVIEW_SHA256')
    args = cli.parse_args()
    if args.apply is not None and args.replace is None:
        cli.error('--apply requires --replace')
    root = args.root.resolve()
    files = source_files(root, args)
    if args.export_types:
        if args.replace or args.type or args.types or args.preview or args.apply:
            cli.error('--export-types only accepts --root and --file')
        export_types(root, files, args.export_types)
        print(json.dumps({'files': len(files), 'snapshot': str(args.export_types)}))
        return
    constraints = dict(item.split('=', 1) for item in args.type)
    snapshot = json.loads(args.types.read_bytes()) if args.types else None
    changes, hits = prepare(root, files, args.search, args.replace, constraints, snapshot)
    if args.replace is None:
        print(json.dumps({'matches': len(hits), 'items': hits}, ensure_ascii=False))
    elif not changes:
        sys.exit('No changes')
    elif args.apply is None:
        preview(root, changes)
    else:
        apply(root, changes, args.apply)
        print(json.dumps({'files': len(changes), 'replacements': len(hits)}))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f'ERROR: {error}')
