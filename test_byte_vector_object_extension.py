import importlib.util
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ByteVectorObjectExtensionTests(unittest.TestCase):
    def test_unproved_generic_nearer_namespace_and_list_are_not_guessed(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / 'guard.cs.fixture'
            shutil.copyfile(ROOT / 'tests/python-binding/byte_vector_object_extension_guards.cs.fixture', fixture)
            shutil.copyfile(ROOT / 'tests/binding/byte_vector_object_extension.json', fixture.with_name('guard.json'))
            self.assertEqual(CASES.run_case(fixture), 5)


if __name__ == '__main__':
    unittest.main()
