import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class OpenSequenceScalarForwardingTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_visible_unknown_generic_competitor_blocks(self):
        source = (ROOT / 'tests/python-binding/open_sequence_scalar_forwarding_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/open_sequence_scalar_forwarding.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 4)

    def test_missing_framework_interface_ancestry(self):
        case = ROOT / 'tests/binding/open_sequence_scalar_forwarding.cs.fixture'
        metadata = json.loads(case.with_name('open_sequence_scalar_forwarding.json').read_text())
        metadata['System.Collections.Generic.IEnumerable`1'][1] = []
        source = case.read_text().replace('if (Mode == Mode.One) return Execute(items); // call:execute', 'if (Mode == Mode.One)\n                return Execute(items); // skip').replace('// call:text', '// skip').replace('// call:batch', '// skip')
        self.assertEqual(self.fixture(source, metadata), 4)


if __name__ == '__main__':
    unittest.main()
