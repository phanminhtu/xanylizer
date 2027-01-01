import json
from pathlib import Path
import runpy
import tempfile
import unittest


class CreatedSourceNoninvocablePropertyTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        fixture = root / 'tests/binding/created_source_noninvocable_property_base_method.cs.fixture'
        self.source = fixture.read_text(encoding='utf-8')
        self.metadata = json.loads(fixture.with_name('created_source_noninvocable_property_base_method.json').read_text(encoding='utf-8'))
        self.run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']

    def check(self, source, expected=3):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'created.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('created.json').write_text(json.dumps(self.metadata), encoding='utf-8')
            self.assertEqual(self.run_case(case), expected)

    def test_exact_integer_property_and_new_receiver(self):
        self.check(self.source)
        guarded = self.source.replace('// call:count', '// skip')
        for source in (
            guarded.replace('public new int Count', 'public new object Count'),
            guarded.replace('public new int Count', 'public new dynamic Count'),
            guarded.replace('public new int Count', 'protected new int Count'),
            guarded.replace('public new int Count => Items.Count; // read:items', 'public new int Count = 0; // skip'),
            guarded.replace('public new int Count => Items.Count; // read:items', 'public new static int Count => 0; // skip'),
            guarded.replace('Series<Entry>', 'Series<Unknown>'),
            guarded.replace('object key=null', 'string key=null'),
            guarded.replace('Count(key,value)', 'Count(column:key,value:value)'),
        ):
            self.check(source)

    def test_full_source_group_and_required_formals(self):
        guarded = self.source.replace('// call:count', '// skip')
        self.check(guarded.replace('Filter options=null', 'Filter options'))
        self.check(guarded.replace('public int Count(object', 'protected int Count(object'))
        self.check(guarded.replace('public int Count(object', 'public static int Count(object'))
        self.check(guarded.replace('public void Dispose() {}', 'public void Dispose() {} public int Count(object column, object value) => 2;'))
        self.check(guarded.replace('public new int Count => Items.Count; // read:items',
            'public new Func<object,object,int> Count => (a,b) => 2; // skip'))


if __name__ == '__main__':
    unittest.main()
