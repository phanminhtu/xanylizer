import runpy
from pathlib import Path
import unittest

compare = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-bases.py'))['compare_bases']


class CompareBasesTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {'Format': 2, 'TypeNames': ['object', 'N.Base', 'N.IFoo'],
                         'Types': [['N.A', 'a.json', 1, [2], None]]}
        self.usage = {'type_keys': ['N.A', 'N.Base', 'N.IFoo'], 'issues': [], 'uses': [
            {'owner': 'N.A', 'role': 'base', 'candidates': ['N.Base'], 'preprocessor_present': False},
            {'owner': 'N.A', 'role': 'base', 'candidates': ['N.IFoo'], 'preprocessor_present': False}]}

    def test_matching_and_uncertain_names(self):
        result = compare(self.usage, self.manifest, 'N.A')
        self.assertEqual(result['missing'], [])
        self.assertEqual(result['extra'], [])
        self.usage['uses'][1]['candidates'] = ['N.IFoo', 'Other.IFoo']
        result = compare(self.usage, self.manifest, 'N.A')
        self.assertEqual(result['missing'], ['N.IFoo'])
        self.assertEqual(len(result['uncertain']), 1)

    def test_missing_target_and_generic_names(self):
        self.usage['type_keys'].remove('N.A')
        with self.assertRaisesRegex(ValueError, 'missing or conflicting'):
            compare(self.usage, self.manifest, 'N.A')
        self.usage['type_keys'].append('N.A')
        self.manifest['TypeNames'][1] = 'N.Base<T>'
        with self.assertRaisesRegex(ValueError, 'Generic base'):
            compare(self.usage, self.manifest, 'N.A')

    def test_alias_and_scope_hint_evaluation(self):
        self.usage['uses'][0]['candidates'] = []
        self.usage['uses'][0]['alias_hint'] = {'candidates': ['N.Base']}
        self.usage['uses'][1]['candidates'] = ['Other.IFoo', 'N.IFoo']
        self.usage['uses'][1]['scope_hints'] = [{'scope': 'N', 'candidates': ['N.IFoo']}]
        result = compare(self.usage, self.manifest, 'N.A', use_hints=True)
        hints = result['hint_evaluation']
        self.assertEqual([row['status'] for row in hints['rows']], ['in_expected', 'in_expected'])
        self.assertEqual(hints['missing_names'], [])
        self.assertEqual(hints['extra_names'], [])
        self.assertFalse(hints['binding_verified'])
        self.assertEqual(result['missing'], ['N.Base', 'N.IFoo'])


if __name__ == '__main__':
    unittest.main()
