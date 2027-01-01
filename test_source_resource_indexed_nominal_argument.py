import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)
CASE=ROOT/'tests/binding/source_resource_indexed_nominal_argument.cs.fixture'

class SourceResourceIndexedNominalArgumentTests(unittest.TestCase):
    def guard(self, source, metadata, count=2):
        with tempfile.TemporaryDirectory() as d:
            case=Path(d)/'guard.cs.fixture'
            case.write_text(source,encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata),encoding='utf-8')
            self.assertEqual(CASES.run_case(case),count)
    def test_multiple_source_groups_not_reinterpreted(self):
        source=CASE.read_text().replace('// call:row','// skip').replace(
            '    public class Provider {','    public class Provider { public DataTable Read(string filter) => null;')
        self.guard(source,json.loads(CASE.with_name('source_resource_indexed_nominal_argument.json').read_text()))
    def test_missing_cli_indexer_or_resource_contract(self):
        source=CASE.read_text().replace('// call:row','// skip')
        metadata=json.loads(CASE.with_name('source_resource_indexed_nominal_argument.json').read_text())
        metadata['System.Data.DataRowCollection'][6]=[]
        self.guard(source,metadata)
        metadata=json.loads(CASE.with_name('source_resource_indexed_nominal_argument.json').read_text())
        metadata.pop('System.IDisposable')
        self.guard(source,metadata)
if __name__=='__main__':
    unittest.main()
