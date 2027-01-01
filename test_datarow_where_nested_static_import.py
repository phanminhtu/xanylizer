import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class DataRowWhereNestedStaticImportTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_missing_exact_nested_import_identity(self):
        case = ROOT / 'tests/binding/datarow_where_nested_static_import.cs.fixture'
        metadata = json.loads(case.with_name('datarow_where_nested_static_import.json').read_text())
        metadata['System.Environment'][15].remove('SpecialFolder')
        source = case.read_text().replace('// call:has', '// read:dde,table,primary')
        self.assertEqual(self.fixture(source, metadata), 2)

    def test_top_level_extension_static_import_still_blocks(self):
        case = ROOT / 'tests/binding/datarow_where_nested_static_import.cs.fixture'
        metadata = json.loads(case.with_name('datarow_where_nested_static_import.json').read_text())
        source = case.read_text().replace('using static System.Environment.SpecialFolder;', 'using static E.Ext;')
        source = source.replace('// call:has', '// read:dde,table,primary')
        self.assertEqual(self.fixture(source, metadata), 2)


if __name__ == '__main__':
    unittest.main()
