"""Compare one-shot and session queries against the same published index."""
import argparse
import json
from pathlib import Path
import sys
from time import perf_counter
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from query_index import Index, query_index


def measure(run, repetitions):
    tracemalloc.start()
    started = perf_counter()
    try:
        for _ in range(repetitions):
            result = run()
        seconds = perf_counter() - started
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return result, {'seconds': round(seconds, 6), 'peak_python_bytes': peak}


def benchmark(path, command, target, repetitions):
    if repetitions < 1:
        raise ValueError('Repetitions must be positive.')
    path = Path(path).resolve()
    manifest = json.loads(path.read_text(encoding='utf-8-sig'))
    size = path.stat().st_size + sum((path.parent / row[1]).stat().st_size for row in manifest['Types'])
    one, one_time = measure(lambda: query_index(path, command, target), repetitions)
    session, setup_seconds = None, 0

    def run_session():
        nonlocal session, setup_seconds
        if session is None:
            started = perf_counter()
            session = Index(path)
            setup_seconds = perf_counter() - started
        return session.query(command, target)

    cached, cached_time = measure(run_session, repetitions)
    return {'command': command, 'repetitions': repetitions, 'index_bytes': size,
            'equal': one == cached, 'one_shot': one_time,
            'session': dict(cached_time, setup_seconds=round(setup_seconds, 6)),
            'note': 'Python allocations only. Filesystem cache and run order affect timings.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index', type=Path)
    parser.add_argument('command')
    parser.add_argument('target')
    parser.add_argument('--repetitions', type=int, default=20)
    args = parser.parse_args()
    try:
        result = benchmark(args.index, args.command, args.target, args.repetitions)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, 'Benchmark failed: ' + str(error) + '\n')
    print(json.dumps(result, separators=(',', ':')))
    sys.exit(int(not result['equal']))
