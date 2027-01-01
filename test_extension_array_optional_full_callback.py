import runpy
import unittest
from pathlib import Path

class OptionalFullCallbackTests(unittest.TestCase):
    def test_omitted_argument_and_object_callback_competition_abstain(self):
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/extension_array_optional_full_callback_guards.cs.fixture'), 2)

if __name__ == '__main__':
    unittest.main()
