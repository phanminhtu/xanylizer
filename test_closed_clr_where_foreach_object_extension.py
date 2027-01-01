import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ClosedClrWhereForeachObjectExtensionTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_source_where_precedence(self):
        source = (ROOT / 'tests/python-binding/closed_clr_where_foreach_object_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/closed_clr_where_foreach_object_extension.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_incomplete_projection_inventory(self):
        case = ROOT / 'tests/binding/closed_clr_where_foreach_object_extension.cs.fixture'
        metadata = json.loads(case.with_name('closed_clr_where_foreach_object_extension.json').read_text())
        metadata['System.Text.RegularExpressions.MatchCollection'][38]['ConcreteInterfaces'].pop()
        source = case.read_text().replace('// call:obj', '// skip')
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_missing_exact_object_getter(self):
        case = ROOT / 'tests/binding/closed_clr_where_foreach_object_extension.cs.fixture'
        metadata = json.loads(case.with_name('closed_clr_where_foreach_object_extension.json').read_text())
        metadata['System.Data.DataColumn'][4].pop('DefaultValue')
        source = case.read_text().replace('// call:obj', '// skip')
        self.assertEqual(self.fixture(source, metadata), 1)


if __name__ == '__main__':
    unittest.main()
