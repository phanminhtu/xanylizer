import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class RegexSourceFactoryMatchTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def data(self):
        case = ROOT / 'tests/binding/regex_source_factory_match_chain.cs.fixture'
        return case.read_text(), json.loads(case.with_name('regex_source_factory_match_chain.json').read_text())

    def test_cache_requires_exact_regex_identity(self):
        from csharp_assembly_cache import _decode
        _, metadata = self.data()
        rows = {'System.Text.RegularExpressions.Regex': metadata['System.Text.RegularExpressions.Regex']}
        self.assertIn('System.Text.RegularExpressions.Regex',
                      _decode(json.dumps([rows, None, None, None]), False)[0])
        with self.assertRaises(ValueError):
            _decode(json.dumps([{'Sample.Unrelated': next(iter(rows.values()))}, None, None, None]), False)

    def test_missing_complete_match_overloads(self):
        source, metadata = self.data()
        metadata['System.Text.RegularExpressions.Regex'][50] = {}
        self.assertEqual(self.fixture(source.replace('// call:convert', '// skip'), metadata), 2)

    def test_unknown_factory_argument(self):
        source, metadata = self.data()
        source = source.replace('RegexOptions options = RegexOptions.Singleline | RegexOptions.IgnoreCase) {', 'dynamic options) {')
        source = source.replace('// call:convert', '// skip')
        self.assertEqual(self.fixture(source, metadata), 2)

    def test_dynamic_group_index_cannot_assume_string(self):
        source, metadata = self.data()
        source = source.replace('RegexOptions options = RegexOptions.Singleline | RegexOptions.IgnoreCase) {', 'RegexOptions options, dynamic key) {')
        source = source.replace('Groups[1]', 'Groups[key]').replace('// call:convert', '// skip')
        self.assertEqual(self.fixture(source, metadata), 2)

    def test_overload_factory_result_not_guessed(self):
        source, metadata = self.data()
        source = source.replace('   public static decimal Run', '   private static object GetRegex(object pattern,RegexOptions options) => null;\n   public static decimal Run')
        self.assertEqual(self.fixture(source.replace('// call:convert', '// skip'), metadata), 2)


if __name__ == '__main__':
    unittest.main()
