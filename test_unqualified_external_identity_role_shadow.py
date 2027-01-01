import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
ROOT=Path(__file__).resolve().parent
SPEC=importlib.util.spec_from_file_location('binding_cases', ROOT/'tools/test-binding-cases.py')
CASES=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)
CASE=ROOT/'tests/binding/unqualified_external_identity_role_shadow.cs.fixture'

class UnqualifiedExternalIdentityRoleTests(unittest.TestCase):
    def check(self, source, metadata):
        with tempfile.TemporaryDirectory() as d:
            case=Path(d)/'guard.cs.fixture'
            case.write_text(source,encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata),encoding='utf-8')
            self.assertEqual(CASES.run_case(case),2)

    def test_external_identity_requires_complete_overload_group(self):
        source=CASE.read_text().replace('// call:row','// skip')
        metadata=json.loads(CASE.with_name('unqualified_external_identity_role_shadow.json').read_text())
        self.check(source.replace('public void Load(DataRow row)', 'public void Load(DataRow row, int x=0)'),metadata)
        self.check(source.replace('public bool Load(object val=null,string key=null)', 'public bool Load<T>(T val,string key=null)'),metadata)

    def test_local_delegate_is_a_real_shadow(self):
        source=CASE.read_text().replace('// call:row','// skip').replace('            Load(rows.Rows[0]);','            Action<DataRow> Load = row => {};\n            Load(rows.Rows[0]);')
        metadata=json.loads(CASE.with_name('unqualified_external_identity_role_shadow.json').read_text())
        self.check(source,metadata)
if __name__=='__main__':
    unittest.main()
