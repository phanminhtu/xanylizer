"""Index this repository and compare its C# declarations in a clean CI checkout."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dll', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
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
        started = time.perf_counter()
        run(['dotnet', str(dll), 'index', str(root / 'Xanylizer.csproj')])
        roslyn_seconds = time.perf_counter() - started
        export = run(['dotnet', 'msbuild', 'Xanylizer.csproj', '-nologo',
                      '-getProperty:MSBuildProjectFullPath,TargetFramework,DefineConstants', '-getItem:Compile'])
        evaluated = output / 'msbuild-self.json'
        evaluated.write_text(export, encoding='utf-8')
        compare = runpy.run_path(str(root / 'tools/compare-csharp-catalog.py'))['compare_catalog']
        result = compare(root / 'Xanylizer.csproj', evaluated, output / 'index.json')
        (output / 'csharp-catalog-comparison.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps({key: result[key] for key in ('source_files', 'matched_positions', 'name_unverified', 'compiler_generated_count',
                         'name_mismatches_count', 'roslyn_only_count', 'catalog_only_count')}, ensure_ascii=False))
        print('Catalog issues:', len(result['issues']))
        if result['issues'] or any(result[key] for key in ('roslyn_only', 'catalog_only', 'name_mismatches')):
            print(json.dumps({key: result[key][:10] for key in
                              ('issues', 'roslyn_only', 'catalog_only', 'name_mismatches')}, ensure_ascii=False))
        sys.path.insert(0, str(root))
        from csharp_syntax_index import build_index
        from query_index import Index
        started = time.perf_counter()
        syntax = Index(build_index(root / 'Xanylizer.csproj', evaluated))
        syntax_seconds = time.perf_counter() - started
        status = syntax.query('status')
        for entry in syntax.data['Types']:
            syntax.verified_shard((syntax.path.parent / entry[1]).resolve(), entry[5])
        stats = syntax.query('stats')
        named = stats['symbol_kinds'].get('NamedType', 0)
        print(json.dumps({'python_syntax_types': stats['shards'], 'named_declarations': named,
                          'fresh': status['fresh'], 'complete': status['complete']}))
        if not status['fresh'] or status['complete'] or named != result['matched_positions']:
            raise ValueError('Python syntax index failed self-check.')
        compare_edges = runpy.run_path(str(root / 'tools/compare-csharp-syntax-index.py'))['compare_indexes']
        edges = compare_edges(syntax.path, output / 'index.json', classify=True, member_accesses=True)
        (output / 'csharp-invocation-comparison.json').write_text(json.dumps(edges, indent=2), encoding='utf-8')
        print(json.dumps({'invocations': edges['counts'], 'recall': edges['recall'], 'member_accesses': edges['member_accesses'],
                          'examples': edges['examples'][:10],
                          'roslyn_cli_seconds': round(roslyn_seconds, 3),
                          'python_build_index_seconds': round(syntax_seconds, 3)}, ensure_ascii=False))
        if not edges['counts'].get('matched') or any(kind != 'matched' for kind in edges['counts']):
            raise ValueError('Python invocation candidates differ from Roslyn.')
        if any(kind != 'matched' for kind in edges['member_accesses']['counts']):
            raise ValueError('Python member accesses differ from Roslyn.')
        return int(not result['matched_positions'] or bool(result['issues'] or result['name_mismatches_count']
                   or result['roslyn_only_count'] or result['catalog_only_count']))
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print('Self comparison failed:', error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
