from pathlib import Path
import unittest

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

    def test_limit_zero_without_budget_keeps_full_context(self):
        result = context(self.plan(True), directory=self.root, limit=0)
        source = result['files'][0]
        self.assertEqual(source['end'], source['total_lines'])
        self.assertFalse(result['truncated'])


if __name__ == '__main__':
    unittest.main()
