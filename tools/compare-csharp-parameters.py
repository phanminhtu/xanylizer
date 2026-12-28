"""Compare lexical parameter candidates with indexed Roslyn declarations."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from csharp_parameter_refs import parameter_refs
from query_index import Index


def compare_parameters(usage, index, owner, limit=20):
    if limit < 0:
        raise ValueError('Limit must be non-negative.')
    counts, examples = Counter(), []
    for use in usage['uses']:
        if use['owner'] != owner:
            continue
        pos = use['position']
        refs = [row for row in index.at(owner, pos['file'], pos['line'], pos['column'], limit=0)['items']
                if row['relation'] == 'reference' and row['symbol'] and row['symbol']['kind'] == 'Parameter']
        ids = {row['symbol']['id'] for row in refs if row['symbol']['id']}
        if not refs:
            status = 'no_indexed_parameter'
        elif len(ids) != 1:
            status = 'external_or_ambiguous'
        else:
            symbols = index.query('symbol', next(iter(ids)), limit=0)
            declarations = {tuple(p) for symbol in symbols for p in symbol['declarations']}
            hint = use['declaration']
            location = (hint['file'], hint['line'], hint['column'])
            status = ('matched' if location in declarations else
                      'mismatched' if declarations else 'missing_declaration')
        counts[status] += 1
        if status != 'matched' and (not limit or len(examples) < limit):
            examples.append({'position': pos, 'name': use['name'], 'status': status})
    return {'type': owner, 'counts': dict(counts), 'examples': examples, 'issues': usage['issues'],
            'freshness_verified': False, 'note': 'Lexical candidates only. Unsupported contexts are omitted.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('index', type=Path)
    parser.add_argument('owner')
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--limit', type=int, default=20)
    args = parser.parse_args()
    try:
        result = compare_parameters(parameter_refs(args.project, args.evaluated, args.root),
                                    Index(args.index), args.owner, args.limit)
    except (ImportError, OSError, ValueError, KeyError, IndexError) as error:
        parser.exit(1, 'Comparison failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    counts = result['counts']
    raise SystemExit(int(bool(result['issues'] or not counts or any(key != 'matched' for key in counts))))
