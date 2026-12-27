"""Preview and apply a JSON array of literal edits to UTF-8 source files."""
import argparse
import codecs
import difflib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def source(root, name):
    path = Path(name)
    if not name or path.anchor or '..' in path.parts or any(
            part.lower() in ('.git', 'analysis-out') or ':' in part for part in path.parts):
        raise ValueError(f'Invalid source path: {name}')
    file = root / path
    if file.resolve(strict=True) != file or not file.is_file():
        raise ValueError(f'Expected regular file without symlinks: {name}')
    return file


def offset(lines, line, column):
    # Roslyn columns count UTF-16 code units, including surrogate pairs.
    if not 1 <= line <= len(lines):
        raise ValueError('Invalid span line')
    raw = lines[line - 1].rstrip('\r\n').encode('utf-16-le')
    end = (column - 1) * 2
    if not 0 <= end <= len(raw):
        raise ValueError('Invalid span column')
    return sum(map(len, lines[:line - 1])) + len(raw[:end].decode('utf-16-le'))


def prepare(root, plan):
    if not isinstance(plan, list) or not plan:
        raise ValueError('Expected a nonempty array of edits')
    index = root / 'analysis-out/index.json'
    checked = False
    files = {}
    for edit in plan:
        if not isinstance(edit, dict) or set(edit) - {'file', 'symbol', 'old', 'new', 'count'}:
            raise ValueError('Invalid edit fields')
        old, new, count = edit['old'], edit['new'], edit['count']
        if not isinstance(old, str) or not old or not isinstance(new, str) or old == new:
            raise ValueError('Expected nonempty old text and different new text')
        if type(count) is not int or count < 1 or ('file' in edit) == ('symbol' in edit):
            raise ValueError('Specify one file or symbol and a positive count')
        span = None
        if 'symbol' in edit:
            from query_index import query_index
            if not checked:
                if query_index(index, 'stats')['engine'] != 'Roslyn':
                    raise ValueError('Symbol edits require Roslyn columns')
                status = query_index(index, 'status')
                if not status['fresh']:
                    raise ValueError(f"Stale index: {status['reasons']}")
                checked = True
            target = edit['symbol']
            if not isinstance(target, str) or not target.rpartition('#')[2].isdigit() or '#' not in target:
                raise ValueError('Use an exact Type#ID from query_index.py')
            rows = query_index(index, 'symbol', target, detail=True)
            if len(rows) != 1 or rows[0]['id'] != target or len(rows[0].get('source_spans', [])) != 1:
                raise ValueError(f'Expected one exact source span: {target}')
            name, *span = rows[0]['source_spans'][0]
        else:
            name = edit['file']
        file = source(root, name)
        if file not in files:
            data = file.read_bytes()
            text = data.decode('utf-8-sig')
            if '\0' in text or '\r' in text.replace('\r\n', '') or (
                    '\r\n' in text and '\n' in text.replace('\r\n', '')):
                raise ValueError(f'Binary or unsupported line endings: {name}')
            files[file] = data, text, []
        data, text, changes = files[file]
        start, end = 0, len(text)
        if span:
            lines = [line + '\n' for line in text.split('\n')]
            start, end = offset(lines, *span[:2]), offset(lines, *span[2:])
        newline = '\r\n' if '\r\n' in text else '\n'
        old, new = (s.replace('\r\n', '\n').replace('\n', newline) for s in (old, new))
        if '\r' in old.replace('\r\n', '') or old == new or '\r' in new.replace('\r\n', '') or '\0' in new:
            raise ValueError(f'Invalid replacement: {name}')
        found = text.count(old, start, end)
        if found != count:
            raise ValueError(f'{name}: expected {count} matches, found {found}')
        for _ in range(count):
            pos = text.index(old, start, end)
            start = pos + len(old)
            changes.append((pos, start, new))

    result = {}
    for file, (data, text, changes) in files.items():
        parts, cursor = [], 0
        for start, end, new in sorted(changes):
            if start < cursor:
                raise ValueError(f'Overlapping edits: {file}')
            parts.extend((text[cursor:start], new))
            cursor = end
        parts.append(text[cursor:])
        encoding = 'utf-8-sig' if data.startswith(codecs.BOM_UTF8) else 'utf-8'
        result[file] = data, ''.join(parts).encode(encoding)
    return result


def token(root, changes):
    manifest = [(file.relative_to(root).as_posix(), hashlib.sha256(before).hexdigest(),
                 hashlib.sha256(after).hexdigest()) for file, (before, after) in changes.items()]
    return hashlib.sha256(json.dumps(sorted(manifest)).encode()).hexdigest()


def apply(root, changes, expected):
    if expected != token(root, changes):
        raise ValueError('Preview mismatch. Run preview again.')
    staged, written = {}, []
    try:
        for file, (before, after) in changes.items():
            with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as temp:
                staged[file] = Path(temp.name)
                temp.write(after)
            shutil.copymode(file, staged[file])
        for file, (before, after) in changes.items():
            if source(root, str(file.relative_to(root))).read_bytes() != before:
                raise ValueError(f'File changed: {file}')
            os.replace(staged[file], file)
            written.append(file)
    except (OSError, ValueError, KeyboardInterrupt):
        for file in reversed(written):
            before, after = changes[file]
            if source(root, str(file.relative_to(root))).read_bytes() == after:
                file.write_bytes(before)
        raise
    finally:
        for temp in staged.values():
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', help='JSON file or - for stdin')
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--apply', metavar='PREVIEW_SHA256')
    args = parser.parse_args()
    root = args.root.resolve()
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    plan = json.loads(sys.stdin.buffer.read() if args.plan == '-' else Path(args.plan).read_bytes())
    changes = prepare(root, plan)
    if args.apply is not None:
        apply(root, changes, args.apply)
        print(json.dumps({'files': len(changes), 'replacements': sum(e['count'] for e in plan)}))
    else:
        preview(root, changes)


def preview(root, changes):
    for file, (before, after) in changes.items():
        name = file.relative_to(root).as_posix()
        lines = (data.decode('utf-8-sig').splitlines(keepends=True) for data in (before, after))
        for line in difflib.unified_diff(*lines, 'a/' + name, 'b/' + name, lineterm='\n'):
            print(line.rstrip('\r\n'))
            if not line.endswith('\n'):
                print(r'\ No newline at end of file')
    print('--apply', token(root, changes))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.CalledProcessError) as error:
        sys.exit(f'ERROR: {error}')
