import runpy
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

module = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-syntax-index.py'))
compare = module['compare_indexes']
classify = module['classify_misses']
classify_access = module['classify_access_misses']
summarize = module['summarize_targets']


def tied_comparison():
    """Identical input shard contents, but set traversal varies by hash seed."""
    class FakeIndex:
        def __init__(self, path):
            self.path = Path(path).resolve()
            self.syntax = str(path) == 'syntax'
            self.data = {'Engine': 'PythonTreeSitter' if self.syntax else 'Roslyn',
                         'AnalysisLevel': 'Syntax' if self.syntax else 'Semantic',
                         'Project': 'A.csproj', 'SourceFingerprint': 'same',
                         'Flags': {'Extension': 8},
                         'PythonSyntaxSources': {'a.cs': 'hash'},
                         'Types': [['A', 'types/a.json', None, [], None, 'hash']],
                         'Kinds': ['SyntaxInvocation' if self.syntax else 'Invocation']}

        def query(self, command):
            return {'fresh': True}

        def verified_shard(self, path, digest):
            if self.syntax:
                members = [['.Wrong', 'Method', [[0, 90, 1]]]]
                refs = [[0, 0, 99, 1, 0, 0]]
            else:
                members = [[f'.M{i:02}', 'Method', [[0, i + 1, 1]], None, 8]
                           for i in range(25)]
                members += [['.Z', 'Method', [[0, 51, 2]], None, 8],
                            ['.Y', 'Method', [[0, 50, 1]], None, 8]]
                refs = [[i, 0, 100 + i, 1, 0, 0] for i in range(25)]
                refs += [[25, 0, 99, 1, 0, 0], [26, 0, 99, 1, 0, 0]]
            return {'Files': ['a.cs'], 'Members': members, 'References': refs}

    with patch.dict(compare.__globals__, {'Index': FakeIndex, 'classify_misses': lambda *_: {}}):
        return compare('syntax', 'roslyn', classify=True)


