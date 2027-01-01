import json
import runpy
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
run_case = runpy.run_path(str(ROOT / 'tools/test-binding-cases.py'))['run_case']

class OpenClassSlotKeyedCallbackTests(unittest.TestCase):
    def test_competing_group_capture_and_other_slot_abstain(self):
        self.assertEqual(run_case(ROOT / 'tests/python-binding/open_class_slot_keyed_callbacks_guards.cs.fixture'), 3)
    def test_unknown_generic_base_and_external_name_collision_abstain(self):
        fixture = ROOT / 'tests/binding/open_class_slot_keyed_callbacks.cs.fixture'
        source = fixture.read_text()
        metadata = json.loads(fixture.with_name('open_class_slot_keyed_callbacks.json').read_text())
        for problem in ('base', 'collision'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'guard.cs.fixture'
                data = json.loads(json.dumps(metadata))
                content = source.replace('// call:map', '// skip')
                if problem == 'base':
                    data['System.Collections.ObjectModel.KeyedCollection`2'] = data['System.Collections.ObjectModel.KeyedCollection`2'][:7]
                    content = content.replace('string Name { get; } }','string Name { get; } } // target:name').replace('// call:contains','// read:name')
                else:
                    data['System.Collections.ObjectModel.Collection`1'][2].append('AddToMap')
                path.write_text(content)
                path.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(path), 3)

if __name__ == '__main__':
    unittest.main()
