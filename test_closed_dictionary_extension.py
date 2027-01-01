import importlib.util
from pathlib import Path
import unittest
import tempfile
import shutil

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ClosedDictionaryExtensionTests(unittest.TestCase):
    def test_exact_slot_and_lexical_competitors(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / 'guard.cs.fixture'
            shutil.copyfile(ROOT / 'tests/python-binding/closed_dictionary_extension_guards.cs.fixture', fixture)
            shutil.copyfile(ROOT / 'tests/binding/closed_dictionary_extension.json', fixture.with_name('guard.json'))
            self.assertEqual(CASES.run_case(fixture), 4)


if __name__ == '__main__':
    unittest.main()
