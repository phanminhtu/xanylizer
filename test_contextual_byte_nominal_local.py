import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ContextualByteNominalLocalTests(unittest.TestCase):
    def test_shadow_and_competing_nominal_extension_abstain(self):
        self.assertEqual(CASES.run_case(ROOT / 'tests/python-binding/contextual_byte_nominal_local_guards.cs.fixture'), 5)

    def test_missing_capture_getter_or_cli_inventory_abstains(self):
        case = ROOT / 'tests/binding/contextual_byte_nominal_local.cs.fixture'
        metadata = json.loads(case.with_name('contextual_byte_nominal_local.json').read_text())
        source = case.read_text().replace('e.Directory.Bytes(col.Name).ToNominal(); // call:bytes,nominal',
                                         'e.Directory.Bytes( // skip\n                    col.Name)\n                    .ToNominal(); // skip')
        source = source.replace('// call:has', '// skip')
        for guard in ('getter', 'inventory'):
            with self.subTest(guard=guard), tempfile.TemporaryDirectory() as directory:
                fixture = Path(directory) / 'guard.cs.fixture'
                fixture.write_text(source)
                d = json.loads(json.dumps(metadata))
                if guard == 'getter':
                    d['System.IO.FileInfo'][4].pop('Directory')
                else:
                    d['System.Object'] = d['System.Object'][:22]
                fixture.with_name('guard.json').write_text(json.dumps(d))
                self.assertEqual(CASES.run_case(fixture), 4)


if __name__ == '__main__':
    unittest.main()
