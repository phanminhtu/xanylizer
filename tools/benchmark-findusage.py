"""Compare cold/warm exact Python FindUsage with refs on a single published V2 index."""
import argparse
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from query_index import Index


def benchmark(path, target, repeats=100, cold_repeats=5):
    index = Index(path)
    result = index.findusage(target, limit=0)
    if result['status'] != 'found':
        raise ValueError('Benchmark target must resolve to one indexed symbol.')
    symbol = result['symbol']['id']
    reference = index.query('refs', symbol, limit=0, detail=True)[0]

    def positions(rows):
        return sorted((r['file'], r['line'], r['column'], r['kind']) for r in rows)

    if positions(result['items']) != positions(reference['items']):
        raise ValueError('FindUsage and refs reference positions differ.')

    def timings(command, cold, count):
        if command == 'findusage':
            query = lambda session: session.findusage(symbol, limit=20)
        else:
            query = lambda session: session.query('refs', symbol, limit=20, detail=True)
        session = Index(path)
        if not cold:
            query(session)
        values = []
        for _ in range(count):
            start = perf_counter()
            query(Index(path) if cold else session)
            values.append((perf_counter() - start) * 1000)
        return round(median(values), 3)

    return {'symbol': symbol, 'references': result['total'], 'positions_equal': True,
            'source_freshness': 'unverified', 'warm_repeats': repeats, 'cold_repeats': cold_repeats,
            'refs_warm_median_ms': timings('refs', False, repeats),
            'findusage_warm_median_ms': timings('findusage', False, repeats),
            'refs_cold_median_ms': timings('refs', True, cold_repeats),
            'findusage_cold_median_ms': timings('findusage', True, cold_repeats)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path')
    parser.add_argument('target')
    parser.add_argument('--repeats', type=int, default=100)
    parser.add_argument('--cold-repeats', type=int, default=5)
    args = parser.parse_args()
    if min(args.repeats, args.cold_repeats) < 1:
        parser.error('Repeat counts must be positive.')
    print(json.dumps(benchmark(args.path, args.target, args.repeats, args.cold_repeats), indent=2))
