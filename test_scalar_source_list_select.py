import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ScalarSourceListSelectTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_visible_source_select_competitor(self):
        source = (ROOT / 'tests/python-binding/scalar_source_list_select_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/scalar_source_list_select.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_missing_framework_selector_group(self):
        case = ROOT / 'tests/binding/scalar_source_list_select.cs.fixture'
        metadata = json.loads(case.with_name('scalar_source_list_select.json').read_text())
        metadata['System.Linq.Enumerable'][31].pop('Select')
        source = case.read_text().replace('// call:quote,objectToText', '// call:quote').replace('// call:quote,stringToText', '// call:quote')
        self.assertEqual(self.fixture(source, metadata), 2)


if __name__ == '__main__':
    unittest.main()
