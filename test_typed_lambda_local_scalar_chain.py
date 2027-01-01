import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class TypedLambdaLocalScalarChainTests(unittest.TestCase):
    def test_direct_literal_arguments_require_exact_type(self):
        case = ROOT / 'tests/python-binding/typed_lambda_local_literal_extension_guards.cs.fixture'
        self.assertEqual(CASES.run_case(case), 3)

    def test_nonscalar_inner_extension_result_has_instance_member(self):
        case = ROOT / 'tests/python-binding/typed_lambda_local_scalar_chain_guards.cs.fixture'
        self.assertEqual(CASES.run_case(case), 1)


if __name__ == '__main__':
    unittest.main()
