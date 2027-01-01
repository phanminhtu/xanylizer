import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class CliNominalDateTimeReceiverChainTests(unittest.TestCase):
    def test_source_type_qualifier_shadow_and_extension_result(self):
        self.assertEqual(CASES.run_case(ROOT / 'tests/python-binding/cli_nominal_datetime_receiver_guards.cs.fixture'), 2)

    def test_missing_static_or_instance_signature_does_not_infer_datetime(self):
        case = ROOT / 'tests/binding/cli_nominal_datetime_receiver_chain.cs.fixture'
        source = case.read_text()
        metadata = json.loads(case.with_name('cli_nominal_datetime_receiver_chain.json').read_text())
        for guard in ('static', 'instance'):
            with self.subTest(guard=guard), tempfile.TemporaryDirectory() as directory:
                fixture = Path(directory) / 'guard.cs.fixture'
                if guard == 'static':
                    text = source.replace('DateTime.Now.AddDays(1).Begin(); // call:date',
                                          'DateTime.Now.AddDays(1)\n                .Begin(); // skip')
                else:
                    text = source.replace('model.FromDate.AddHours(-6).AddDays(1).Begin(); // call:date',
                                          'model.FromDate.AddHours(-6).AddDays(1)\n                .Begin(); // skip')
                    text = text.replace('input.DateTime.AddHours(-7).Label(); // call:label',
                                        'input.DateTime.AddHours(-7)\n                .Label(); // skip')
                fixture.write_text(text)
                d = json.loads(json.dumps(metadata))
                if guard == 'static':
                    d['System.DateTime'][21].pop('Now')
                else:
                    d['System.DateTime'][11].pop('AddHours')
                fixture.with_name('guard.json').write_text(json.dumps(d))
                self.assertEqual(CASES.run_case(fixture), 4)


if __name__ == '__main__':
    unittest.main()
