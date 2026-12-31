import importlib.util
import tempfile
import unittest
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class OpenCallerNominalGenericTests(unittest.TestCase):
    def test_unsupported_and_shadowed_arguments_abstain(self):
        fixture = ROOT / 'tests/python-binding/open_caller_nominal_generic_guards.cs.fixture'
        self.assertEqual(CASES.run_case(fixture), 7)

    def test_incomplete_cli_metadata_does_not_prove_disjoint_class(self):
        fixture = ROOT / 'tests/binding/open_caller_nominal_generic.cs.fixture'
        source = fixture.read_text()
        # Only the three member calls are relevant here. Remove the nested
        # result's marker (its separate inner call remains indexed).
        source = source.replace('// call:closed,translate', '')
        source = source.replace('Source Data { get; }', 'Source Data { get; } // target:data')
        source = source.replace('// call:closed', '// read:data').replace('// call:open', '// read:data')
        metadata = json.loads(fixture.with_name('open_caller_nominal_generic.json').read_text())
        for broken in ('System.Object', 'System.Linq.Expressions.LambdaExpression'):
            with self.subTest(broken=broken), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'missing.cs.fixture'
                file.write_text(source)
                data = dict(metadata)
                data[broken] = data[broken][:14]
                file.with_name('missing.json').write_text(json.dumps(data))
                self.assertEqual(CASES.run_case(file), 3)


if __name__ == '__main__':
    unittest.main()
