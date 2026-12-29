import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import shutil
import tempfile
import unittest


benchmark = runpy.run_path(str(Path(__file__).parent / 'tools/benchmark-published-invocations.py'))['benchmark']


@unittest.skipUnless(shutil.which('git') and importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Git and Tree-sitter C#')
class PublishedInvocationBenchmarkTests(unittest.TestCase):
    def test_partial_source_comparison_and_hash_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = 'class A { void F(int x) {} void G() { F(1); } }'
            (root / 'A.cs').write_text(source, encoding='utf-8')
            shard = {'Type': 'A', 'Files': ['A.cs', 'Missing.cs'],
                     'Members': [['A.F', 'Method', [[0, 1, source.index('F(') + 1]]]],
                     'References': [[0, 0, 1, source.rindex('F(') + 1, 0, 0]]}
            raw = json.dumps(shard).encode()
            (root / 'a.json').write_bytes(raw)
            index = {'Engine': 'Roslyn', 'AnalysisLevel': 'Semantic', 'Kinds': ['Invocation'],
                     'Types': [['A', 'a.json', None, [], None, hashlib.sha256(raw).hexdigest()]]}
            (root / 'index.json').write_text(json.dumps(index), encoding='utf-8')
            result = benchmark(root / 'index.json', 'A', root)
            self.assertEqual((result['source_files'], result['shard_files']), (1, 2))
            self.assertEqual((result['expected_positions'], result['matched_positions'],
                              result['unmatched_emissions']), (1, 1, 0))
            (root / 'a.json').write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                benchmark(root / 'index.json', 'A', root)


if __name__ == '__main__':
    unittest.main()
