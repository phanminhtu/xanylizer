"""Read-only audit of actual C# edit previews against a fresh compiler index.

Never passes --apply, never writes application files, and reports unsupported
or empty operations separately from validated proposals. Run after the normal
compiler/index verification, in its same clean checkout and configuration.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

TOOL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
from csharp_index_evidence import compiler_evidence, verify_compiler_source
from csharp_preprocessor import symbol_names
from project_evidence import msbuild_evidence
from query_index import Index

STAR_NAMED = [
    'src/Presentation/WinForms/MyControl/BaseControl/xCombo.Event.cs',
    'src/Presentation/WinForms/MyControl/BaseControl/xStatus.Layout.cs',
    'src/Presentation/WinForms/BaseForm/DialogSys/Extra.cs',
]
STAR_DESIGNER = 'src/Presentation/WinForms/BaseForm/BaseMasterControl.cs'
CONTROL_FIELDS = ('Class', 'File', 'Line', 'Type', 'Target', 'Member', 'Location', 'Review')
GIT_SCOPE = ['--', '.', ':(exclude,glob)**/analysis-out/**', ':(exclude)AGENTS.md']
RUNTIME_HELPERS = 'System.Runtime.CompilerServices.RuntimeHelpers'


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def file_digest(path):
    return digest(path.read_bytes())


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.PIPE)


def source_state(root, sources, references, selected):
    status = git(root, 'status', '--porcelain', '--untracked-files=normal', *GIT_SCOPE)
    diff = git(root, 'diff', '--binary', *GIT_SCOPE)
    cached = git(root, 'diff', '--cached', '--binary', *GIT_SCOPE)
    hashes = {}
    for path in sorted(sources, key=str):
        raw = path.read_bytes()
        verify_compiler_source(path, raw, sources)
        hashes[path.relative_to(root).as_posix()] = digest(raw)
    return {
        'commit': git(root, 'rev-parse', 'HEAD').decode().strip(),
        'clean': not (status or diff or cached),
        'status_sha256': digest(status),
        'diff_sha256': digest(diff),
        'cached_diff_sha256': digest(cached),
        'compiler_source_count': len(hashes),
        'compiler_source_sha256': digest(json.dumps(hashes, sort_keys=True).encode()),
        'reference_count': len(references),
        'reference_sha256': digest(json.dumps({str(p): file_digest(p) for p in references},
                                                  sort_keys=True).encode()),
        'selected_file_sha256': {f: hashes[f] for f in sorted(selected)},
    }


def runtime_helper_positions(index):
    result = []
    for entry in index.data['Types']:
        path = (index.path.parent / entry[1]).resolve()
        if not path.is_relative_to(index.path.parent):
            raise ValueError('Shard outside index directory.')
        shard = index.verified_shard(path, entry[5])
        if shard['Type'] != entry[0]:
            raise ValueError('Shard owner mismatch.')
        foreign = {}
        for ordinal, row in enumerate(shard.get('Foreign', ())):
            owner = shard['Types'][row[0]]
            name = owner + row[1] if row[1].startswith('.') else row[1]
            if owner == RUNTIME_HELPERS and name.startswith(owner + '.GetObjectValue(') and row[2] == 'Method':
                foreign[-1 - ordinal] = name
        for target, fid, line, col, _, kind in shard['References']:
            if target in foreign and index.data['Kinds'][kind] == 'Invocation':
                result.append((shard['Files'][fid], line, col, foreign[target]))
    return sorted(result)


def run(command, root, env, timeout):
    try:
        process = subprocess.run([str(p) for p in command], cwd=root, env=env, capture_output=True,
                                 encoding='utf-8', errors='replace', timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        return {'status': 'error', 'error_category': type(error).__name__}, ''
    proof = {'status': 'ok' if process.returncode == 0 else 'error', 'exit_code': process.returncode,
             'stdout_sha256': digest(process.stdout.encode()), 'stderr_sha256': digest(process.stderr.encode())}
    return proof, process.stdout


def parse_json(proof, raw):
    if proof['status'] != 'ok':
        return None
    try:
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError('Expected JSON object.')
        return result
    except (ValueError, TypeError):
        proof.update(status='error', error_category='invalid_json')
        return None


def roslyn_replacement(command, root, env, timeout, named):
    proof, raw = run(command, root, env, timeout)
    if proof['status'] != 'ok':
        return proof
    pattern = (r'^PREVIEW \| Calls: (\d+) \| Named: (\d+) \| Changed: (\d+) \| Skipped: (\d+) \| Files: (\d+)$'
               if named else r'^PREVIEW \| Files: (\d+) \| Removed: (\d+) \| Remaining: (\d+)$')
    match = re.search(pattern, raw, re.MULTILINE)
    token = re.search(r'^--apply ([0-9a-fA-F]{64})$', raw, re.MULTILINE)
    if not match or not token:
        return dict(proof, status='error', error_category='unrecognized_preview_summary')
    keys = ('calls', 'already_named', 'edits', 'skipped', 'files') if named else ('files', 'edits', 'remaining')
    return dict(proof, preview_sha256=token[1].lower(), **dict(zip(keys, map(int, match.groups()))))


def python_replacement(kind, project, evaluated, index, file, dll, root, env, timeout):
    command = [sys.executable, TOOL / 'xanylizer.py', kind + '-preview', project, '--evaluated', evaluated,
               '--file', file]
    if kind == 'safe-cast':
        command += ['--index', index]
    proof, raw = run(command, root, env, timeout)
    result = parse_json(proof, raw)
    if result is None:
        return proof
    edits = result.get('edits')
    if not isinstance(edits, list):
        return dict(proof, status='error', error_category='missing_edits')
    proof.update(edits=len(edits), source_sha256=result.get('sha256'),
                 semantic=result.get('semantic'), validation='not_applicable_empty' if not edits else 'pending')
    if kind == 'named':
        proof['skipped_calls'] = result.get('skipped_calls')
    else:
        proof['skipped_reasons'] = dict(Counter(row.get('reason', 'unknown') for row in result.get('skipped', ())))
    if not edits:
        return proof
    # These entrypoints are explicit previews unless --apply is supplied.
    validated, val_raw = run([sys.executable, TOOL / 'xanylizer.py', kind + '-apply-python', project,
                              '--evaluated', evaluated, '--index', index, '--file', file, '--validator-dll', dll],
                             root, env, timeout)
    val = parse_json(validated, val_raw)
    proof['validator'] = validated
    if (val is not None and val.get('Preview') is True and val.get('Validated') is True and
            val.get('edits') == edits and val.get('sha256') == result.get('sha256')):
        proof['validation'] = 'validated_subset'
        proof['validated_preview_sha256'] = val.get('SHA256')
    else:
        proof['validation'] = 'error_or_plan_changed'
        proof['status'] = 'error'
    return proof


def replacement_audit(kind, project, evaluated, index, file, dll, root, env, timeout):
    named = kind == 'named'
    option = ['--named-arguments', 'add'] if named else ['--safe-get-object-value']
    oracle = roslyn_replacement(['dotnet', dll, 'replace', *option, '--project', project, '--file', file, '--preview'],
                                root, env, timeout, named)
    python = python_replacement(kind, project, evaluated, index, file, dll, root, env, timeout)
    if oracle['status'] != 'ok' or python['status'] != 'ok':
        outcome = 'error'
    elif python['edits'] == 0:
        outcome = 'empty_both' if oracle['edits'] == 0 else 'unsupported_python_scope'
    elif python['validation'] == 'validated_subset':
        # Validator verifies the narrow Python plan by exact positions and
        # compiler rules. The broader text oracle is not an offset export.
        outcome = 'validated_nonempty_subset'
    else:
        outcome = 'unverified'
    return {'file': file, 'outcome': outcome, 'roslyn': oracle, 'python': python}


def designer_audit(project, evaluated, index, file, dll, root, env, timeout, data):
    oracle, _ = run(['dotnet', dll, project, 'designer'], root, env, timeout)
    python, raw = run([sys.executable, TOOL / 'xanylizer.py', 'designer-scan', project, '--evaluated', evaluated,
                       '--index', index, '--file', file], root, env, timeout)
    result = parse_json(python, raw)
    report = {'file': file, 'roslyn': oracle, 'python': python}
    if oracle['status'] != 'ok' or result is None:
        return dict(report, outcome='error')
    path = root / 'analysis-out/designer/index.json'
    try:
        actual = json.loads(path.read_bytes())
        if (actual['SourceCommit'] != data['SourceCommit'] or actual['SourceFingerprint'] != data['SourceFingerprint'] or
                actual['IsDirty'] or actual['WorkspaceDiagnostics'] or actual['CompilerErrors'] or
                not actual['ControlTypeResolved']):
            raise ValueError('Designer compiler evidence differs.')
        expected = [row for row in actual['ControlsOutsideInitializeComponent'] if row['File'] == file]
        inferred = result['controls']
        count = lambda rows: Counter(tuple(row[key] for key in CONTROL_FIELDS) for row in rows)
        a, b = count(expected), count(inferred)
        def rows(counter):
            return [dict(zip(CONTROL_FIELDS, key), multiplicity=n)
                    for key, n in sorted(counter.items(), key=lambda p: repr(p[0]))]
        return dict(report, outcome='match' if a == b and not result['issues'] and not result['unresolved'] else 'different_or_unresolved',
                    roslyn_controls=len(expected), python_controls=len(inferred), exact_counter_equal=a == b,
                    roslyn_only=rows(a - b), python_only=rows(b - a), unresolved=result['unresolved'], issues=result['issues'])
    except (OSError, KeyError, TypeError, ValueError):
        return dict(report, outcome='error', error_category='invalid_designer_report')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--dll', type=Path, required=True)
    parser.add_argument('--index', type=Path, required=True)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--expected-source', required=True)
    parser.add_argument('--expected-analyzer', required=True)
    parser.add_argument('--named-file', action='append', help='Override the STAR named preview candidates.')
    parser.add_argument('--designer-file', default=STAR_DESIGNER)
    parser.add_argument('--safe-fallback-file', default=STAR_DESIGNER)
    parser.add_argument('--safe-limit', type=int, default=2)
    parser.add_argument('--timeout', type=int, default=240)
    args = parser.parse_args()
    project, dll, evaluated, index_path = (p.resolve() for p in (args.project, args.dll, args.evaluated, args.index))
    root = project.parent
    result = {'format': 1, 'source_expected': args.expected_source, 'analyzer_expected': args.expected_analyzer}
    try:
        if args.safe_limit < 1 or args.timeout < 1:
            raise ValueError('Positive limits required.')
        analyzer = git(TOOL, 'rev-parse', 'HEAD').decode().strip()
        index = Index(index_path)
        data = index.data
        if (analyzer != args.expected_analyzer or data.get('SourceCommit') != args.expected_source or
                data.get('CompilerErrors') or data.get('WorkspaceDiagnostics')):
            raise ValueError('Unexpected analyzer/source or compiler diagnostics.')
        options, sources, compilation = compiler_evidence(index_path, project)
        evidence = msbuild_evidence(evaluated, project)
        if not compilation:
            raise ValueError('No compilation fingerprint.')
        compile_paths = {(root / row.get('FullPath', row['Identity'])).resolve() for row in evidence['items'].get('Compile', ())}
        if (compile_paths != set(sources) or options.get('UnmappedTrees') != 0 or
                symbol_names(evidence['properties']['DefineConstants']) != set(options['PreprocessorSymbols'])):
            raise ValueError('Compiler/evaluated input mismatch.')
        references = sorted({(root / row.get('FullPath', row['Identity'])).resolve()
                             for row in evidence['items'].get('ReferencePath', ())}, key=str)
        if not references:
            raise ValueError('No evaluated compiler reference paths.')
        positions = runtime_helper_positions(index)
        counts = Counter(row[0] for row in positions)
        def normalize_file(file):
            path = (root / file).resolve()
            if not path.is_relative_to(root) or path not in sources:
                raise ValueError('Selected preview file absent from compiler inputs.')
            return path.relative_to(root).as_posix()

        safe_files = [normalize_file(file) for file, _ in
                      sorted(counts.items(), key=lambda p: (-p[1], p[0]))[:args.safe_limit]]
        named_files = [normalize_file(file) for file in (args.named_file or STAR_NAMED)]
        if not safe_files:
            safe_files = [normalize_file(args.safe_fallback_file)]
        designer_file = normalize_file(args.designer_file)
        selected = set(named_files + safe_files + [designer_file])
        if any(not (root / file).resolve().is_relative_to(root) or (root / file).resolve() not in sources
               for file in selected):
            raise ValueError('Selected preview file absent from compiler inputs.')
        before = source_state(root, sources, references, selected)
        if not before['clean'] or before['commit'] != args.expected_source:
            raise ValueError('Clean exact source checkout required.')
        result.update(analyzer=analyzer, dll_sha256=file_digest(dll), manifest_sha256=index.manifest_digest,
                      compilation_fingerprint=compilation, evaluated_sha256=evidence['sha256'],
                      compiler_inputs_verified=True, before=before,
                      runtime_helpers_oracle={'positions': len(positions), 'files': dict(counts),
                                              'selected_files': safe_files, 'has_external_invocations': bool(positions)})
        env = dict(os.environ, XANYLIZER_UPDATE_AGENTS='0', XANYLIZER_CSHARP_CACHE='0', PYTHONUTF8='1')
        env.pop('XANYLIZER_INDEX_PROJECT', None)
        env.pop('XANYLIZER_DEEPFULL', None)
        result['named'] = [replacement_audit('named', project, evaluated, index_path, file, dll, root, env, args.timeout)
                           for file in named_files]
        result['safe_cast'] = [replacement_audit('safe-cast', project, evaluated, index_path, file, dll, root, env, args.timeout)
                               for file in safe_files]
        result['designer'] = designer_audit(project, evaluated, index_path, designer_file, dll, root, env, args.timeout, data)
        after = source_state(root, sources, references, selected)
        result['after'] = after
        result['source_unchanged'] = before == after
        result['index_and_evidence_unchanged'] = (file_digest(index_path) == index.manifest_digest and
                                                  file_digest(evaluated) == evidence['sha256'] and
                                                  Index(index_path).query('status')['fresh'])
        result['audit_status'] = 'completed' if result['source_unchanged'] and result['index_and_evidence_unchanged'] else 'integrity_error'
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        result.update(audit_status='blocked', error_category=type(error).__name__, error=str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    # Unsupported/empty/validation errors are audit findings, not binding
    # gate failures. Integrity/evidence failures fail this separate audit.
    return 0 if result['audit_status'] == 'completed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
