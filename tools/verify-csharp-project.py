"""Compare Python and Roslyn C# indexes in a clean project checkout."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
import tracemalloc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dll', type=Path, required=True)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--memory', action='store_true', help='Measure Python index allocations')
    parser.add_argument('--require-complete', action='store_true', help='Fail on any missed invocation or member access')
    args = parser.parse_args()
    tool_root = Path(__file__).resolve().parent.parent
    project = args.project.resolve()
    root = project.parent
    if not project.is_file() or project.suffix.lower() != '.csproj':
        parser.error('A C# project file is required.')
    output = root / 'analysis-out'
    if output.exists():
        parser.error('analysis-out already exists. Run in a clean checkout to preserve existing indexes.')
    dll = args.dll.resolve()
    if not dll.is_file():
        parser.error('DLL not found: ' + str(dll))
    env = dict(os.environ, XANYLIZER_CSHARP_CACHE='0', XANYLIZER_UPDATE_AGENTS='0')
    env.pop('XANYLIZER_INDEX_PROJECT', None)
    env.pop('XANYLIZER_DEEPFULL', None)

    def run(command):
        result = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, encoding='utf-8')
        if result.returncode:
            raise RuntimeError((result.stdout + '\n' + result.stderr)[-6000:])
        return result.stdout

    try:
        dirty = run(['git', 'status', '--porcelain', '--untracked-files=normal', '--', '.',
                     ':(exclude,glob)**/analysis-out/**', ':(exclude)AGENTS.md'])
        if dirty.strip():
            raise ValueError('A clean project checkout is required.')
        msbuild = ['dotnet', 'msbuild', str(project), '-nologo',
                   '-getProperty:MSBuildProjectFullPath,TargetFramework,TargetFrameworks,DefineConstants,ImplicitUsings,UsingMicrosoftNETSdk', '-getItem:Compile']
        export = run(msbuild)
        properties = json.loads(export)['Properties']
        if properties.get('TargetFrameworks'):
            raise ValueError('Multi-target projects require matching Roslyn framework selection, which this runner cannot verify.')
        started = time.perf_counter()
        run(['dotnet', str(dll), 'index', str(project)])
        roslyn_seconds = time.perf_counter() - started
        evaluated = output / 'msbuild-python.json'
        evaluated.write_text(export, encoding='utf-8')
        compare = runpy.run_path(str(tool_root / 'tools/compare-csharp-catalog.py'))['compare_catalog']
        result = compare(project, evaluated, output / 'index.json')
        (output / 'csharp-catalog-comparison.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps({key: result[key] for key in ('source_files', 'matched_positions', 'name_unverified', 'compiler_generated_count',
                         'name_mismatches_count', 'roslyn_only_count', 'catalog_only_count')}, ensure_ascii=False))
        print('Catalog issues:', len(result['issues']))
        if result['issues'] or any(result[key] for key in ('roslyn_only', 'catalog_only', 'name_mismatches')):
            print(json.dumps({key: result[key][:10] for key in
                              ('issues', 'roslyn_only', 'catalog_only', 'name_mismatches')}, ensure_ascii=False))
        sys.path.insert(0, str(tool_root))
        from csharp_syntax_index import build_index
        from query_index import Index
        if args.memory:
            tracemalloc.start()
        started = time.perf_counter()
        try:
            syntax = Index(build_index(project, evaluated))
            syntax_seconds = time.perf_counter() - started
            peak_bytes = tracemalloc.get_traced_memory()[1] if args.memory else None
        finally:
            if args.memory:
                tracemalloc.stop()
        status = syntax.query('status')
        for entry in syntax.data['Types']:
            syntax.verified_shard((syntax.path.parent / entry[1]).resolve(), entry[5])
        stats = syntax.query('stats')
        named = stats['symbol_kinds'].get('NamedType', 0)
        print(json.dumps({'python_syntax_types': stats['shards'], 'named_declarations': named,
                          'fresh': status['fresh'], 'complete': status['complete']}))
        if not status['fresh'] or status['complete'] or named != result['matched_positions']:
            raise ValueError('Python syntax index failed self-check.')
        compare_edges = runpy.run_path(str(tool_root / 'tools/compare-csharp-syntax-index.py'))['compare_indexes']
        edges = compare_edges(syntax.path, output / 'index.json', classify=True, member_accesses=True)
        (output / 'csharp-invocation-comparison.json').write_text(json.dumps(edges, indent=2), encoding='utf-8')
        summary = {'project': str(project), 'invocations': edges['counts'], 'recall': edges['recall'],
                   'member_accesses': edges['member_accesses'], 'examples': edges['examples'][:10],
                   'roslyn_cli_seconds': round(roslyn_seconds, 3),
                   'python_build_index_seconds': round(syntax_seconds, 3), 'peak_python_bytes': peak_bytes}
        (output / 'csharp-verification-summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        print(json.dumps(summary, ensure_ascii=False))
        if any(kind != 'matched' for kind in edges['counts']):
            raise ValueError('Python invocation candidates differ from Roslyn.')
        if any(kind != 'matched' for kind in edges['member_accesses']['counts']):
            raise ValueError('Python member accesses differ from Roslyn.')
        if args.require_complete and (edges['recall']['missed_positions'] or edges['member_accesses']['missed_positions']):
            raise ValueError('Python index has unmatched source references.')
        return int(not result['matched_positions'] or bool(result['issues'] or result['name_mismatches_count']
                   or result['roslyn_only_count'] or result['catalog_only_count']))
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print('Project comparison failed:', error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
