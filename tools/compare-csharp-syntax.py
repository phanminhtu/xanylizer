"""Compare C# declaration positions with a published V2 type shard."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from csharp_syntax import analyze


def compare(index, target, source_root=None):
    index = Path(index).resolve()
    manifest = json.loads(index.read_text(encoding='utf-8-sig'))
    if manifest.get('Format') != 2:
        raise ValueError('A V2 index is required.')
    entry = next((row for row in manifest['Types'] if row[0] == target), None)
    if entry is None:
        raise ValueError('Use an exact indexed type name: ' + target)
    shard_path = (index.parent / entry[1]).resolve()
    if not shard_path.is_relative_to(index.parent):
        raise ValueError('Shard is outside the index directory.')
    raw_shard = shard_path.read_bytes()
    if hashlib.sha256(raw_shard).hexdigest() != entry[5]:
        raise ValueError('Shard hash mismatch.')
    shard = json.loads(raw_shard)
    if shard['Type'] != target:
        raise ValueError('Shard type mismatch.')
    root = Path(source_root).resolve() if source_root else (index.parent / manifest.get('SourceRoot', '..')).resolve()
    positions, accessors, errors = {}, {}, []
    for fid in sorted({d[0] for row in shard['Members'] for d in row[2]}):
        file = shard['Files'][fid]
        path = (root / file).resolve()
        if not path.is_relative_to(root):
            errors.append({'file': file, 'reason': 'outside_source_root'})
            continue
        try:
            raw = path.read_bytes()
            result = analyze(raw)
        except (OSError, ValueError) as error:
            errors.append({'file': file, 'reason': str(error)})
            continue
        if not result['parse_ok']:
            errors.append({'file': file, 'reason': 'parser_errors'})
        if result['opaque_regions']:
            errors.append({'file': file, 'reason': 'opaque_preprocessor_branch'})
        points, accessor_points = set(), {}
        for declaration in result['declarations']:
            span = declaration['name_span']
            if span:
                start = span['start_byte']
                prefix = raw[start - span['start_byte_column']:start].decode(result['encoding'])
                if span['start_line'] == 1:
                    prefix = prefix.removeprefix('\ufeff')
                column = len(prefix.encode('utf-16-le')) // 2 + 1
                point = span['start_line'], column
                points.add(point)
                if declaration['kind'] == 'accessor':
                    accessor_points[point] = declaration['name']
                elif declaration['kind'] == 'expression_accessor':
                    accessor_points[point] = 'expression_getter'
        positions[fid] = points
        accessors[fid] = accessor_points
    total, matched, unmatched, generated = 0, 0, [], Counter()
    for name, kind, declarations, *_ in shard['Members']:
        for fid, line, column in declarations:
            total += 1
            accessor = accessors.get(fid, {}).get((line, column))
            if kind == 'Parameter' and name.endswith(' value') and accessor in ('set', 'init', 'add', 'remove'):
                generated['implicit_accessor_value'] += 1
            elif kind == 'Method' and name == 'lambda expression':
                generated['lambda_method'] += 1
            elif kind == 'Method' and name.endswith('.get') and accessor == 'expression_getter':
                generated['expression_bodied_getter'] += 1
            elif (line, column) in positions.get(fid, ()):
                matched += 1
            else:
                unmatched.append({'symbol': name, 'kind': kind, 'file': shard['Files'][fid],
                                  'line': line, 'column': column})
    return {'type': target, 'indexed_positions': total, 'matched_positions': matched,
            'compiler_generated': dict(generated), 'unmatched': unmatched, 'errors': errors,
            'note': 'Position agreement only. Source freshness and semantic binding are unverified.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index', type=Path)
    parser.add_argument('type')
    parser.add_argument('--source-root', type=Path)
    args = parser.parse_args()
    try:
        result = compare(args.index, args.type, args.source_root)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, 'Comparison failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    sys.exit(int(bool(result['unmatched'] or result['errors'])))
