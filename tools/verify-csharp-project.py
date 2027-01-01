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


def compare_compiler_inputs(root, python_sources, properties, options, compiler_sources):
    """Compare the actual Roslyn compilation inputs with the Python projection."""
    from csharp_preprocessor import symbol_names

    root = Path(root).resolve()
    python_files = {(root / path).resolve() for path in python_sources}
    roslyn_files = set(compiler_sources)
    python_symbols = symbol_names(properties['DefineConstants'])
    roslyn_symbols = set(options['PreprocessorSymbols'])

    def paths(values):
        return sorted(path.relative_to(root).as_posix() for path in values)

    result = {'python_only_files': paths(python_files - roslyn_files),
              'roslyn_only_files': paths(roslyn_files - python_files),
              'python_only_symbols': sorted(python_symbols - roslyn_symbols),
              'roslyn_only_symbols': sorted(roslyn_symbols - python_symbols),
              'unmapped_roslyn_trees': options.get('UnmappedTrees')}
    result['verified'] = (not any(result[key] for key in ('python_only_files', 'roslyn_only_files',
                         'python_only_symbols', 'roslyn_only_symbols')) and result['unmapped_roslyn_trees'] == 0)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dll', type=Path, required=True)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--oracle-cache', type=Path, help='Opt-in trusted local immutable Roslyn oracle cache; same exact compiler inputs only')
    parser.add_argument('--memory', action='store_true', help='Measure Python index allocations')
    parser.add_argument('--model-cache', type=Path,
                        help='Reuse validated Python syntax declaration and CLR metadata models in an external SQLite file; all semantic bindings are rebuilt.')
    parser.add_argument('--require-complete', action='store_true', help='Fail on any missed invocation or member access')
    args = parser.parse_args()
    tool_root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(tool_root))
    project = args.project.resolve()
    root = project.parent
    if not project.is_file() or project.suffix.lower() != '.csproj':
        parser.error('A C# project file is required.')
    model_cache = args.model_cache.absolute() if args.model_cache else None
    if model_cache is not None and (model_cache.is_symlink() or model_cache.resolve().is_relative_to(root)):
        parser.error('Keep the model cache outside the project checkout, and do not use a symbolic link.')
    output = root / 'analysis-out'
    if output.exists() or output.is_symlink():
        parser.error('analysis-out already exists. Run in a clean checkout to preserve existing indexes.')
    dll = args.dll.resolve()
    if not dll.is_file():
        parser.error('DLL not found: ' + str(dll))
    env = dict(os.environ, XANYLIZER_CSHARP_CACHE='0', XANYLIZER_UPDATE_AGENTS='0')
    env.pop('XANYLIZER_INDEX_PROJECT', None)
    env.pop('XANYLIZER_DEEPFULL', None)

    def run(command, return_process=False):
        result = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, encoding='utf-8')
        if result.returncode:
            raise RuntimeError((result.stdout + '\n' + result.stderr)[-6000:])
        return result if return_process else result.stdout

    try:
        dirty = run(['git', 'status', '--porcelain', '--untracked-files=normal', '--', '.',
                     ':(exclude,glob)**/analysis-out/**', ':(exclude)AGENTS.md'])
        if dirty.strip():
            raise ValueError('A clean project checkout is required.')
        from python_index import evaluate_project
        export = evaluate_project(project, compiler_inputs=True, env=env)
        properties = json.loads(export)['Properties']
        if run(['git', 'status', '--porcelain', '--untracked-files=normal', '--', '.',
                ':(exclude,glob)**/analysis-out/**', ':(exclude)AGENTS.md']).strip():
            raise ValueError('Build changed tracked or unignored project files.')
        oracle = None
        if args.oracle_cache:
            from csharp_oracle_cache import evidence, restore, publish
            cache = args.oracle_cache.resolve()
            if cache.is_relative_to(root) or root.is_relative_to(cache):
                raise ValueError('Specify a dedicated oracle cache outside the project checkout and its parents.')
            try:
                oracle = evidence(project, dll, export)
                key, proof, git_cache = oracle
                if restore(cache, key, proof, project, output, git_cache):
                    print('Verified local oracle restored; C# compiler identity will be checked.')
                env['XANYLIZER_CSHARP_CACHE'] = '1'
            except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.CalledProcessError) as error:
                print('Oracle cache unavailable; full Roslyn:', error)
                oracle = None
        started = time.perf_counter()
        roslyn = run(['dotnet', str(dll), 'index', str(project)], return_process=True)
        roslyn_seconds = time.perf_counter() - started
        oracle_hit = 'C#: whole index cache hit; manifest and all shards verified' in roslyn.stderr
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
        from csharp_syntax_index import build_index
        from csharp_index_evidence import compiler_evidence
        from query_index import Index
        options, compiler_sources, _ = compiler_evidence(output / 'index.json', project)
        if args.memory:
            tracemalloc.start()
        started = time.perf_counter()
        try:
            syntax = Index(build_index(project, evaluated, model_cache=model_cache))
            syntax_seconds = time.perf_counter() - started
            peak_bytes = tracemalloc.get_traced_memory()[1] if args.memory else None
        finally:
            if args.memory:
                tracemalloc.stop()
        status = syntax.query('status')
        inputs = compare_compiler_inputs(root, syntax.data['PythonSyntaxSources'], properties, options, compiler_sources)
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
                   'compiler_inputs': inputs,
                   'roslyn_cli_seconds': round(roslyn_seconds, 3),
                   'python_build_index_seconds': round(syntax_seconds, 3), 'peak_python_bytes': peak_bytes}
        if args.oracle_cache:
            summary['roslyn_oracle_cache'] = 'reused' if oracle_hit else 'full'
            if (oracle and inputs['verified'] and result['matched_positions'] and not result['issues'] and
                    not any(result[name] for name in ('name_mismatches_count', 'roslyn_only_count', 'catalog_only_count'))):
                try:
                    # Recompute input identity after analysis (including refs)
                    # before publishing a persistent immutable oracle.
                    if evidence(project, dll, export)[:2] == oracle[:2]:
                        publish(cache, *oracle[:2], project, output, oracle[2])
                except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.CalledProcessError) as error:
                    print('Oracle cache publication skipped:', error)
        if model_cache is not None:
            summary['python_model_cache'] = syntax.data['PythonFileModelCache']
            if 'PythonAssemblyMetadataCache' in syntax.data:
                summary['python_assembly_metadata_cache'] = syntax.data['PythonAssemblyMetadataCache']
        (output / 'csharp-verification-summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        print(json.dumps(summary, ensure_ascii=False))
        if any(kind != 'matched' for kind in edges['counts']):
            raise ValueError('Python invocation candidates differ from Roslyn.')
        if any(kind != 'matched' for kind in edges['member_accesses']['counts']):
            raise ValueError('Python member accesses differ from Roslyn.')
        if args.require_complete and (edges['recall']['missed_positions'] or edges['member_accesses']['missed_positions']):
            raise ValueError('Python index has unmatched source references.')
        if args.require_complete and not inputs['verified']:
            raise ValueError('Python and Roslyn compilation inputs differ or contain unmapped trees.')
        return int(not result['matched_positions'] or bool(result['issues'] or result['name_mismatches_count']
                   or result['roslyn_only_count'] or result['catalog_only_count']))
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print('Project comparison failed:', error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
