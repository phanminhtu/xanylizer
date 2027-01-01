import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class CliMathScalarResultChainTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_source_math_shadow(self):
        source = (ROOT / 'tests/python-binding/cli_math_scalar_result_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/cli_math_scalar_result_chain.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_no_exact_identity_proof(self):
        case = ROOT / 'tests/binding/cli_math_scalar_result_chain.cs.fixture'
        metadata = json.loads(case.with_name('cli_math_scalar_result_chain.json').read_text())
        metadata['System.Math'][23].pop('Abs(decimal)')
        source = case.read_text().replace('Math.Abs(amount).ToInt64(); // call:convert',
                                          'Math.Abs(amount).ToInt64(); // skip')
        self.assertEqual(self.fixture(source, metadata), 3)


if __name__ == '__main__':
    unittest.main()
