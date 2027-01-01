import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class SourceConstructedInheritedScalarChainTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_hidden_source_group_and_non_string_length(self):
        source = (ROOT / 'tests/python-binding/source_constructed_inherited_scalar_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/source_constructed_inherited_scalar_chain.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 2)

    def test_missing_string_getter_metadata(self):
        case = ROOT / 'tests/binding/source_constructed_inherited_scalar_chain.cs.fixture'
        metadata = json.loads(case.with_name('source_constructed_inherited_scalar_chain.json').read_text())
        metadata['System.String'][4].pop('Length')
        source = case.read_text().replace('.ToString().Substring(Account.Length, 6).Display("default"); // call:largest,display',
                                          ' // call:largest\n            .ToString().Substring(Account.Length, 6)\n            .Display("default"); // skip')
        self.assertEqual(self.fixture(source, metadata), 3)


if __name__ == '__main__':
    unittest.main()
