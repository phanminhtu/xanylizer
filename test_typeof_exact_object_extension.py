import copy
import json
from pathlib import Path
import runpy
import tempfile
import unittest

class TypeofExactObjectExtensionTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        case = root/'tests/binding/typeof_exact_object_extension.cs.fixture'
        self.source = case.read_text()
        self.metadata = json.loads(case.with_name('typeof_exact_object_extension.json').read_text())
        self.run_case = runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']

    def check(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory)/'guard.cs.fixture'
            case.write_text(source)
            case.with_name('guard.json').write_text(json.dumps(metadata))
            return self.run_case(case)

    def test_exact_cli_type_object(self):
        self.assertEqual(self.check(self.source,self.metadata),2)

    def test_unknown_scope_competitor_or_getter(self):
        source = self.source.replace('// call:object','// skip')
        for mutation in ('base','inventory','instance','shadow'):
            meta=copy.deepcopy(self.metadata)
            if mutation=='base': meta.pop('System.Reflection.MemberInfo')
            if mutation=='inventory': meta['System.Object']=meta['System.Object'][:22]
            if mutation=='instance': meta['System.Type'][2].append('AsText')
            if mutation=='shadow': meta['System.Type'][0]='struct'
            self.check(source,meta)
        self.check(source.replace('static class Ext {','static class Ext { public static string AsText(this Type value) => "";'), self.metadata)
        self.check(source.replace('typeof(Alignment)','typeof(Unknown)').replace('typeof(DayOfWeek)','typeof(Unknown)'), self.metadata)
