"""Run the C# comparison on several clean project checkouts."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def verify_project(project, dll, memory=False, require_complete=False, external_oracle=False):
    project = Path(project).resolve()
    result = {'project': str(project)}
    output = project.parent / 'analysis-out'
    if not project.is_file() or project.suffix.lower() != '.csproj':
        return dict(result, status='failed', error='C# project not found.')
    if output.exists() or output.is_symlink():
        return dict(result, status='failed', error='analysis-out already exists; use a clean checkout.')

    command = [sys.executable, str(Path(__file__).with_name('verify-csharp-project.py')),
               '--dll', str(Path(dll).resolve()), '--project', str(project)]
    if memory:
        command.append('--memory')
    if require_complete:
        command.append('--require-complete')
    if external_oracle:
        command.append('--external-oracle')
    try:
        process = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace')
        summary_path = output / 'csharp-verification-summary.json'
        if not summary_path.is_file():
            return dict(result, status='failed', exit_code=process.returncode,
                        error=(process.stderr or process.stdout or 'No comparison summary produced.')[-4000:])
        summary = json.loads(summary_path.read_text(encoding='utf-8'))
        result.update(status='compared' if process.returncode == 0 else 'failed',
                      exit_code=process.returncode, summary_file=str(summary_path),
                      compiler_inputs_verified=summary['compiler_inputs']['verified'],
                      invocations=summary['recall'], member_accesses=summary['member_accesses'],
                      roslyn_cli_seconds=summary['roslyn_cli_seconds'],
                      python_build_index_seconds=summary['python_build_index_seconds'],
                      peak_python_bytes=summary['peak_python_bytes'])
        if external_oracle:
            result['external_member_oracle'] = summary['external_member_oracle']
        if process.returncode:
            result['error'] = (process.stderr or process.stdout)[-4000:]
        return result
    except (OSError, ValueError, KeyError) as error:
        return dict(result, status='failed', error=str(error))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dll', type=Path, required=True, help='Built Xanylizer DLL')
    parser.add_argument('--project', type=Path, action='append', required=True, help='Repeat for each project')
    parser.add_argument('--memory', action='store_true', help='Measure Python allocations')
    parser.add_argument('--require-complete', action='store_true', help='Fail on missing references or input differences')
    parser.add_argument('--external-oracle', action='store_true', help='Export exact external Roslyn member identity evidence per project')
    args = parser.parse_args()
    if not args.dll.is_file():
        parser.error('DLL not found: ' + str(args.dll))
    projects = [path.resolve() for path in args.project]
    if len({path.parent for path in projects}) != len(projects):
        parser.error('Each project must have a separate checkout directory.')
    results = [verify_project(project, args.dll, args.memory, args.require_complete, args.external_oracle) for project in projects]
    print(json.dumps({'projects': results}, indent=2, ensure_ascii=False))
    return int(any(result['status'] != 'compared' for result in results))


if __name__ == '__main__':
    raise SystemExit(main())
