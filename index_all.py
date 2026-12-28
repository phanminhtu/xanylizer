"""Index projects under a directory without overwriting their regular indexes."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic

from query_index import query_index

EXCLUDED = {'.git', '.vs', '.idea', '.pio', '.gradle', '.venv', 'venv', '__pycache__',
            'node_modules', 'bin', 'obj', 'build', 'dist', 'target', 'deriveddata',
            'pods', 'analysis-out', 'graphify-out'}


def discover_files(root, suffixes=()):
    """List source candidates, honoring Git ignores when a worktree is available."""
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError('Directory not found: ' + str(root))
    suffixes = {suffix.casefold() for suffix in suffixes}
    if any(not suffix.startswith('.') for suffix in suffixes):
        raise ValueError('Suffixes must start with a dot.')
    errors, paths = [], []
    try:
        result = subprocess.run(['git', '-C', str(root), 'ls-files', '-z', '--cached', '--others',
                                 '--exclude-standard', '--', '.'], capture_output=True)
        git_files = result.stdout.split(b'\0') if result.returncode == 0 else None
    except FileNotFoundError:
        git_files = None

    if git_files is not None:
        mode = 'git'
        paths = [Path(os.fsdecode(name)) for name in git_files if name]
    else:
        mode = 'filesystem'

        def on_error(error):
            errors.append(str(error))

        for directory, dirs, files in os.walk(root, onerror=on_error, followlinks=False):
            parent = Path(directory)
            dirs[:] = [name for name in dirs if name.casefold() not in EXCLUDED
                       and not (parent / name).is_symlink()
                       and not getattr(os.path, 'isjunction', lambda _: False)(parent / name)]
            paths.extend((parent / name).relative_to(root) for name in files)

    files = []
    for path in paths:
        try:
            resolved = (root / path).resolve()
        except (OSError, RuntimeError) as error:
            errors.append(str(error))
            continue
        if (any(part.casefold() in EXCLUDED for part in path.parts) or not resolved.is_relative_to(root)
                or not resolved.is_file() or suffixes and path.suffix.casefold() not in suffixes):
            continue
        files.append(path.as_posix())
    return {'root': str(root), 'mode': mode, 'files': sorted(set(files)), 'errors': errors}


def discover(root, excluded=()):
    projects, errors = [], []
    ignored = EXCLUDED | {name.casefold() for name in excluded}

    def on_error(error):
        errors.append(str(error))

    def linked(path):
        return os.path.islink(path) or getattr(os.path, 'isjunction', lambda _: False)(path)

    for directory, dirs, files in os.walk(root, onerror=on_error, followlinks=False):
        parent = Path(directory)
        dirs.sort(key=str.casefold)
        files.sort(key=str.casefold)
        for name in dirs[:]:
            path = parent / name
            if name.casefold() in ignored or linked(path):
                dirs.remove(name)
            elif name.lower().endswith('.xcodeproj'):
                projects.append(path)
                dirs.remove(name)
        names = {name.casefold(): name for name in files}
        for name in files:
            if name.lower().endswith('.csproj') and not linked(parent / name):
                projects.append(parent / name)
        # A PlatformIO project generates compile_commands.json in the same directory.
        name = names.get('platformio.ini') or names.get('compile_commands.json')
        if name and not linked(parent / name):
            projects.append(parent / name)
    return projects, errors


def status(index):
    try:
        return query_index(index, 'status')
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return {'fresh': False, 'reasons': ['unreadable_index']}


def write_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     suffix='.tmp', delete=False) as stream:
        temp = Path(stream.name)
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', nargs='?', help='Root directory, defaults to R:/ on Windows')
    parser.add_argument('--dry-run', action='store_true', help='List projects without indexing or writing')
    parser.add_argument('--skip-fresh', action='store_true', help='Skip verified fresh indexes without diagnostics')
    parser.add_argument('--exclude', action='append', default=[], metavar='NAME', help='Exclude directory name')
    parser.add_argument('--report', type=Path, help='Report path (default: ROOT/analysis-out/index-all.json)')
    args = parser.parse_args()
    if not args.root and os.name != 'nt':
        parser.error('Specify a root directory outside Windows.')
    root = Path(args.root or 'R:/').resolve()
    if not root.is_dir():
        parser.error('Directory not found: ' + str(root))
    projects, errors = discover(root, args.exclude)
    relative = lambda path: path.relative_to(root).as_posix()
    if args.dry_run:
        for project in projects:
            print(relative(project))
        for error in errors:
            print(error, file=sys.stderr)
        print(f'Projects: {len(projects)} | Discovery errors: {len(errors)}')
        return int(bool(errors))

    dll = Path(os.environ.get('XANYLIZER_DLL') or Path(__file__).with_name('Xanylizer.dll')).resolve()
    if not dll.is_file():
        parser.error('Run the installed Xanylizer .NET command or set XANYLIZER_DLL.')
    report = {'root': str(root), 'discovery_errors': errors, 'projects': []}
    interrupted = False
    for number, project in enumerate(projects, 1):
        print(f'[{number}/{len(projects)}] {relative(project)}', flush=True)
        output = project.parent / 'analysis-out' / 'projects' / project.name
        index = output / 'index.json'
        row = {'project': relative(project), 'index': relative(index)}
        started = monotonic()
        try:
            previous = status(index) if args.skip_fresh else {}
            if previous.get('fresh') and not previous.get('compiler_errors') and not previous.get('workspace_diagnostics'):
                row['status'] = 'skipped_fresh'
            else:
                output.mkdir(parents=True, exist_ok=True)
                env = dict(os.environ, XANYLIZER_INDEX_PROJECT=project.name, XANYLIZER_CSHARP_CACHE='0')
                log = output / 'batch.log'
                row['log'] = relative(log)
                with log.open('w', encoding='utf-8') as stream:
                    result = subprocess.run([os.environ.get('DOTNET_HOST_PATH') or 'dotnet', str(dll), 'index', str(project)],
                                            cwd=project.parent, env=env, stdout=stream, stderr=subprocess.STDOUT)
                if result.returncode:
                    row.update(status='failed', exit_code=result.returncode)
                else:
                    current = status(index)
                    row['verification'] = current
                    row['status'] = ('indexed' if current.get('fresh') and not current.get('compiler_errors')
                                     and not current.get('workspace_diagnostics') else 'indexed_with_warnings'
                                     if index.is_file() and 'unreadable_index' not in current.get('reasons', [])
                                     else 'failed')
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            row.update(status='failed', error=str(error))
        except KeyboardInterrupt:
            row['status'] = 'interrupted'
            interrupted = True
        row['seconds'] = round(monotonic() - started, 2)
        report['projects'].append(row)
        print(f"{row['status']}: {row['project']}", flush=True)
        if interrupted:
            break
    report['discovered'] = len(projects)
    report['interrupted'] = interrupted
    report['summary'] = dict(Counter(row['status'] for row in report['projects']))
    destination = args.report or root / 'analysis-out' / 'index-all.json'
    try:
        write_report(destination, report)
    except OSError as error:
        print(f'Cannot write report: {error}', file=sys.stderr)
        return 1
    print('Summary: ' + json.dumps(report['summary'], ensure_ascii=False))
    print('Report: ' + str(destination))
    if interrupted:
        return 130
    return int(bool(errors) or any(row['status'] in ('failed', 'indexed_with_warnings') for row in report['projects']))


if __name__ == '__main__':
    sys.exit(main())
