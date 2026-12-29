"""Compare catalog declaration positions with a fresh Roslyn index."""
import argparse
import codecs
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from csharp_type_catalog import type_catalog
from query_index import Index


def compare_declarations(source, indexed):
    """Compare (file, line, UTF-16 column, name) rows without assuming name formats."""
    def group(rows):
        result = {}
        for file, line, column, name in rows:
            result.setdefault((file, line, column), set()).add(name)
        return result

    source, indexed = group(source), group(indexed)
    shared = source.keys() & indexed.keys()
    names, unverified = [], 0
    for pos in sorted(shared):
        left, right = source[pos], indexed[pos]
        if any('`' in name or 'file:' in name or '<' in name for name in left | right):
            unverified += 1
        elif {name.replace('+', '.') for name in left} != right:
            names.append({'position': pos, 'catalog': sorted(left), 'roslyn': sorted(right)})
    missing = [{'position': pos, 'names': sorted(indexed[pos])} for pos in sorted(indexed.keys() - source.keys())]
    extra = [{'position': pos, 'names': sorted(source[pos])} for pos in sorted(source.keys() - indexed.keys())]
    return {'matched_positions': len(shared), 'name_unverified': unverified, 'name_mismatches': names,
            'roslyn_only': missing, 'catalog_only': extra}


def compare_catalog(project, evaluated, index_path, limit=20):
    if limit < 0:
        raise ValueError('Limit must be non-negative.')
    project = Path(project).resolve()
    catalog = type_catalog(project, evaluated, index=index_path)
    index = Index(index_path)
    source, indexed, files = [], [], set()
    declarations = {}
    for row in catalog['types']:
        for declaration in row['declarations']:
            declarations.setdefault(declaration['file'], []).append((row['key'], declaration))
    for file in catalog['files']:
        path = (project.parent / file['file']).resolve()
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != file['sha256']:
            raise ValueError('Source changed during comparison: ' + file['file'])
        codec = ('utf-16-le' if raw.startswith(codecs.BOM_UTF16_LE) else
                 'utf-16-be' if raw.startswith(codecs.BOM_UTF16_BE) else 'utf-8')
        files.add(file['file'])
        for key, declaration in declarations.get(file['file'], []):
            start = declaration['start_byte']
            prefix = raw[start - declaration['byte_column']:start].decode(codec)
            if declaration['line'] == 1:
                prefix = prefix.removeprefix('\ufeff')
            column = len(prefix.encode('utf-16-le')) // 2 + 1
            source.append((file['file'], declaration['line'], column, key))
    for entry in index.data['Types']:
        if len(entry) < 9 or not files.intersection(entry[8]):
            continue
        path = (index.path.parent / entry[1]).resolve()
        if not path.is_relative_to(index.path.parent):
            raise ValueError('Shard is outside the index directory.')
        shard = index.verified_shard(path, entry[5])
        if shard['Type'] != entry[0]:
            raise ValueError('Shard type mismatch.')
        for member in shard['Members']:
            if member[1] == 'NamedType':
                for file_id, line, column in member[2]:
                    file = shard['Files'][file_id].replace('\\', '/')
                    if file in files:
                        indexed.append((file, line, column, entry[0]))
    result = compare_declarations(source, indexed)
    for key in ('name_mismatches', 'roslyn_only', 'catalog_only'):
        result[key + '_count'] = len(result[key])
        if limit:
            result[key] = result[key][:limit]
    result.update(source_files=len(files), issues=catalog['issues'],
                  compilation_fingerprint=catalog['configuration']['compiler']['compilation_fingerprint'],
                  compile_list_verified=False)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('index', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--strict', action='store_true', help='Fail on differences or catalog issues')
    args = parser.parse_args()
    try:
        result = compare_catalog(args.project, args.evaluated, args.index, args.limit)
    except (ImportError, OSError, ValueError, KeyError) as error:
        parser.exit(1, 'Comparison failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    raise SystemExit(int(not result['matched_positions'] or args.strict and bool(
        result['issues'] or result['name_mismatches_count'] or result['roslyn_only_count'] or result['catalog_only_count'])))
