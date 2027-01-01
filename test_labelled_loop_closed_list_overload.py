import copy
import json
from pathlib import Path
import runpy
import tempfile
import unittest


class LabelledLoopListTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        fixture = root / 'tests/binding/labelled_loop_closed_list_overload.cs.fixture'
        self.source = fixture.read_text(encoding='utf-8')
        self.metadata = json.loads(fixture.with_name('labelled_loop_closed_list_overload.json').read_text(encoding='utf-8'))
        self.run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']

    def check(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'label.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('label.json').write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(self.run_case(case), 2)

    def test_lexical_list_and_scalar_identity(self):
        self.check(self.source, self.metadata)
        guarded = self.source.replace('// call:external', '// skip')
        for source in (
            guarded.replace('List<DataRow> current = new List<DataRow>()', 'var current = new List<DataRow>()'),
            guarded.replace('List<DataRow> current = new List<DataRow>()', 'List<DataRow> current = input'),
            guarded.replace('Add(current, 1)', 'Add(current, 1L)'),
            guarded.replace('Add(current, 1)', 'Add(list: current, status: 1)'),
            guarded.replace('foreach (DataRow item in input)', 'foreach (DataRow current in input)').replace('current.Add(item)', ''),
        ):
            self.check(source, self.metadata)
        guarded = self.source.replace('// call:nested', '// skip')
        for source in (
            guarded.replace('int status = total<2?1:2', 'long status = total<2?1:2'),
            guarded.replace('int status = total<2?1:2', 'var status = total<2?1:2'),
            guarded.replace('List<Target> rows = new List<Target>()', 'List<Target> rows = null'),
        ):
            self.check(source, self.metadata)

    def test_outer_label_only_after_exact_inner_block_and_for(self):
        self.check(self.source, self.metadata)
        guarded = self.source.replace('// call:nested', '// skip')
        self.check(guarded.replace('for(int i=0;i<total;i++)', 'foreach(int i in new int[0])'), self.metadata)

    def test_complete_invariant_overload_group(self):
        guarded = self.source.replace('// call:external', '// skip').replace('// call:nested', '// skip')
        invalid = copy.deepcopy(self.metadata)
        invalid['System.Collections.Generic.List' + chr(96) + '1'][0] = 'interface'
        self.check(guarded, invalid)
        self.check(guarded.replace('bool Add(List<DataRow> list, int status)', 'bool Add(List<DataRow> list, long status)'), self.metadata)
        self.check(self.source.replace('// call:external', '// skip').replace('bool Add(List<DataRow> list, int status)', 'bool Add<T>(List<DataRow> list, int status)'), self.metadata)


if __name__ == '__main__':
    unittest.main()
