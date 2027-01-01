import importlib.util
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ConcurrentBagSequenceExtensionTests(unittest.TestCase):
    def test_implicit_conversion_and_unknown_generic_competitor(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / 'guard.cs.fixture'
            shutil.copyfile(ROOT / 'tests/python-binding/concurrent_bag_sequence_guards.cs.fixture', fixture)
            shutil.copyfile(ROOT / 'tests/binding/concurrent_bag_sequence_extension.json', fixture.with_name('guard.json'))
            self.assertEqual(CASES.run_case(fixture), 3)


if __name__ == '__main__':
    unittest.main()
