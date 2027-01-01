import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
ROOT=Path(__file__).resolve().parent
SPEC=importlib.util.spec_from_file_location('binding_cases', ROOT/'tools/test-binding-cases.py')
CASES=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)
CASE=ROOT/'tests/binding/selected_clr_class_local_pair_extension.cs.fixture'

class SelectedClrClassLocalPairTests(unittest.TestCase):
    def check(self,source,metadata):
        with tempfile.TemporaryDirectory() as d:
            case=Path(d)/'guard.cs.fixture'
            case.write_text(source,encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata),encoding='utf-8')
            self.assertEqual(CASES.run_case(case),3)

    def test_competing_producer_or_extension_not_ranked(self):
        source=CASE.read_text().replace('// call:diff','// skip')
        metadata=json.loads(CASE.with_name('selected_clr_class_local_pair_extension.json').read_text())
        self.check(source.replace('    public class Provider {','    public class Provider { public DataTable GetTable(int key) => null;'),metadata)
        self.check(source.replace('    public static class Ext {','    public static class Ext { public static DataTable Different(this object a, DataTable b) => b;'),metadata)

    def test_missing_external_class_chain(self):
        source=CASE.read_text().replace('// call:diff','// skip')
        metadata=json.loads(CASE.with_name('selected_clr_class_local_pair_extension.json').read_text())
        metadata.pop(metadata['System.Data.DataTable'][1][0])
        self.check(source,metadata)
if __name__=='__main__':
    unittest.main()
