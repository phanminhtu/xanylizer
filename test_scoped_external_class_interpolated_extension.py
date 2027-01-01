import copy
import json
from pathlib import Path
import runpy
import tempfile
import unittest

class ScopedExternalClassInterpolatedExtensionTests(unittest.TestCase):
    def setUp(self):
        root=Path(__file__).resolve().parent
        case=root/'tests/binding/scoped_external_class_interpolated_extension.cs.fixture'
        self.source=case.read_text()
        self.meta=json.loads(case.with_name('scoped_external_class_interpolated_extension.json').read_text())
        self.run_case=runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']

    def check(self,source,meta):
        with tempfile.TemporaryDirectory() as folder:
            case=Path(folder)/'guard.cs.fixture'
            case.write_text(source)
            case.with_name('guard.json').write_text(json.dumps(meta))
            return self.run_case(case)

    def test_exact_for_loop_interpolation(self):
        self.assertEqual(self.check(self.source,self.meta),1)

    def test_scope_and_collision_guards(self):
        source=self.source.replace('public DataTable Table { get; set; }','public DataTable Table { get; set; } // target:table').replace('// call:filter','// read:table')
        self.check(source.replace('static class Ext {','static class Ext { public static DataTable Apply(this DataTable data, object other) => data;'),self.meta)
        for mutation in ('instance','inventory','base'):
            meta=copy.deepcopy(self.meta)
            if mutation=='instance': meta['System.Data.DataTable'][2].append('Apply')
            if mutation=='inventory': meta['System.Object']=meta['System.Object'][:22]
            if mutation=='base': meta.pop('System.ComponentModel.MarshalByValueComponent')
            self.check(source,meta)
