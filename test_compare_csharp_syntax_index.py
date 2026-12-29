import runpy
from pathlib import Path
import unittest
from unittest.mock import patch

module = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-syntax-index.py'))
compare = module['compare_indexes']


class CompareSyntaxIndexTests(unittest.TestCase):
    def test_matches_mismatches_unverified_and_recall(self):
        class FakeIndex:
            def __init__(self, path):
                self.path = Path(path).resolve()
                self.syntax = str(path) == 'syntax'
                self.data = {'Engine': 'PythonTreeSitter' if self.syntax else 'Roslyn',
                             'AnalysisLevel': 'Syntax' if self.syntax else 'Semantic',
                             'Project': 'A.csproj', 'SourceFingerprint': 'same',
                             'PythonSyntaxSources': {'a.cs': 'hash'},
                             'Types': [['A', 'types/a.json', None, [], None, 'hash']],
                             'Kinds': ['SyntaxInvocation' if self.syntax else 'Invocation']}

            def query(self, command):
                return {'fresh': True}

            def verified_shard(self, path, digest):
                members = [['.F', 'Method', [[0, 2, 3]]], ['.G', 'Method', [[0, 3, 3]]],
                           ['.External', 'Method', []]]
                refs = ([[0, 0, 5, 1, 0, 0], [0, 0, 6, 1, 0, 0], [0, 0, 7, 1, 0, 0]]
                        if self.syntax else
                        [[0, 0, 5, 1, 0, 0], [1, 0, 6, 1, 0, 0], [1, 0, 8, 1, 0, 0],
                         [2, 0, 9, 1, 0, 0]])
                return {'Files': ['a.cs'], 'Members': members, 'References': refs}

        with patch.dict(compare.__globals__, {'Index': FakeIndex}):
            result = compare('syntax', 'roslyn')
        self.assertEqual(result['counts'], {'matched': 1, 'mismatched': 1, 'unverified': 1})
        self.assertEqual(result['recall']['roslyn_positions'], 3)
        self.assertEqual(result['recall']['matched_positions'], 1)
        self.assertEqual(result['recall']['missed_positions'], 2)
        self.assertEqual(result['recall']['ratio'], 1 / 3)
        self.assertEqual(result['recall']['excluded_non_source_targets'], 1)

    def test_rejects_negative_limit(self):
        with self.assertRaises(ValueError):
            compare('syntax', 'roslyn', -1)


if __name__ == '__main__':
    unittest.main()
