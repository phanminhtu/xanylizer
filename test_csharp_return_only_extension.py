"""Regression for implicit generic inference in exact nominal extensions."""
import runpy
from pathlib import Path
import unittest


class ReturnOnlyExtensionTests(unittest.TestCase):
    def test_inferable_and_explicit_generic_extension_are_not_discarded(self):
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/implicit_external_class_return_only_extension_guards.cs.fixture'), 3)


if __name__ == '__main__':
    unittest.main()
