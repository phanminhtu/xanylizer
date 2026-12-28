from pathlib import Path
import hashlib
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from context_index import DEFAULT_CONTEXT_BUDGET, capabilities, context


class ContextFileSourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parent

    def plan(self, include_source, target='README.md'):
        return {
            'status': 'ready',
            'normalized_request': 'Inspect one file',
            'intent': 'search',
            'queries': [{'operation': 'file', 'target': target, 'include_source': include_source}],
            'rule_terms': []
        }

    def test_file_without_source_keeps_metadata_only(self):
        result = context(self.plan(False), directory=self.root)
        self.assertEqual(len(result['files']), 1)
        metadata = result['files'][0]
        self.assertEqual(metadata['path'], 'README.md')
        self.assertGreater(metadata['total_lines'], 0)
        self.assertNotIn('content', metadata)

    def test_file_source_honors_line_limit(self):
        result = context(self.plan(True), directory=self.root, limit=2)
        source = result['files'][0]
        self.assertEqual(source['start'], 1)
        self.assertEqual(source['end'], 2)
        self.assertEqual(source['total_lines'], len(self.root.joinpath('README.md').read_text(encoding='utf-8-sig').splitlines()))
        expected = self.root.joinpath('README.md').read_text(encoding='utf-8-sig').splitlines()[0:2]
        self.assertEqual(source['content'], '\n'.join(expected))
        self.assertTrue(result['truncated'])
        self.assertIn('File source: additional lines', result['omitted'])

    def test_file_source_has_bounded_default(self):
        result = context(self.plan(True), directory=self.root)
        source = result['files'][0]
        self.assertEqual(source['start'], 1)
        self.assertEqual(source['end'], 20)
        self.assertTrue(result['truncated'])
        self.assertIn('File source: additional lines', result['omitted'])

    def test_context_defaults_advertise_budget(self):
        self.assertEqual(capabilities()['defaults']['limit'], 20)
        self.assertEqual(capabilities()['defaults']['budget'], DEFAULT_CONTEXT_BUDGET)

    def test_symbol_source_uses_project_root_for_batch_index(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            project = root / 'sub'
            project.mkdir()
            (project / 'A.cs').write_text('class A\n{\n    void Run() {}\n}\n', encoding='utf-8')
            index = project / 'analysis-out' / 'projects' / 'Sub.csproj' / 'index.json'
            (index.parent / 'types').mkdir(parents=True)
            shard = dict(Type='Sub.A', Files=['A.cs'], Types=[], Foreign=[], References=[],
                         Strings=[], Members=[['Sub.A', 'NamedType', [[0, 1, 1]]],
                         ['.Run()', 'Method', [[0, 3, 5]], None, 0, None, None, [], None,
                          [[0, 3, 5, 3, 18]]]])
            raw = json.dumps(shard).encode()
            (index.parent / 'types/a.json').write_bytes(raw)
            manifest = dict(Format=2, Revision=4, SourceRoot='../../..', SourceCommit='abc',
                            SourceFingerprint='', IsDirty=False, CompilerErrors=[], WorkspaceDiagnostics=[],
                            UnresolvedCandidates=0, Kinds=['Unknown'],
                            Types=[['Sub.A', 'types/a.json', None, [], None, hashlib.sha256(raw).hexdigest(), 2, 0]])
            index.write_text(json.dumps(manifest), encoding='utf-8')
            plan = dict(status='ready', normalized_request='Read Run', intent='search',
                        queries=[dict(operation='symbol', target='Sub.A.Run', include_source=True)], rule_terms=[])
            with patch('query_index.index_status', return_value={'fresh': True, 'complete': True}):
                result = context(plan, directory=root, index=index)
            self.assertEqual(result['files'][0]['path'], 'sub/A.cs')
            self.assertEqual(result['files'][0]['content'], '    void Run() {}')
            self.assertEqual(result['warnings'], [])

    def test_limit_zero_without_budget_keeps_full_context(self):
        result = context(self.plan(True), directory=self.root, limit=0)
        source = result['files'][0]
        self.assertEqual(source['end'], source['total_lines'])
        self.assertFalse(result['truncated'])


if __name__ == '__main__':
    unittest.main()
