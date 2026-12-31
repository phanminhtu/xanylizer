"""Compare two Python C# index builders on the same synthetic project.

No MSBuild or project source is needed. Ordinary external calls mix with
source methods and extensions; compare target-shard digests, not timing alone.
"""
import argparse
import json
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import tempfile

RUNNER = """
import json, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from csharp_syntax_index import build_index
start = time.perf_counter()
path = build_index(Path(sys.argv[2]), Path(sys.argv[3]))
elapsed = time.perf_counter() - start
data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
print(json.dumps({'seconds': elapsed, 'symbols': data['SymbolCount'], 'references': data['ReferenceCount'],
                  'types': [(row[0], row[5]) for row in data['Types']]}))
"""


def benchmark(before, after, methods=24, blocks=12, repeats=5):
    before, after = Path(before).resolve(), Path(after).resolve()
    if min(methods, blocks, repeats) < 1 or not all((p / 'csharp_syntax_index.py').is_file() for p in (before, after)):
        raise ValueError('Two index builder checkouts and positive counts are required.')
    with tempfile.TemporaryDirectory(prefix='xany-index-bench-') as directory:
        root = Path(directory)
        project, evidence = root / 'Fixture.csproj', root / 'msbuild.json'
        project.write_text('<Project />', encoding='utf-8')
        external = ('text.Trim(); text.ToUpper(); text.ToLower(); text.Normalize(); '
                    'text.Contains("a"); text.StartsWith("a"); text.EndsWith("z");')
        body = '\n'.join('worker.Touch(); text.Custom(); ' + external for _ in range(blocks))
        source = ('namespace Bench { class Worker { public void Touch() {} } '
                  'static class TextExtensions { public static string Custom(this string value) => value; } '
                  'class Reader {\n' + '\n'.join(
                      f'void Run{i}(Worker worker, string text) {{\n{body}\n}}'
                      for i in range(methods)) + '\n} }')
        (root / 'Case.cs').write_text(source, encoding='utf-8')
        (root / '.gitignore').write_text('analysis-out/\nmsbuild.json\n', encoding='utf-8')
        for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Benchmark', '-c',
                     'user.email=bench@example.invalid', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture']):
            subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
        evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                        'Items': {'Compile': [{'Identity': 'Case.cs'}]}}), encoding='utf-8')
        results = {'before': [], 'after': []}
        expected = None
        for iteration in range(repeats):
            # Alternate order to reduce warm-host bias.
            pairs = [('before', before), ('after', after)]
            for label, repo in pairs if iteration % 2 == 0 else reversed(pairs):
                shutil.rmtree(root / 'analysis-out', ignore_errors=True)
                output = subprocess.check_output([sys.executable, '-c', RUNNER, str(repo), str(project), str(evidence)],
                                                 text=True, encoding='utf-8', cwd=root)
                report = json.loads(output.strip().splitlines()[-1])
                signature = report['symbols'], report['references'], report['types']
                if expected is None:
                    expected = signature
                elif expected != signature:
                    raise ValueError('Published index shard digests differ.')
                results[label].append(report['seconds'])
        if expected[1] != methods * blocks * 2:
            raise ValueError('Expected source-call reference count was not produced.')
        before_time, after_time = (median(results[k]) for k in ('before', 'after'))
        return {'source_calls': methods * blocks * 2, 'external_calls': methods * blocks * 7,
                'symbols': expected[0], 'references': expected[1], 'identical_shards': True,
                'repeats_each': repeats, 'before_median_seconds': round(before_time, 3),
                'after_median_seconds': round(after_time, 3),
                'speedup_percent': round((before_time - after_time) / before_time * 100, 2),
                'before_seconds': [round(x, 3) for x in results['before']],
                'after_seconds': [round(x, 3) for x in results['after']]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before')
    parser.add_argument('--after', default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument('--methods', type=int, default=24)
    parser.add_argument('--blocks', type=int, default=12)
    parser.add_argument('--repeats', type=int, default=5)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.before, args.after, args.methods, args.blocks, args.repeats), indent=2))
