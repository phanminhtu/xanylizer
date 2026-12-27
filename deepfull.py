"""Rebuild StarAnalyzer data from source and collect a single project report."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from context_index import capabilities, context, git
from markdown_index import load_markdown
from query_index import build_lookup, query_index, query_strings


def project_path(value):
    if value and not str(value).lower().endswith('.xcodeproj') and Path(value).is_dir():
        root = Path(value).resolve()
    elif value:
        project = Path(value).resolve()
        if (project.is_dir() and project.suffix.lower() == '.xcodeproj') or (
                project.is_file() and (project.suffix.lower() == '.csproj' or
                                       project.name in ('platformio.ini', 'compile_commands.json'))):
            return project
        raise ValueError('Invalid project: ' + str(project))
    else:
        root = Path.cwd()
    choices = [*root.glob('*.csproj'), *root.glob('*.xcodeproj')]
    for name in ('platformio.ini', 'compile_commands.json'):
        if (root/name).is_file():
            choices.append(root/name)
            break
    if not choices:
        nested = root/root.name/(root.name+'.csproj')
        if nested.is_file():
            return nested.resolve()
    if len(choices) != 1:
        raise ValueError('Specify a project, for example: staranalyzer deepfull BMS.csproj')
    return project_path(str(choices[0]))


def safe(path):
    if path.is_symlink() or path.resolve() != path:
        raise ValueError('Refusing linked analyzer path: ' + str(path))
    return path


def outputs(root, repo):
    folder = safe(root/'analysis-out')
    for name in ('index.json', 'designer/index.json', 'deepfull.json'):
        yield safe(folder/name)
    yield safe(repo/'analysis-out/markdown.json')
    for sub, pattern in [('types', r'.+_[0-9a-f]{24}\.json'), ('lookup', r'[0-3][0-9a-f]\.json')]:
        for file in safe(folder/sub).glob('*.json'):
            if re.fullmatch(pattern, file.name, re.I):
                yield safe(file)
            elif sub == 'types':
                # The native exporter removes stale JSON shards. Protect unrelated files.
                raise ValueError('Unrecognized file in types: ' + str(file))


def cache_files(root, project):
    if project.suffix.lower() == '.csproj':
        path = git(root, 'rev-parse', '--path-format=absolute', '--git-path',
                   'staranalyzer-cache/csharp/manifest.json').strip()
        yield safe(Path(path))
    elif project.name in ('compile_commands.json', 'platformio.ini'):
        folder = Path(git(root, 'rev-parse', '--path-format=absolute', '--git-path',
                          'staranalyzer-cache/cpp').strip())
        custom = os.environ.get('STARANALYZER_CPP_CACHE_DIR')
        if custom:
            folder = Path(custom).expanduser().resolve()/hashlib.sha256(str(root).encode()).hexdigest()[:24]
        for path in safe(folder).glob('*.json.gz'):
            if re.fullmatch(r'[0-9a-f]{64}\.json\.gz', path.name):
                yield safe(path)


@contextmanager
def rebuild(root, repo):
    folder = safe(root/'analysis-out')
    folder.mkdir(exist_ok=True)
    lock = safe(repo/'analysis-out')
    lock.mkdir(exist_ok=True)
    lock = lock/'.deepfull.lock'
    with lock.open('x') as handle:
        handle.write(str(os.getpid()))
    try:
        previous = list(outputs(root, repo))
        # Back up only generated files, on the same volume. Never delete analysis-out.
        backup = Path(tempfile.mkdtemp(prefix='.deepfull-', dir=folder))
        moved = {}
        started = False
        try:
            for file in previous:
                if file.is_file():
                    saved = backup/str(len(moved))
                    file.replace(saved)
                    moved[file] = saved
            started = True
            yield
        except BaseException:
            if started:
                for file in outputs(root, repo):
                    if file.is_file() and file not in moved:
                        file.unlink()
            for file, saved in moved.items():
                saved.replace(file)
            raise
        else:
            for saved in moved.values():
                saved.unlink()
        finally:
            if not any(backup.iterdir()):
                backup.rmdir()
    finally:
        lock.unlink()


def native_index(project):
    dll = os.environ.get('STARANALYZER_DLL') or str(Path(__file__).with_name('StarAnalyzer.dll'))
    if not Path(dll).is_file():
        raise ValueError('Run the installed .NET command: staranalyzer deepfull')
    env = dict(os.environ, STARANALYZER_DEEPFULL='1', STARANALYZER_CSHARP_CACHE='0',
               STARANALYZER_CPP_CACHE='0', STARANALYZER_CPP_CACHE_WHOLE='0',
               STARANALYZER_CPP_CACHE_TU='0')
    subprocess.run([os.environ.get('DOTNET_HOST_PATH') or 'dotnet', dll, 'index', str(project)],
                   cwd=project.parent, env=env, check=True)


def collect(project, target=None):
    root = project.parent
    repo = Path(git(root, 'rev-parse', '--show-toplevel').strip()).resolve()
    folder = root/'analysis-out'
    index = folder/'index.json'
    report = folder/'deepfull.json'
    with rebuild(root, repo):
        caches = list(cache_files(root, project))
        native_index(project)
        if project.suffix.lower() == '.csproj' and not (folder/'designer/index.json').is_file():
            raise ValueError('Missing designer index. Update StarAnalyzer.Tool.')
        lookup = build_lookup(index)
        manifest = json.loads(index.read_bytes())
        inventory = []
        for owner, file, base, interfaces, parent, _, members, refs in manifest['Types']:
            names = manifest.get('TypeNames')
            def resolve(value):
                return names[value] if names and isinstance(value, int) else value
            inventory.append(dict(type=owner, shard=file, base=resolve(base),
                                  interfaces=[resolve(x) for x in interfaces],
                                  owner=resolve(parent), members=members, references=refs))
        paths = git(repo, 'ls-files', '-z', '--cached', '--others', '--exclude-standard').split('\0')
        sections, warnings = load_markdown(repo, sorted({p for p in paths if p and 'analysis-out' not in Path(p).parts}))
        result = dict(project=project.name, index='index.json', lookup=lookup, types=inventory,
                      markdown_sections=len(sections), warnings=warnings, capabilities=capabilities(),
                      stats=query_index(index, 'stats'), diagnostics=query_index(index, 'diagnostics', limit=0),
                      encoding=query_strings(root, limit=0))
        if project.suffix.lower() == '.csproj':
            result['designer'] = 'designer/index.json'
            with (folder/result['designer']).open(encoding='utf-8-sig') as stream:
                designer = json.load(stream)
            if designer['SourceFingerprint'] != manifest['SourceFingerprint'] or designer['IsDirty'] != manifest['IsDirty']:
                raise ValueError('Designer snapshot differs from the semantic index')
            result['designer_count'] = designer['DesignerCount']
            del designer
        if target:
            plan = dict(status='ready', intent='analyze', normalized_request='Analyze '+target,
                        queries=[dict(operation=op, target=target, include_source=op=='symbol')
                                 for op in ('search','symbol','members','inheritance','refs','calls')],
                        rule_terms=[target])
            result['context'] = context(plan, directory=root, index=index)
            if not any(row.get('data') for row in result['context']['results']
                       if row['query']['operation']=='symbol'):
                result['context']['warnings'].append('No indexed symbol: '+target)
                result['context']['complete'] = False
        status = result['status'] = query_index(index, 'status')
        if set(status['reasons']) - {'dirty_source'}:
            raise ValueError('Index verification failed: ' + ', '.join(status['reasons']))
        report.write_text(json.dumps(result, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        for cache in caches:
            cache.unlink(missing_ok=True)
    return result, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', nargs='?', help='Project path (auto-detect a single project)')
    parser.add_argument('--target', help='Also collect context for a type or symbol')
    args = parser.parse_args()
    try:
        result, report = collect(project_path(args.project), args.target)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f'Deepfull failed: {error}')
    stats = result['stats']
    status = result['status']
    designer_status = f"Designers: {result['designer_count']} | " if 'designer_count' in result else ''
    reasons = ', '.join(status['reasons'])
    freshness = f"False ({reasons})" if reasons else str(status['fresh'])
    target_status = f"Context: {result['context']['complete']} | " if args.target else ''
    print(f"Files: {stats['files']} | Symbols: {stats['symbols']} | References: {stats['references']} | "
          f"{designer_status}Fresh: {freshness} | Index complete: {status['complete']} | {target_status}Report: {report}")


if __name__ == '__main__':
    main()
