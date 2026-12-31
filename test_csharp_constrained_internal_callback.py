import runpy
from pathlib import Path
import unittest


class ConstrainedInternalCallbackTests(unittest.TestCase):
    def test_unproved_inaccessible_and_mixed_callback_calls_abstain(self):
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/constrained_internal_callback_guards.cs.fixture'), 8)


if __name__ == '__main__':
    unittest.main()
