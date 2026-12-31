"""Exact source inheritance and positional static overload guards."""
from pathlib import Path
import runpy
import unittest


class StaticInheritedCountTests(unittest.TestCase):
    def test_static_group_requires_exact_count_exclusion_and_signature(self):
        root = Path(__file__).resolve().parent
        case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(case(root / 'tests/python-binding/inherited_static_count_mismatch_guards.cs.fixture'), 6)


if __name__ == '__main__':
    unittest.main()
