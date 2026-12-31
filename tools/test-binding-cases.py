"""Test one isolated C# binding fixture, or all fixtures independently."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from csharp_syntax_index import build_index
from query_index import Index

CASES = ROOT / 'tests' / 'binding'
KINDS = {'call': 'SyntaxInvocation', 'read': 'SyntaxRead',
         'write': 'SyntaxWrite', 'readwrite': 'SyntaxReadWrite'}


def git(root, *arguments):
    subprocess.run(['git', '-C', str(root), *arguments], check=True, capture_output=True)


def run_case(case, roslyn_dll=None):
    source = case.read_text(encoding='utf-8')
    targets, expected = {}, {}
    for line, content in enumerate(source.splitlines(), 1):
        marker = re.search(r'//\s*(target|call|read|write|readwrite|skip)(?::(\w+(?:,\w+)*))?\s*$', content)
        if not marker:
            continue
        kind, name = marker.groups()
        if kind == 'target':
            if name in targets:
                raise ValueError('Duplicate target: ' + name)
            targets[name] = line
        else:
            expected[line] = (kind, name)
    if not targets or not expected:
        raise ValueError('Fixture requires targets and expectations.')
    for kind, names in expected.values():
        if kind != 'skip':
            for name in names.split(','):
                if name not in targets:
                    raise ValueError('Unknown target: ' + name)
    with tempfile.TemporaryDirectory(prefix='xany-binding-') as directory:
        root = Path(directory)
        project = root / 'Fixture.csproj'
        project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                           '<TargetFramework>net9.0</TargetFramework>'
                           '</PropertyGroup></Project>', encoding='utf-8')
        (root / 'Case.cs').write_text(source, encoding='utf-8')
        (root / '.gitignore').write_text('bin/\nobj/\nanalysis-out/\n', encoding='utf-8')
        git(root, 'init', '-q')
        git(root, 'add', '.')
        git(root, '-c', 'user.name=Binding Test', '-c', 'user.email=test@example.invalid', '-c', 'commit.gpgsign=false',
            'commit', '-qm', 'fixture')
        evidence = root / 'msbuild.json'
        evidence.write_text(json.dumps({
            'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
            'Items': {'Compile': [{'Identity': 'Case.cs'}]}
        }), encoding='utf-8')
        metadata = case.with_name(case.name.removesuffix('.cs.fixture') + '.json')
        if metadata.exists():
            external = json.loads(metadata.read_text(encoding='utf-8'))
            external = {name: (kind, tuple(bases), frozenset(members), indexer, *getters)
                        for name, (kind, bases, members, indexer, *getters) in external.items()}
            with patch('csharp_syntax_index.reference_types', return_value=(external, {})):
                index = Index(build_index(project, evidence))
        else:
            index = Index(build_index(project, evidence))
        actual = {}
        for owner, path, _, _, _, digest, *_ in index.data['Types']:
            shard = index.verified_shard((index.path.parent / path).resolve(), digest)
            by_target = {}
            for target, file_id, line, column, _, kind in shard['References']:
                if target is not None and target >= 0:
                    by_target.setdefault(target, []).append((shard['Files'][file_id], line, column, index.data['Kinds'][kind]))
            for target, positions in by_target.items():
                result = index.findusage(owner + '#' + str(target), limit=0)
                found = [(item['file'], item['line'], item['column'], item['kind']) for item in result['items']]
                if result['status'] != 'found' or found != positions:
                    raise ValueError('FindUsage disagrees with target positions: ' + owner + '#' + str(target))
            for target, file_id, line, _, _, kind in shard['References']:
                kind = index.data['Kinds'][kind]
                if target < 0 or kind not in KINDS.values() or shard['Files'][file_id] != 'Case.cs':
                    continue
                declarations = tuple(d[1] for d in shard['Members'][target][2]
                                     if shard['Files'][d[0]] == 'Case.cs')
                actual.setdefault(line, set()).add((kind, declarations))
        failures = []
        for line, (kind, names) in expected.items():
            found = actual.get(line, set())
            if kind == 'call':
                found = {row for row in found if row[0] == KINDS['call']}
            wanted = set() if kind == 'skip' else {(KINDS[kind], (targets[name],)) for name in names.split(',')}
            if found != wanted:
                failures.append(f'line {line}: expected {wanted}, got {found}')
        if failures:
            raise ValueError('; '.join(failures))
        if roslyn_dll:
            shutil.rmtree(root / 'analysis-out')
            evidence.unlink()
            subprocess.run(['dotnet', 'build', str(project), '--nologo'], check=True, capture_output=True)
            comparison = subprocess.run([sys.executable, str(ROOT / 'tools' / 'verify-csharp-project.py'),
                                         '--dll', str(roslyn_dll), '--project', str(project), '--require-complete'],
                                        capture_output=True, text=True, encoding='utf-8')
            if comparison.returncode:
                report = root / 'analysis-out' / 'csharp-verification-summary.json'
                detail = report.read_text(encoding='utf-8') if report.exists() else comparison.stdout
                # The final summary contains reference parity but not the
                # initial catalog diagnostics. Keep both so a catalog-only
                # failure is actionable instead of looking like a false PASS.
                raise ValueError(comparison.stderr[-1500:] + '\n' + comparison.stdout[:3500] + '\n' + detail[-6000:])
    return len(expected)


def main():
    cases = {path.name.removesuffix('.cs.fixture'): path for path in sorted(CASES.glob('*.cs.fixture'))}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', nargs='?', choices=cases)
    parser.add_argument('--all', action='store_true', help='Run each fixture in its own temporary project')
    parser.add_argument('--roslyn-dll', type=Path, help='Also compare this fixture with a built Xanylizer DLL')
    args = parser.parse_args()
    if bool(args.case) == args.all:
        parser.error('Choose one case or --all.')
    if args.roslyn_dll and not args.roslyn_dll.is_file():
        parser.error('Xanylizer DLL not found.')
    failed = False
    for name in cases if args.all else [args.case]:
        try:
            count = run_case(cases[name], args.roslyn_dll.resolve() if args.roslyn_dll else None)
            print(f'PASS {name} ({count})')
        except (ValueError, OSError, subprocess.CalledProcessError) as error:
            failed = True
            detail = ((error.stderr or error.stdout or str(error))
                      if isinstance(error, subprocess.CalledProcessError) else str(error))
            print(f'FAIL {name}: {detail}', file=sys.stderr)
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
