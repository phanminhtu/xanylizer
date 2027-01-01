"""Preview named arguments for supported same-type identity matches. Never writes source."""
import argparse
import difflib
import hashlib
import json
from pathlib import Path

from csharp_method_candidates import method_candidates
from csharp_syntax import parse_source


def apply_insertions(raw, edits, codec):
    """Build preview bytes from distinct original byte offsets."""
    for edit in sorted(edits, key=lambda e: e['byte'], reverse=True):
        offset = edit['byte']
        raw = raw[:offset] + edit['text'].encode(codec) + raw[offset:]
    return raw


def named_preview(project, evaluated, file, root=None, diff=False):
    project = Path(project).resolve()
    root = Path(root).resolve() if root else project.parent
    path = (root / file).resolve()
    if not path.is_relative_to(root):
        raise ValueError('File is outside the project root.')
    relative = path.relative_to(root).as_posix()
    result = method_candidates(project, evaluated, root, include_edits=True)
    if result['issues']:
        raise ValueError('The method catalog contains issues.')
    hashes = result['source_hashes']
    if relative not in hashes:
        raise ValueError('File is not in the evaluated Compile items.')

    def read_verified(name):
        source = (root / name).resolve()
        if not source.is_relative_to(root):
            raise ValueError('Source is outside the project root.')
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != hashes[name]:
            raise ValueError('Source changed after catalog creation: ' + name)
        return raw

    raw = read_verified(relative)
    codec, _ = parse_source(raw)
    edits, skipped = [], 0
    verified = {relative}
    for call in result['calls']:
        if call['position']['file'] != relative:
            continue
        if call['identity_reason'] != 'identity_match' or not call.get('argument_starts'):
            skipped += 1
            continue
        target = next(m for m in call['candidates'] if m['position'] == call['identity_hint'])
        names = target.get('parameter_names', [])
        starts = call['argument_starts']
        if len(names) != len(starts) or any(not n or not n.removeprefix('@').isidentifier() for n in names):
            skipped += 1
            continue
        target_file = target['position']['file']
        if target_file not in verified:
            read_verified(target_file)
            verified.add(target_file)
        edits.extend({'byte': start, 'text': name + ': '} for start, name in zip(starts, names))
    if len({edit['byte'] for edit in edits}) != len(edits):
        raise ValueError('Duplicate insertion offsets.')
    edits.sort(key=lambda edit: edit['byte'])
    output = {'semantic': False, 'file': relative, 'sha256': hashes[relative],
              'edits': edits, 'skipped_calls': skipped}
    if diff:
        after = apply_insertions(raw, edits, codec)
        before_lines = raw.decode(codec).removeprefix('\ufeff').splitlines(keepends=True)
        after_lines = after.decode(codec).removeprefix('\ufeff').splitlines(keepends=True)
        output['diff'] = ''.join(difflib.unified_diff(before_lines, after_lines, fromfile=relative, tofile=relative))
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--file', type=Path, required=True)
    parser.add_argument('--diff', action='store_true')
    parser.add_argument('--syntax-index', type=Path, help='Read-only bounded source invocation hints from a fresh Python Syntax V2 index; never authorizes apply.')
    args = parser.parse_args()
    try:
        if args.syntax_index:
            from csharp_named_index_preview import indexed_named_preview
            result = indexed_named_preview(args.project, args.evaluated, args.file, args.syntax_index, args.root, args.diff)
        else:
            result = named_preview(args.project, args.evaluated, args.file, args.root, args.diff)
    except (ImportError, OSError, ValueError, KeyError, IndexError, TypeError) as error:
        parser.exit(1, 'Named argument preview failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
