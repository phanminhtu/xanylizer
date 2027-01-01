import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class CliArraySourceScalarFilterTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_shadowed_source_member(self):
        source = (ROOT / 'tests/python-binding/cli_array_source_scalar_filter_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/cli_array_source_scalar_filter.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_missing_vector_overload_group(self):
        case = ROOT / 'tests/binding/cli_array_source_scalar_filter.cs.fixture'
        metadata = json.loads(case.with_name('cli_array_source_scalar_filter.json').read_text())
        metadata['System.Data.DataTable'][5].pop('Select')
        source = case.read_text().replace('// call:filter,has', '// call:filter')
        self.assertEqual(self.fixture(source, metadata), 2)


if __name__ == '__main__':
    unittest.main()
