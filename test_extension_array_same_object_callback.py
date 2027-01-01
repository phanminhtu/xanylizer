import json
import runpy
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
run_case = runpy.run_path(str(ROOT / 'tools/test-binding-cases.py'))['run_case']

class SameObjectCallbackTests(unittest.TestCase):
    def test_competing_extension_optional_and_other_use_abstain(self):
        fixture = ROOT / 'tests/python-binding/extension_array_same_object_callback_guards.cs.fixture'
        self.assertEqual(run_case(fixture), 3)

    def test_missing_cli_inventory_and_instance_name_conflict_abstain(self):
        fixture = ROOT / 'tests/binding/extension_array_same_object_callback.cs.fixture'
        source = fixture.read_text().replace('// call:array,normalize', '// skip')
        metadata = json.loads(fixture.with_name('extension_array_same_object_callback.json').read_text())
        for problem in ('inventory', 'instance'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'guard.cs.fixture'
                file.write_text(source)
                data = json.loads(json.dumps(metadata))
                if problem == 'inventory':
                    data['System.Object'] = data['System.Object'][:22]
                else:
                    for name in ('System.Data.DataRow', 'System.Exception'):
                        data[name][2].append('NormalizeObject')
                file.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(file), 2)

if __name__ == '__main__':
    unittest.main()
