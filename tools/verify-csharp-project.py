"""Compare Python and Roslyn C# indexes in a clean project checkout."""
import argparse
from collections import Counter
import hashlib
import re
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


def verify_external_member_oracle(output):
    """Check the opt-in Roslyn sidecar belongs to this exact published index."""
    output = Path(output)
    manifest_raw = (output / 'index.json').read_bytes()
    manifest = json.loads(manifest_raw)
    path = output / 'external-member-oracle.json'
    raw = path.read_bytes()
    data = json.loads(raw)
    manifest_digest = hashlib.sha256(manifest_raw).hexdigest()
    if (data.get('Schema') != 1 or data.get('RoslynManifestSha256') != manifest_digest or
            manifest.get('Engine') != 'Roslyn' or manifest.get('AnalysisLevel') != 'Semantic' or
            manifest.get('IsDirty') or manifest.get('CompilerErrors') or manifest.get('WorkspaceDiagnostics') or
            any(not manifest.get(key) or data.get(key) != manifest[key]
                for key in ('Project', 'SourceCommit', 'SourceFingerprint', 'CompilationFingerprint')) or
            not isinstance(data.get('CompilerInputKey'), str) or
            not re.fullmatch(r'[0-9a-fA-F]{64}', data['CompilerInputKey'])):
        raise ValueError('External member oracle does not match the clean Roslyn index.')
    targets, positions, references = (data.get(key) for key in ('Targets', 'Positions', 'ReferenceInputs'))
    if not all(isinstance(value, list) for value in (targets, positions, references)):
        raise ValueError('Malformed external member oracle.')
    exact_status = {'exact_definition_reference', 'exact_definition_reference_with_forwarders'}
    unknown_status = {'unknown_metadata_token_or_module', 'forwarded_definition_reference_missing',
                      'definition_reference_missing', 'ambiguous_reference_attribution',
                      'unknown_or_mismatched_reference_module'}
    if any(not isinstance(r, dict) or r.get('Status') not in
           ('unknown_assembly_symbol', 'unattributed_reference_file', 'observed_reference_file') or
           r.get('File') is not None and not isinstance(r['File'], dict) for r in references):
        raise ValueError('Malformed external reference input inventory.')
    inventory = {(r.get('AssemblyIdentity'), json.dumps(r.get('File'), sort_keys=True))
                 for r in references if r.get('File') is not None}
    identities, attribution = set(), Counter()
    for target in targets:
        if not isinstance(target, dict):
            raise ValueError('Malformed external member target.')
        status = target.get('Attribution')
        kind = target.get('Kind')
        if (status not in exact_status | unknown_status or kind not in ('Method', 'Property') or
                any(not isinstance(target.get(key), str) or not target[key]
                    for key in ('AssemblyIdentity', 'MetadataOwner', 'MetadataName'))):
            raise ValueError('Malformed external member target.')
        attribution[status] += 1
        if status in exact_status:
            reference = target.get('DefiningReference')
            token, mvid = target.get('MetadataToken'), target.get('ModuleMvid')
            digest = reference.get('Sha256') if isinstance(reference, dict) else None
            if (not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest) or
                    type(token) is not int or token >> 24 != (6 if kind == 'Method' else 23) or not token & 0xffffff or
                    not isinstance(mvid, str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', mvid) or
                    reference.get('ModuleMvid') != mvid or
                    (target['AssemblyIdentity'], json.dumps(reference, sort_keys=True)) not in inventory):
                raise ValueError('External member exact identity has no verified reference evidence.')
            identity = (digest, mvid, token, kind, target['MetadataOwner'])
            if identity in identities:
                raise ValueError('Duplicate exact external member identity.')
            identities.add(identity)
        elif target.get('DefiningReference') is not None:
            raise ValueError('Unattributed external member has a defining reference.')
    options = manifest.get('CSharpOptions') or {}
    source_paths = {row['Path'].replace('\\', '/') for row in options.get('Sources', ())}
    seen, coordinates = set(), set()
    for position in positions:
        if not isinstance(position, dict):
            raise ValueError('Malformed external member position.')
        file, line, column, operation, target = (position.get(key) for key in
                                                ('File', 'Line', 'Column', 'Operation', 'TargetId'))
        if (not isinstance(file, str) or file not in source_paths or type(line) is not int or line <= 0 or
                type(column) is not int or column <= 0 or operation not in manifest.get('Kinds', ()) or
                type(target) is not int or not 0 <= target < len(targets)):
            raise ValueError('External member position is outside the compiler/index snapshot.')
        coordinate = file, line, column, operation
        key = (*coordinate, target)
        if key in seen:
            raise ValueError('Duplicate external member position-target.')
        seen.add(key)
        coordinates.add(coordinate)
    return {'verified_snapshot': True, 'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(),
            'roslyn_manifest_sha256': manifest_digest, 'targets': len(targets), 'exact_identity_targets': len(identities),
            'position_targets': len(seen), 'distinct_positions': len(coordinates),
            'positions_by_operation': dict(Counter(key[3] for key in coordinates)),
            'reference_inputs': len(references), 'attributions': dict(attribution),
            'scope': 'Roslyn external identity evidence only; not Python external reference recall.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dll', type=Path, required=True)
    parser.add_argument('--project', type=Path, required=True)
    oracle_options = parser.add_mutually_exclusive_group()
    oracle_options.add_argument('--oracle-cache', type=Path, help='Opt-in trusted local immutable Roslyn oracle cache; same exact compiler inputs only')
    oracle_options.add_argument('--external-oracle', action='store_true',
                                help='Export and validate external Roslyn member identity evidence in the same compilation; no normal index cache reuse')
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
        roslyn_command = ['dotnet', str(dll), 'index', str(project)]
        if args.external_oracle:
            roslyn_command.append('--external-oracle')
        roslyn = run(roslyn_command, return_process=True)
        roslyn_seconds = time.perf_counter() - started
        external_oracle = verify_external_member_oracle(output) if args.external_oracle else None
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
        if external_oracle is not None:
            # This is oracle evidence only: leave source parity denominators,
            # status, and default summaries unchanged.
            summary['external_member_oracle'] = external_oracle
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
