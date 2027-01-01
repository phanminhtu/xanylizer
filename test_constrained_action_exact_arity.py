import importlib.util
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ConstrainedActionExactArityTests(unittest.TestCase):
    def test_optional_params_and_attribute_arity_remain_opaque(self):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            shutil.copyfile(ROOT / 'tests/python-binding/constrained_action_exact_arity_guards.cs.fixture', case)
            shutil.copyfile(ROOT / 'tests/binding/constrained_action_exact_arity.json', case.with_name('guard.json'))
            self.assertEqual(CASES.run_case(case), 3)


if __name__ == '__main__':
    unittest.main()