class CompareSyntaxIndexTests(unittest.TestCase):
    def test_report_ties_and_declaration_sets_stable_across_hash_seeds(self):
        script = ('import json; from test_compare_csharp_syntax_index import tied_comparison; '
                  'print(json.dumps(tied_comparison(), sort_keys=True))')
        reports = [subprocess.check_output([sys.executable, '-c', script],
                   cwd=Path(__file__).resolve().parent,
                   env=dict(os.environ, PYTHONHASHSEED=str(seed)), text=True)
                   for seed in (1, 2, 3)]
        self.assertEqual(reports, [reports[0]] * len(reports))
        result = json.loads(reports[0])
        expected = [[f'A.M{i:02}', 1] for i in range(20)]
        self.assertEqual(result['recall']['missed_targets']['names'], expected)
        self.assertEqual(result['recall']['extension_misses']['targets'], expected)
        self.assertEqual(result['examples'][0]['roslyn_declarations'],
                         [[['a.cs', 50, 1]], [['a.cs', 51, 2]]])

    def test_summarizes_source_targets_once_per_position(self):
        targets = {('a', 1, 1): {('A', '.Field', 64)},
                   ('a', 2, 1): {('A', '.Field', 64)},
                   ('a', 3, 1): {('B', '.Value', 0), ('B', '.Value', None)}}
        result = summarize(set(targets), targets, 64, 20)
        self.assertEqual(result['names'], [('A.Field', 2), ('B.Value', 1)])
        self.assertEqual(result['kinds'], {'static': 2, 'instance': 1, 'unknown': 1})

    @unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                         importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
    def test_classifies_member_access_receivers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = 'class A { void M() { Field++; this.Value++; base.Count++; item.Name++; } }'
            raw = source.encode()
            (root / 'a.cs').write_bytes(raw)
            index = SimpleNamespace(path=root / 'analysis-out/index.json',
                                    data={'SourceRoot': '..', 'PythonSyntaxSources': {
                                        'a.cs': hashlib.sha256(raw).hexdigest()}})
            positions = {('a.cs', 1, source.index(name) + 1, 'ReadWrite')
                         for name in ('Field', 'Value', 'Count', 'Name')}
            self.assertEqual(classify_access(index, positions),
                             {'unqualified': 1, 'member_this': 1, 'member_base': 1, 'member_identifier': 1})
            (root / 'a.cs').write_bytes(raw + b' ')
            with self.assertRaisesRegex(ValueError, 'Source changed'):
                classify_access(index, positions)

    @unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                         importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
    def test_classifies_only_verified_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = 'class A { void M() { F(); this.G(); x.H<int>(); } }'
            raw = source.encode()
            (root / 'a.cs').write_bytes(raw)
            index = SimpleNamespace(path=root / 'analysis-out/index.json',
                                    data={'SourceRoot': '..', 'PythonSyntaxSources': {
                                        'a.cs': hashlib.sha256(raw).hexdigest()}})
            positions = {('a.cs', 1, source.index(name) + 1) for name in ('F()', 'G()', 'H<int>')}
            self.assertEqual(classify(index, positions),
                             {'unqualified': 1, 'member_this': 1, 'member_identifier_generic': 1})
            (root / 'a.cs').write_bytes(raw + b' ')
            with self.assertRaisesRegex(ValueError, 'Source changed'):
                classify(index, positions)

    def test_matches_mismatches_unverified_and_recall(self):
        class FakeIndex:
            def __init__(self, path):
                self.path = Path(path).resolve()
                self.syntax = str(path) == 'syntax'
                self.data = {'Engine': 'PythonTreeSitter' if self.syntax else 'Roslyn',
                             'AnalysisLevel': 'Syntax' if self.syntax else 'Semantic',
                             'Project': 'A.csproj', 'SourceFingerprint': 'same',
                             'Flags': {'Extension': 8},
                             'PythonSyntaxSources': {'a.cs': 'hash'},
                             'Types': [['A', 'types/a.json', None, [], None, 'hash']],
                             'Kinds': ['SyntaxInvocation' if self.syntax else 'Invocation']}

            def query(self, command):
                return {'fresh': True}

            def verified_shard(self, path, digest):
                members = [['.F', 'Method', [[0, 2, 3]]], ['.G', 'Method', [[0, 3, 3]], None, 8],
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
        with patch.dict(compare.__globals__, {'Index': FakeIndex, 'classify_misses': lambda *_: {}}):
            classified = compare('syntax', 'roslyn', classify=True)['recall']['extension_misses']
        self.assertEqual(classified, {'positions': 2, 'targets': [('A.G', 2)]})

    def test_rejects_negative_limit(self):
        with self.assertRaises(ValueError):
            compare('syntax', 'roslyn', -1)

    def test_reports_missing_member_access_positions(self):
        class FakeIndex:
            def __init__(self, path):
                self.path = Path(path).resolve()
                self.syntax = str(path) == 'syntax'
                self.data = {'Engine': 'PythonTreeSitter' if self.syntax else 'Roslyn',
                             'AnalysisLevel': 'Syntax' if self.syntax else 'Semantic',
                             'Project': 'A.csproj', 'SourceFingerprint': 'same',
                             'PythonSyntaxSources': {'a.cs': 'hash'},
                             'Types': [['A', 'types/a.json', None, [], None, 'hash']],
                             'Kinds': ['SyntaxRead'] if self.syntax else ['Read']}

            def query(self, command):
                return {'fresh': True}

            def verified_shard(self, path, digest):
                return {'Files': ['a.cs'], 'Members': [['.Field', 'Field', [[0, 2, 3]]]],
                        'References': [[0, 0, 5, 1, 0, 0]] if self.syntax else
                                      [[0, 0, 5, 1, 0, 0], [0, 0, 6, 4, 0, 0]]}

        with patch.dict(compare.__globals__, {'Index': FakeIndex, 'classify_misses': lambda *_: {},
                                             'classify_access_misses': lambda *_: {'unqualified': 1}}):
            result = compare('syntax', 'roslyn', limit=1, classify=True, member_accesses=True)['member_accesses']
        self.assertEqual(result['missed_examples'], [['a.cs', 6, 4, 'Read']])
        self.assertEqual(result['matched_positions'], 1)
        # Structural output is opt-in and includes member-access misses even
        # when callers do not explicitly ask for the access summary.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'structure.json'
            with patch.dict(compare.__globals__, {'Index': FakeIndex}), \
                    patch('csharp_structural_index.build_structural_index') as build:
                build.return_value = {'records': [{'anchor': 'matched'}]}
                structured = compare('syntax', 'roslyn', structural_output=path)
                self.assertEqual(build.call_args.args[4], {('a.cs', 6, 4, 'Read')})
                self.assertEqual(structured['structural_index']['positions'], 1)
                self.assertTrue(path.is_file())


if __name__ == '__main__':
    unittest.main()
