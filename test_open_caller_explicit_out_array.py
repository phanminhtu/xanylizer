import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class OpenCallerExplicitOutArrayTests(unittest.TestCase):
    def test_unproved_expanded_params_and_out_scopes_abstain(self):
        self.assertEqual(CASES.run_case(
            ROOT / 'tests/python-binding/open_caller_explicit_out_array_guards.cs.fixture'), 8)


if __name__ == '__main__':
    unittest.main()
