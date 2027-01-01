import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ScopedNominalExtensionIdentityTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_shadowed_dictionary_slot(self):
        source = (ROOT / 'tests/python-binding/scoped_nominal_extension_identity_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/scoped_nominal_extension_identity_arguments.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_missing_foreach_projection_metadata(self):
        case = ROOT / 'tests/binding/scoped_nominal_extension_identity_arguments.cs.fixture'
        metadata = json.loads(case.with_name('scoped_nominal_extension_identity_arguments.json').read_text())
        metadata['System.Collections.Generic.Dictionary`2'][27].pop('ForeachCurrent')
        source = case.read_text().replace('// call:vtext', '// skip').replace('// call:cell', '// skip')
        self.assertEqual(self.fixture(source, metadata), 4)


if __name__ == '__main__':
    unittest.main()
