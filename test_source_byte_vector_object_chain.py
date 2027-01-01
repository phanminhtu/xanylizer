import importlib.util
from pathlib import Path
import tempfile
import shutil
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class SourceByteVectorObjectChainTests(unittest.TestCase):
    def test_unknown_producer_and_exact_generic_consumer_competitors(self):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            shutil.copyfile(ROOT / 'tests/python-binding/source_byte_vector_object_chain_guards.cs.fixture', case)
            shutil.copyfile(ROOT / 'tests/binding/source_byte_vector_object_chain.json', case.with_name('guard.json'))
            self.assertEqual(CASES.run_case(case), 2)


if __name__ == '__main__':
    unittest.main()
