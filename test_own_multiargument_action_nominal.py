import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class OwnMultiargumentActionNominalTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_competing_source_overload(self):
        source = (ROOT / 'tests/python-binding/own_multiargument_action_nominal_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/own_multiargument_action_nominal.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_missing_delegate_metadata(self):
        case = ROOT / 'tests/binding/own_multiargument_action_nominal.cs.fixture'
        metadata = json.loads(case.with_name('own_multiargument_action_nominal.json').read_text())
        metadata.pop('System.Action`1')
        source = case.read_text().replace('// call:reader', '// skip')
        self.assertEqual(self.fixture(source, metadata), 3)


if __name__ == '__main__':
    unittest.main()
