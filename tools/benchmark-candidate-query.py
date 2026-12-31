"""Compare indexed candidate name lookup against a loaded flat structural scan."""
import argparse
import json
from pathlib import Path
import re
import sqlite3
from contextlib import closing
from statistics import median
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from csharp_candidate_index import decode_payload, query
from csharp_structural_index import query as flat_query


def benchmark(path, name, repeats=30):
    if repeats < 1:
        raise ValueError('Repeats must be positive.')
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True)) as con:
        plan = [row[-1] for row in con.execute('EXPLAIN QUERY PLAN SELECT payload FROM candidates WHERE name=?', (name,))]
        data = {'format': 1, 'source_fingerprint': 'benchmark',
                'records': [decode_payload(row[0]) for row in con.execute('SELECT payload FROM candidates ORDER BY id')]}
    pattern = '^' + re.escape(name) + '$'
    indexed = query(path, name=name, limit=0)
    flat = flat_query(data, identifier=pattern, limit=0)
    if indexed['items'] != flat['items']:
        raise ValueError('Indexed and flat candidate positions differ.')

    def measure(call):
        values = []
        for _ in range(repeats):
            start = perf_counter()
            call()
            values.append((perf_counter()-start)*1000)
        return round(median(values), 3)

    return {'name': name, 'total_rows': len(data['records']), 'candidates': indexed['total'],
            'positions_equal': True, 'query_plan': plan, 'repeats': repeats,
            'indexed_open_query_median_ms': measure(lambda: query(path, name=name, limit=20)),
            'flat_loaded_scan_median_ms': measure(lambda: flat_query(data, identifier=pattern, limit=20))}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path')
    parser.add_argument('name')
    parser.add_argument('--repeats', type=int, default=30)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.path,args.name,args.repeats), indent=2))
