import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class CliStaticStringGetterTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_shadowed_static_qualifier_is_not_framework(self):
        metadata = json.loads((ROOT / 'tests/binding/cli_static_string_getter_chain.json').read_text())
        source = (ROOT / 'tests/python-binding/cli_static_string_getter_chain_guards.cs.fixture').read_text()
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_missing_static_getter_evidence(self):
        case = ROOT / 'tests/binding/cli_static_string_getter_chain.cs.fixture'
        metadata = json.loads(case.with_name('cli_static_string_getter_chain.json').read_text())
        metadata['System.Environment'][21].pop('NewLine')
        source = case.read_text().replace('.ReadContent().Replace(Environment.NewLine, "").Decode(); // call:read,decode',
                                          '.ReadContent() // call:read\n            .Replace(Environment.NewLine, "")\n            .Decode(); // skip')
        source = source.replace('input.Replace(Environment.NewLine, "").Decode(); // call:decode',
                                'input.Replace(Environment.NewLine, "")\n            .Decode(); // skip')
        self.assertEqual(self.fixture(source, metadata), 3)


if __name__ == '__main__':
    unittest.main()
