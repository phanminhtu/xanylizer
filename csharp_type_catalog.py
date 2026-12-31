"""Catalog C# type declarations from a supplied MSBuild Compile list."""
import argparse
import hashlib
import json
from pathlib import Path

from csharp_index_evidence import compiler_evidence, verify_compiler_source
from csharp_preprocessor import preprocess, symbol_names
from csharp_syntax import TYPE_KINDS, analyze, parse_source
from project_evidence import local_path, msbuild_evidence


def identifier(name):
    return '.'.join(part.removeprefix('@') for part in name.split('.'))


def type_catalog(project, evaluated, root=None, configured=False, index=None, projections=None, models=None, persistent=None):
    project = Path(project).resolve()
    root = Path(root).resolve() if root else project.parent
    if not project.is_relative_to(root) or not project.is_file():
        raise ValueError('Project must be a file inside the evidence root.')
    evidence = msbuild_evidence(evaluated, project)
    if 'Compile' not in evidence['items']:
        raise ValueError('MSBuild evidence must include Compile items.')
    configured = configured or index is not None
    symbols, sources, compiler = None, None, None
    if configured:
        if index is not None:
            options, sources, fingerprint = compiler_evidence(index, project)
            symbols = symbol_names(';'.join(options['PreprocessorSymbols']))
            compiler = {'index': str(Path(index).resolve()), 'compilation_fingerprint': fingerprint,
                        'language_version': options.get('LanguageVersion'), 'unmapped_trees': options.get('UnmappedTrees')}
        else:
            if 'DefineConstants' not in evidence['properties']:
                raise ValueError('Configured projection requires evaluated DefineConstants.')
            symbols = symbol_names(evidence['properties']['DefineConstants'])
    types, files, issues, seen = {}, [], [], set()
    verified_sources = 0
    for item in evidence['items']['Compile']:
        value = item.get('FullPath') or item['Identity']
        path = local_path(value, project.parent)
        if not path or not path.is_relative_to(root):
            issues.append({'file': value, 'reason': 'outside_root_or_unevaluated'})
            continue
        if path in seen:
            issues.append({'file': str(path.relative_to(root)), 'reason': 'duplicate_compile_item'})
            continue
        seen.add(path)
        file = path.relative_to(root).as_posix()
        try:
            raw = path.read_bytes()
            if sources is not None:
                verify_compiler_source(path, raw, sources)
                verified_sources += 1
            projected, projection = preprocess(raw, symbols) if configured else (raw, None)
            digest = hashlib.sha256(raw).hexdigest()
            syntax = persistent.get(file, digest, projected) if persistent is not None else None
            parsed = None
            if syntax is None:
                if models is not None:
                    parsed = parse_source(projected)
                    syntax = analyze(projected, parsed)
                else:
                    syntax = analyze(projected)
                if persistent is not None:
                    persistent.put(file, digest, projected, syntax)
            if models is not None:
                models.remember(file, projected, parsed, syntax)
            if projections is not None:
                projections[file] = projected
        except (OSError, ValueError) as error:
            issues.append({'file': file, 'reason': str(error)})
            continue
        if not syntax['parse_ok']:
            issues.append({'file': file, 'reason': 'parser_errors'})
            continue
        conditional = (any(d['name'] == 'if' for d in projection['directives']) if projection else
                       any(d['kind'] == 'preprocessor' for d in syntax['declarations']))
        if syntax['opaque_regions']:
            issues.append({'file': file, 'reason': 'opaque_preprocessor_branch',
                           'regions': syntax['opaque_regions']})
        files.append({'file': file, 'sha256': digest,
                      'preprocessor_present': conditional})
        parents = []
        for declaration in syntax['declarations']:
            if declaration['kind'] not in TYPE_KINDS:
                continue
            span = declaration['span']
            while parents and not (parents[-1][0] <= span['start_byte'] and
                                   span['end_byte'] <= parents[-1][1]):
                parents.pop()
            name, owner = declaration['name'], declaration['owner'] or ''
            if not name or '\\' in name or '\\' in owner:
                issues.append({'file': file, 'reason': 'unsupported_identifier'})
                continue
            name = identifier(name)
            arity = declaration['arity']
            part = name + ('`' + str(arity) if arity else '')
            key = parents[-1][2] + '+' + part if parents else (identifier(owner) + '.' if owner else '') + part
            if not parents and 'file' in declaration['modifiers']:
                key = 'file:' + file + '::' + key
            parents.append((span['start_byte'], span['end_byte'], key))
            location = declaration['name_span']
            types.setdefault(key, []).append({
                'kind': declaration['kind'], 'file': file, 'line': location['start_line'],
                'byte_column': location['start_byte_column'], 'start_byte': location['start_byte'],
                'partial': 'partial' in declaration['modifiers'], 'preprocessor_present': conditional})
    rows = []
    for key, declarations in sorted(types.items()):
        kinds = {d['kind'] for d in declarations}
        conflict = len(kinds) > 1 or len(declarations) > 1 and not all(d['partial'] for d in declarations)
        rows.append({'key': key, 'conflict': conflict, 'declarations': declarations})
    result = {'project': str(project), 'msbuild_sha256': evidence['sha256'], 'semantic': False,
              'freshness_verified': False, 'files': files, 'issues': issues, 'types': rows}
    if configured:
        result['configuration'] = {'define_constants': sorted(symbols),
                                   'source': 'roslyn_index' if compiler else 'msbuild_evidence',
                                   'compiler_options_verified': compiler is not None,
                                   'compile_list_verified': False}
        if compiler:
            compiler['verified_source_files'] = verified_sources
            result['configuration']['compiler'] = compiler
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--configured', action='store_true', help='Project active branches using evaluated DefineConstants')
    parser.add_argument('--index', type=Path, help='Use compiler symbols and verify source hashes from a fresh Roslyn index')
    parser.add_argument('--type', dest='type_key')
    parser.add_argument('--files', action='store_true', help='Include source file hashes')
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('--offset', type=int, default=0)
    args = parser.parse_args()
    if min(args.limit, args.offset) < 0:
        parser.error('Limit and offset must be non-negative.')
    try:
        result = type_catalog(args.project, args.evaluated, args.root, args.configured, args.index)
    except (ImportError, OSError, ValueError) as error:
        parser.exit(1, 'Type catalog failed: ' + str(error) + '\n')
    rows = [row for row in result['types'] if not args.type_key or row['key'] == args.type_key]
    result['conflicts_total'] = sum(row['conflict'] for row in result['types'])
    result['files_total'] = len(result['files'])
    result['issues_total'] = len(result['issues'])
    if not args.files:
        del result['files']
    result['issues'] = result['issues'][:100]
    result['total_types'] = len(rows)
    result['offset'] = args.offset
    result['types'] = rows[args.offset:args.offset + args.limit] if args.limit else rows[args.offset:]
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    raise SystemExit(int(bool(result['issues_total'] or any(row['conflict'] for row in rows))))
