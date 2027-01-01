import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class OpenSequenceNestedListCallbackTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_wrong_slot_escape_and_unknown_outer_candidate(self):
        source = (ROOT / 'tests/python-binding/open_sequence_nested_list_callback_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/open_sequence_nested_list_callback.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 9)

    def test_missing_list_projection(self):
        case = ROOT / 'tests/binding/open_sequence_nested_list_callback.cs.fixture'
        metadata = json.loads(case.with_name('open_sequence_nested_list_callback.json').read_text())
        metadata['System.Collections.Generic.List`1'][7][1] = []
        source = case.read_text().replace('.Batch(size).Visit(batch => { // call:batch,visit',
                                          '.Batch(size) // call:batch\n                .Visit(batch => { // skip').replace('// call:text', '// skip')
        self.assertEqual(self.fixture(source, metadata), 3)


if __name__ == '__main__':
    unittest.main()
