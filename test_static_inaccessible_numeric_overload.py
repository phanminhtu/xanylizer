import runpy
import unittest
from pathlib import Path

class StaticInaccessibleNumericOverloadTests(unittest.TestCase):
    def test_inaccessible_overload_filter_preserves_nested_and_unknown_declarations(self):
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/static_inaccessible_numeric_overload_guards.cs.fixture'), 2)

if __name__ == '__main__':
    unittest.main()
