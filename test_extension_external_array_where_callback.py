import json
import runpy
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
run_case = runpy.run_path(str(ROOT / 'tools/test-binding-cases.py'))['run_case']

class ExternalArrayWhereCallbackTests(unittest.TestCase):
    def test_missing_predicate_inventory_conversion_or_interface_member_abstains(self):
        fixture = ROOT / 'tests/binding/extension_external_array_where_callback.cs.fixture'
        source = fixture.read_text()
        metadata = json.loads(fixture.with_name('extension_external_array_where_callback.json').read_text())
        for problem in ('predicate', 'conversion', 'interface', 'where'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'guard.cs.fixture'
                data = json.loads(json.dumps(metadata))
                content = source
                if problem in ('predicate', 'conversion'):
                    if problem == 'predicate':
                        data['System.Attribute'] = data['System.Attribute'][:37]
                    else:
                        data['System.Reflection.PropertyInfo'][14] = True
                    content = content.replace('props.Visit(p => Console.WriteLine(p.Name)); // call:sequence',
                                              'props.Visit(p => Console.WriteLine(p.Name)); // skip')
                    content = content.replace('fields.Visit(p => Console.WriteLine(p.Name)); // call:sequence',
                                              'fields.Visit(p => Console.WriteLine(p.Name)); // skip')
                elif problem == 'interface':
                    data['System.ComponentModel.IComponent'][2].append('GetType')
                    content = content.replace('fields.Visit(p => Console.WriteLine(p.Name)); // call:sequence',
                                              'fields.Visit(p => Console.WriteLine(p.Name)); // skip')
                else:
                    data['System.Object'][29].pop('Where')
                    content = content.replace('// call:sequence','// skip')
                file.write_text(content)
                file.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(file), 3)

if __name__ == '__main__':
    unittest.main()
