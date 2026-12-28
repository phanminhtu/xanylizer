"""Preview a narrow set of GetObjectValue replacements using a fresh Roslyn index."""
import argparse
import difflib
import hashlib
import json
from pathlib import Path
import subprocess

from csharp_syntax import parse_source, source_position
from csharp_type_catalog import type_catalog
from csharp_type_uses import TYPE_DECLARATIONS
from query_index import Index

RUNTIME_HELPERS = 'System.Runtime.CompilerServices.RuntimeHelpers'


def verify_tracked_source(root, file, raw):
    """Check the source against the indexed Git tree even with assume-unchanged set."""
    def git(*args, data=None):
        return subprocess.run(['git', '-C', str(root), '--literal-pathspecs', *args], input=data,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout

    try:
        tracked = git('ls-files', '-z', '--full-name', '--error-unmatch', '--', file).decode().split('\0')
        if len(tracked) != 2 or tracked[1]:
            raise ValueError('Expected one tracked source file.')
        expected = git('rev-parse', 'HEAD:' + tracked[0]).strip()
        actual = git('hash-object', '--path=' + file, '--stdin', data=raw).strip()
    except (OSError, subprocess.CalledProcessError) as error:
        raise ValueError('Source must be tracked in the index source tree.') from error
    if expected != actual:
        raise ValueError('Source differs from the indexed Git tree.')


def safe_cast_preview(project, evaluated, index, file, root=None, diff=False):
    project = Path(project).resolve()
    root = Path(root).resolve() if root else project.parent
    path = (root / file).resolve()
    if not path.is_relative_to(root):
        raise ValueError('File is outside the project root.')
    relative = path.relative_to(root).as_posix()
    if (index.data.get('Format') != 2 or index.data.get('Engine') != 'Roslyn' or
            index.data.get('AnalysisLevel') != 'Semantic' or not index.query('status')['fresh']):
        raise ValueError('A fresh semantic Roslyn index is required.')
    index_types = {row[0] for row in index.data['Types']}
    index_root = (index.path.parent / index.data.get('SourceRoot', '..')).resolve()
    if not path.is_relative_to(index_root):
        raise ValueError('File is outside the index source root.')
    index_file = path.relative_to(index_root).as_posix()
    catalog = type_catalog(project, evaluated, root)
    if catalog['issues']:
        raise ValueError('The type catalog contains issues.')
    entry = next((f for f in catalog['files'] if f['file'] == relative), None)
    if not entry:
        raise ValueError('File is not in the evaluated Compile items.')
    if any(t['key'] == RUNTIME_HELPERS for t in catalog['types']):
        raise ValueError('A source declaration shadows RuntimeHelpers.')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != entry['sha256']:
        raise ValueError('Source changed after catalog creation.')
    verify_tracked_source(index_root, index_file, raw)
    codec, tree = parse_source(raw)
    owners = {d['start_byte']: t['key'] for t in catalog['types'] if not t['conflict']
              for d in t['declarations'] if d['file'] == relative}

    def text(node):
        return raw[node.start_byte:node.end_byte].decode(codec) if node else ''

    def owner(node):
        while node.parent:
            node = node.parent
            if node.type in TYPE_DECLARATIONS:
                name = node.child_by_field_name('name')
                return owners.get(name.start_byte) if name else None
        return None

    def at(node, declaring):
        pos = source_position(raw, node, codec, index_file)
        return index.at(declaring, index_file, pos['line'], pos['column'], limit=0)['items']

    def symbol(node, declaring, relation, kinds):
        rows = [r['symbol'] for r in at(node, declaring) if r['relation'] == relation and
                r['symbol'] and r['symbol']['kind'] in kinds and r['symbol']['id']]
        return rows[0] if len(rows) == 1 else None

    def string_cast(node):
        return (node and node.type == 'cast_expression' and
                text(node.child_by_field_name('type')) == 'string')

    def shape(call, declaring):
        parent = call.parent
        if string_cast(parent) and parent.child_by_field_name('value') == call:
            return 'cast'
        if not parent or parent.type != 'variable_declarator':
            return None
        name = parent.child_by_field_name('name')
        declaration = parent.parent
        local = declaration.parent if declaration else None
        if (not name or not declaration or declaration.type != 'variable_declaration' or
                text(declaration.child_by_field_name('type')) != 'object' or
                sum(c.type == 'variable_declarator' for c in declaration.named_children) != 1 or
                not local or local.type != 'local_declaration_statement' or
                any(c.type == 'modifier' for c in local.named_children) or
                not local.parent or local.parent.type != 'block'):
            return None
        statements = [c for c in local.parent.named_children if c.type != 'comment']
        i = statements.index(local)
        if i + 1 >= len(statements) or statements[i + 1].type != 'return_statement':
            return None
        returned = statements[i + 1].named_children
        if len(returned) != 1 or not string_cast(returned[0]):
            return None
        use = returned[0].child_by_field_name('value')
        if not use or use.type != 'identifier' or text(use) != text(name):
            return None
        declaration_symbol = symbol(name, declaring, 'declaration', {'Local'})
        use_symbol = symbol(use, declaring, 'reference', {'Local'})
        if not declaration_symbol or not use_symbol or declaration_symbol['id'] != use_symbol['id']:
            return None
        return 'local_return'

    edits, skipped = [], []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        stack.extend(reversed(node.named_children))
        if node.type != 'invocation_expression':
            continue
        function = node.child_by_field_name('function')
        name = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else function
        if not name or text(name) != 'GetObjectValue':
            continue
        pos = source_position(raw, name, codec, relative)
        declaring = owner(node)
        arguments = node.child_by_field_name('arguments')
        args = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
        value = args[0].named_children[0] if (len(args) == 1 and args[0].type == 'argument' and
                len(args[0].named_children) == 1 and not args[0].child_by_field_name('name') and
                not any(c.type in ('ref', 'out', 'in') for c in args[0].children)) else None
        reason = None
        if declaring not in index_types or entry['preprocessor_present']:
            reason = 'unsupported_owner_or_condition'
        elif text(function) not in ('GetObjectValue', 'RuntimeHelpers.GetObjectValue', RUNTIME_HELPERS + '.GetObjectValue'):
            reason = 'unsupported_receiver'
        elif not value or value.type != 'identifier' or any(x in text(node) for x in ('/*', '//')):
            reason = 'unsupported_argument_or_trivia'
        elif not (form := shape(node, declaring)):
            reason = 'unsupported_cast'
        else:
            references = [r['symbol'] for r in at(name, declaring) if r['relation'] == 'reference' and
                          r['kind'] == 'Invocation' and r['symbol'] and r['symbol']['kind'] == 'Method' and
                          r['symbol']['type'] == RUNTIME_HELPERS and
                          r['symbol']['name'].startswith(RUNTIME_HELPERS + '.GetObjectValue(') and
                          r['symbol']['id'] is None]
            argument = symbol(value, declaring, 'reference', {'Parameter', 'Local'})
            details = index.query('symbol', argument['id'], detail=True) if argument else []
            if len(references) != 1 or len(details) != 1 or (details[0].get('value_type') or '').rstrip('?') != 'object':
                reason = 'unverified_binding_or_argument_type'
        if reason:
            skipped.append({'position': pos, 'reason': reason})
        else:
            edits.append({'start_byte': node.start_byte, 'end_byte': node.end_byte,
                          'text': '(' + text(value) + ')', 'shape': form, 'position': pos})
    if hashlib.sha256(path.read_bytes()).hexdigest() != entry['sha256']:
        raise ValueError('Source changed during preview.')
    result = {'semantic': False, 'evidence': 'Roslyn index', 'file': relative, 'sha256': entry['sha256'],
              'edits': edits, 'skipped': skipped, 'writes_source': False}
    if diff:
        after = raw
        for edit in reversed(edits):
            after = after[:edit['start_byte']] + edit['text'].encode(codec) + after[edit['end_byte']:]
        result['diff'] = ''.join(difflib.unified_diff(
            raw.decode(codec).removeprefix('\ufeff').splitlines(keepends=True),
            after.decode(codec).removeprefix('\ufeff').splitlines(keepends=True), fromfile=relative, tofile=relative))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--index', type=Path, required=True)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--file', type=Path, required=True)
    parser.add_argument('--diff', action='store_true')
    args = parser.parse_args()
    try:
        result = safe_cast_preview(args.project, args.evaluated, Index(args.index), args.file, args.root, args.diff)
    except (ImportError, OSError, ValueError, KeyError, IndexError) as error:
        parser.exit(1, 'Safe cast preview failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
