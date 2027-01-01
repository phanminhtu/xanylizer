import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ScopedStringVectorExtensionTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_exact_vector_identity_and_nonstring_shadow(self):
        source = (ROOT / 'tests/python-binding/scoped_string_vector_extension_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/scoped_string_vector_extension_argument.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 2)

    def test_missing_cli_vector_identity(self):
        case = ROOT / 'tests/binding/scoped_string_vector_extension_argument.cs.fixture'
        metadata = json.loads(case.with_name('scoped_string_vector_extension_argument.json').read_text())
        metadata.pop('System.Array')
        source = case.read_text().replace('// call:sequence', '// read:tableName,reference,words')
        self.assertEqual(self.fixture(source, metadata), 1)


if __name__ == '__main__':
    unittest.main()
