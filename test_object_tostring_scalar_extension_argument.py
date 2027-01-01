import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ObjectToStringScalarExtensionTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_source_member_does_not_assume_string_result(self):
        source = (ROOT / 'tests/python-binding/object_tostring_scalar_extension_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/object_tostring_scalar_extension_argument.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_missing_cli_method_metadata(self):
        case = ROOT / 'tests/binding/object_tostring_scalar_extension_argument.cs.fixture'
        metadata = json.loads(case.with_name('object_tostring_scalar_extension_argument.json').read_text())
        metadata['System.Object'][11].pop('ToString')
        source = case.read_text().replace('// call:text', '// skip')
        self.assertEqual(self.fixture(source, metadata), 1)


if __name__ == '__main__':
    unittest.main()
