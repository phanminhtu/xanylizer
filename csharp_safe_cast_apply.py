"""Apply a Python safe cast preview after Roslyn binding and compilation validation."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from csharp_designer_move import Document, apply, digest, fingerprint
from csharp_index_evidence import compiler_evidence, verify_compiler_source
from csharp_safe_cast_preview import safe_cast_preview
from query_index import Index


def plan_changes(doc, edits, compilation):
    changes, after, end = [], doc.raw, len(doc.raw)
    for edit in reversed(edits):
        start, stop = edit['start_byte'], edit['end_byte']
        if not 0 <= start < stop <= end:
            raise ValueError('Invalid or overlapping replacements.')
        prefix = doc.raw[:start].decode('utf-8-sig')
        original = doc.raw[start:stop].decode('utf-8')
        changes.append({'Start': len(prefix.encode('utf-16-le')) // 2,
                        'Length': len(original.encode('utf-16-le')) // 2, 'Text': edit['text']})
        after = after[:start] + edit['text'].encode('utf-8') + after[stop:]
        end = start
    return after, {'Path': doc.file, 'Before': digest(doc.raw),
                   'CompilationFingerprint': compilation, 'Edits': list(reversed(changes))}


def validate(project, plan, validator):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'plan.json'
        path.write_text(json.dumps(plan), encoding='utf-8')
        result = subprocess.run(['dotnet', str(validator), str(project), 'safe-cast-validate', '--plan', str(path)],
                                text=True, capture_output=True)
        if result.returncode or not json.loads(result.stdout).get('Valid'):
            raise ValueError('Compiler validation failed: ' + (result.stderr or result.stdout).strip())


def run(project, evaluated, index_path, file, validator, apply_hash=None, diff=False):
    project = Path(project).resolve()
    index = Index(index_path)
    _, sources, compilation = compiler_evidence(index.path, project)
    if not compilation or index.data.get('CompilerErrors') or index.data.get('WorkspaceDiagnostics'):
        raise ValueError('A clean compiler index with a compilation fingerprint is required.')
    path = (project.parent / file).resolve()
    if not path.is_relative_to(project.parent):
        raise ValueError('File is outside the project root.')
    doc = Document(path, project.parent)
    verify_compiler_source(path, doc.raw, sources)
    preview = safe_cast_preview(project, evaluated, index, doc.file, diff=diff)
    if preview['sha256'] != digest(doc.raw):
        raise ValueError('Source changed during planning.')
    after, plan = plan_changes(doc, preview['edits'], compilation)
    token = digest((fingerprint([(doc, after)]) + compilation).encode('utf-8'))
    if apply_hash is not None and apply_hash.lower() != token:
        raise ValueError('Preview hash changed. Run preview again.')
    if preview['edits']:
        validate(project, plan, validator)
        if path.read_bytes() != doc.raw:
            raise ValueError('Source changed during validation.')
        if apply_hash is not None:
            apply([(doc, after)])
    elif apply_hash is not None:
        raise ValueError('The plan has no replacements.')
    return dict(preview, Preview=apply_hash is None, SHA256=token, Validated=bool(preview['edits']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--index', type=Path, required=True)
    parser.add_argument('--file', type=Path, required=True)
    parser.add_argument('--validator-dll', type=Path, default=os.environ.get('XANYLIZER_VALIDATOR_DLL'))
    parser.add_argument('--apply', metavar='SHA256')
    parser.add_argument('--diff', action='store_true')
    args = parser.parse_args()
    try:
        if not args.validator_dll:
            raise ValueError('Provide --validator-dll or run through Xanylizer.')
        result = run(args.project, args.evaluated, args.index, args.file, Path(args.validator_dll).resolve(),
                     args.apply, args.diff)
    except (ImportError, OSError, ValueError, KeyError, IndexError) as error:
        parser.exit(1, 'Safe cast application failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
