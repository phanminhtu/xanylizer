import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class CliCastPredicateExtensionTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_visible_source_predicate_competitor(self):
        source = (ROOT / 'tests/python-binding/cli_cast_predicate_extension_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/cli_cast_predicate_extension.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_missing_cli_overload_inventory(self):
        case = ROOT / 'tests/binding/cli_cast_predicate_extension.cs.fixture'
        metadata = json.loads(case.with_name('cli_cast_predicate_extension.json').read_text())
        metadata['System.Linq.Enumerable'][32].pop('FirstOrDefault')
        source = case.read_text().replace('// call:text', '// read:title')
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_unknown_external_element_operator(self):
        case = ROOT / 'tests/binding/cli_cast_predicate_extension.cs.fixture'
        metadata = json.loads(case.with_name('cli_cast_predicate_extension.json').read_text())
        metadata['System.Data.DataColumn'][14] = None
        source = case.read_text().replace('// call:text', '// read:title')
        self.assertEqual(self.fixture(source, metadata), 1)


if __name__ == '__main__':
    unittest.main()
