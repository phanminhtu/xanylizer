import codecs
import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import tempfile
import unittest


compare = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-syntax.py'))['compare']


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class CompareCSharpSyntaxTests(unittest.TestCase):
    def test_accessor_symbols_are_accounted_for_separately(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = 'class A { int P { get; set; } int Q => 1; }'
            (root / 'a.cs').write_text(source, encoding='utf-8')
            point = lambda text: [0, 1, source.index(text) + 1]
            shard = {'Type': 'A', 'Files': ['a.cs'], 'Members': [
                ['A.P.get', 'Method', [point('get')]],
                ['A.P.set', 'Method', [point('set')]],
                ['int value', 'Parameter', [point('set')]],
                ['A.Q.get', 'Method', [point('1')]],
                ['lambda expression', 'Method', [point('P')]],
                ['A.Unknown', 'Method', [point('class')]]]}
            raw = json.dumps(shard).encode()
            (root / 'a.json').write_bytes(raw)
            index = {'Format': 2, 'Types': [
                ['A', 'a.json', None, [], None, hashlib.sha256(raw).hexdigest()]]}
            (root / 'index.json').write_text(json.dumps(index), encoding='utf-8')
            result = compare(root / 'index.json', 'A', root)
            self.assertEqual(result['matched_positions'], 2)
            self.assertEqual(result['compiler_generated'], {
                'implicit_accessor_value': 1, 'expression_bodied_getter': 1, 'lambda_method': 1})
            self.assertEqual(len(result['unmatched']), 1)

    def test_positions_and_hash_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'a.cs').write_bytes(codecs.BOM_UTF8 + 'class A { int x; }\r\n'.encode())
            shard = {'Type': 'A', 'Files': ['a.cs'],
                     'Members': [['A', 'NamedType', [[0, 1, 7]]],
                                 ['A.x', 'Field', [[0, 1, 15]]]]}
            shard_path = root / 'a.json'
            raw = json.dumps(shard).encode()
            shard_path.write_bytes(raw)
            index = {'Format': 2, 'Types': [
                ['A', 'a.json', None, [], None, hashlib.sha256(raw).hexdigest()]]}
            index_path = root / 'index.json'
            index_path.write_text(json.dumps(index), encoding='utf-8')
            result = compare(index_path, 'A', root)
            self.assertEqual((result['indexed_positions'], result['matched_positions']), (2, 2))
            shard['Members'][1][2][0][2] = 14
            raw = json.dumps(shard).encode()
            shard_path.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                compare(index_path, 'A', root)
            index['Types'][0][5] = hashlib.sha256(raw).hexdigest()
            index_path.write_text(json.dumps(index), encoding='utf-8')
            result = compare(index_path, 'A', root)
            self.assertEqual(result['matched_positions'], 1)
            self.assertEqual(result['unmatched'][0]['column'], 14)

    def test_source_must_stay_inside_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            shard = {'Type': 'A', 'Files': ['../a.cs'],
                     'Members': [['A', 'NamedType', [[0, 1, 7]]]]}
            raw = json.dumps(shard).encode()
            (root / 'a.json').write_bytes(raw)
            index = {'Format': 2, 'Types': [
                ['A', 'a.json', None, [], None, hashlib.sha256(raw).hexdigest()]]}
            (root / 'index.json').write_text(json.dumps(index), encoding='utf-8')
            result = compare(root / 'index.json', 'A', source)
            self.assertEqual(result['errors'][0]['reason'], 'outside_source_root')


if __name__ == '__main__':
    unittest.main()
