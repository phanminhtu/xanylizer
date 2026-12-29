import runpy
from pathlib import Path
import unittest
from unittest.mock import patch

module = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-syntax-index.py'))
compare = module['compare_indexes']


class CompareSyntaxIndexTests(unittest.TestCase):
    def test_matches_mismatches_and_unverified(self):
        class FakeIndex:
            def __init__(self, path):
                self.path = Path(path).resolve()
                self.syntax = str(path) == 'syntax'
                self.data = {'Engine': 'PythonTreeSitter' if self.syntax else 'Roslyn',
                             'AnalysisLevel': 'Syntax' if self.syntax else 'Semantic',
                             'Project': 'A.csproj', 'SourceFingerprint': 'same',
                             'Types': [['A', 'types/a.json', None, [], None, 'hash']],
                             'Kinds': ['SyntaxInvocation']}

            def query(self, command, target='', limit=20):
                if command == 'status':
                    return {'fresh': True}
                return [{'declarations': [['a.cs', 2, 3]]}]

            def verified_shard(self, path, digest):
                return {'Files': ['a.cs'], 'Members': [['.F', 'Method', [[0, 2, 3]]]],
                        'References': [[0, 0, 5, 1, 0, 0], [0, 0, 6, 1, 0, 0], [0, 0, 7, 1, 0, 0]]}

            def at(self, owner, file, line, column, limit):
                if line == 7:
                    return {'items': []}
                return {'items': [{'relation': 'reference', 'kind': 'Invocation',
                                   'symbol': {'id': 'A#1', 'kind': 'Method'}}]}

        original = FakeIndex.verified_shard
        def shard(self, path, digest):
            result = original(self, path, digest)
            result['Members'].append(['.G', 'Method', [[0, 3, 3]]])
            result['References'][1][0] = 1
            return result

        with patch.dict(compare.__globals__, {'Index': FakeIndex}), patch.object(FakeIndex, 'verified_shard', shard):
            result = compare('syntax', 'roslyn')
        self.assertEqual(result['counts'], {'matched': 1, 'mismatched': 1, 'unverified': 1})

    def test_rejects_negative_limit(self):
        with self.assertRaises(ValueError):
            compare('syntax', 'roslyn', -1)


if __name__ == '__main__':
    unittest.main()
