import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class PrivateNestedListSelectTests(unittest.TestCase):
    def test_visible_source_select_is_not_treated_as_framework_select(self):
        self.assertEqual(CASES.run_case(
            ROOT / 'tests/python-binding/private_nested_list_select_collision.cs.fixture'), 1)

    def test_missing_projection_or_operator_proof_abstains(self):
        fixture = ROOT / 'tests/binding/private_nested_list_select_enumerator.cs.fixture'
        source = fixture.read_text().replace('// read:content,elements', '// read:elements')
        metadata = json.loads(fixture.with_name('private_nested_list_select_enumerator.json').read_text())
        for guard in ('projection', 'operator_unknown', 'operator_present'):
            with self.subTest(guard=guard), tempfile.TemporaryDirectory() as directory:
                case = Path(directory) / 'guard.cs.fixture'
                case.write_text(source)
                data = json.loads(json.dumps(metadata))
                if guard == 'projection':
                    data['System.Collections.Generic.List`1'][7] = [None, []]
                else:
                    data['System.Collections.Immutable.ImmutableArray`1'][14] = None if guard == 'operator_unknown' else True
                case.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(CASES.run_case(case), 1)


if __name__ == '__main__':
    unittest.main()
