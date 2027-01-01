import importlib.util
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ClosedDictionaryInstanceResultTests(unittest.TestCase):
    def test_opaque_competing_method_and_distinct_dictionary_slot(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / 'guard.cs.fixture'
            shutil.copyfile(ROOT / 'tests/python-binding/closed_dictionary_instance_result_guards.cs.fixture', fixture)
            shutil.copyfile(ROOT / 'tests/binding/closed_dictionary_instance_result_extension.json', fixture.with_name('guard.json'))
            self.assertEqual(CASES.run_case(fixture), 2)


if __name__ == '__main__':
    unittest.main()
