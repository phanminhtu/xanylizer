import runpy
import unittest
from pathlib import Path

class OwnProtectedParamsCaptureTests(unittest.TestCase):
    def test_exact_own_params_capture_guards(self):
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/own_protected_params_capture_guards.cs.fixture'), 6)

if __name__ == '__main__':
    unittest.main()
