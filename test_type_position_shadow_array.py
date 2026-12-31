import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class TypePositionShadowArrayTests(unittest.TestCase):
    def test_invalid_or_opaque_array_arguments_and_callable_shadows_abstain(self):
        self.assertEqual(CASES.run_case(
            ROOT / 'tests/python-binding/type_position_shadow_array_guards.cs.fixture'), 7)


if __name__ == '__main__':
    unittest.main()
