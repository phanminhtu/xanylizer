"""Compare a partial Python index against one published Roslyn type shard."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from csharp_syntax_index import build_index
from query_index import Index

classify_misses = runpy.run_path(str(Path(__file__).with_name('compare-csharp-syntax-index.py')))['classify_misses']


def collect(shard, kinds, kind, files):
    result = {}
    for target, file_id, line, column, _, relation in shard['References']:
        if target is None or target < 0 or kinds[relation] != kind or shard['Members'][target][1] != 'Method':
            continue
        file = shard['Files'][file_id].replace('\\', '/')
        if file not in files:
            continue
        declarations = frozenset((shard['Files'][fid].replace('\\', '/'), l, c)
                                 for fid, l, c in shard['Members'][target][2])
        result.setdefault((file, line, column), set()).add(declarations)
    return result


def benchmark(index_path, target, source_root, defines='', memory=False):
    published = Index(index_path)
    if (published.data.get('Engine') != 'Roslyn' or published.data.get('AnalysisLevel') != 'Semantic' or
            published.data.get('CompilerErrors') or published.data.get('WorkspaceDiagnostics')):
        raise ValueError('A published semantic Roslyn index is required.')
    entry = next((row for row in published.data['Types'] if row[0] == target), None)
    if not entry:
        raise ValueError('Type not found: ' + target)
    path = (published.path.parent / entry[1]).resolve()
    if not path.is_relative_to(published.path.parent):
        raise ValueError('Shard is outside the index directory.')
    shard = published.verified_shard(path, entry[5])
    source_root = Path(source_root).resolve()
    files = set()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / 'source'
        root.mkdir()
        for spelling in shard['Files']:
            file = spelling.replace('\\', '/')
            if Path(file).is_absolute() or '..' in Path(file).parts:
                raise ValueError('Invalid shard source path: ' + file)
            source = (source_root / file).resolve()
            if not source.is_relative_to(source_root):
                raise ValueError('Source is outside the supplied root: ' + file)
            if not source.is_file() or not file.endswith('.cs'):
                continue
            destination = root / file
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            files.add(file)
        if not files:
            raise ValueError('No shard source files found in the supplied root.')
        project = root / 'Sample.csproj'
        project.write_text('<Project />', encoding='utf-8')

        def git(*args):
            subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)

        git('init', '-q')
        git('add', '.')
        git('-c', 'user.name=Benchmark', '-c', 'user.email=benchmark@example.invalid', 'commit', '-qm', 'sample')
        export = Path(directory) / 'msbuild.json'
        export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': defines},
                                      'Items': {'Compile': [{'Identity': f} for f in sorted(files)]}}), encoding='utf-8')
        if memory:
            tracemalloc.start()
        start = time.perf_counter()
        try:
            index = Index(build_index(project, export))
            elapsed = time.perf_counter() - start
            peak = tracemalloc.get_traced_memory()[1] if memory else None
        finally:
            if memory:
                tracemalloc.stop()
        entry = next((row for row in index.data['Types'] if row[0] == target), None)
        if not entry:
            raise ValueError('Type not found in the partial Python index.')
        syntax = index.verified_shard(index.path.parent / entry[1], entry[5])
        expected = collect(shard, published.data['Kinds'], 'Invocation', files)
        actual = collect(syntax, index.data['Kinds'], 'SyntaxInvocation', files)
        matched = {position for position, targets in actual.items()
                   if any(a & b for a in targets for b in expected.get(position, ()))}
        return {'type': target, 'source_commit': published.data.get('SourceCommit'),
                'source_files': len(files), 'shard_files': len(shard['Files']),
                'define_constants': defines, 'expected_positions': len(expected),
                'emitted_positions': len(actual), 'matched_positions': len(matched),
                'unmatched_emissions': len(set(actual) - matched), 'missed_positions': len(set(expected) - matched),
                'missed_forms': classify_misses(index, set(expected) - matched),
                'python_build_seconds': elapsed, 'peak_python_bytes': peak,
                'scope': 'Partial source compilation with supplied defines. Source freshness and full binding are unverified.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index', type=Path)
    parser.add_argument('type')
    parser.add_argument('source_root', type=Path)
    parser.add_argument('--defines', default='')
    parser.add_argument('--memory', action='store_true')
    args = parser.parse_args()
    try:
        result = benchmark(args.index, args.type, args.source_root, args.defines, args.memory)
    except (OSError, ValueError, KeyError, IndexError, subprocess.CalledProcessError) as error:
        parser.exit(1, 'Benchmark failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    raise SystemExit(int(bool(result['unmatched_emissions'])))
