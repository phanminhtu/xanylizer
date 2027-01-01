import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
ROOT=Path(__file__).resolve().parent
SPEC=importlib.util.spec_from_file_location('binding_cases', ROOT/'tools/test-binding-cases.py')
CASES=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)
CASE=ROOT/'tests/binding/source_callback_captured_getter.cs.fixture'

class SourceCallbackCapturedGetterTests(unittest.TestCase):
    def check(self,source,metadata,count):
        with tempfile.TemporaryDirectory() as d:
            case=Path(d)/'guard.cs.fixture'
            case.write_text(source,encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata),encoding='utf-8')
            self.assertEqual(CASES.run_case(case),count)

    def test_lexical_shadow_is_not_the_source_capture(self):
        source=CASE.read_text().replace('// call:consume','// skip').replace('// read:key,name','// read:name').replace(
            '            records.ForEach(record => {','            Column Key = new Column();\n            records.ForEach(record => {')
        self.check(source,json.loads(CASE.with_name('source_callback_captured_getter.json').read_text()),4)

    def test_incomplete_callback_proof_does_not_guess(self):
        source=CASE.read_text().replace('// call:consume','// skip').replace('// call:callback','// skip').replace('// read:table','// skip')
        metadata=json.loads(CASE.with_name('source_callback_captured_getter.json').read_text())
        metadata.pop('System.Action`1')
        self.check(source,metadata,4)
if __name__=='__main__':
    unittest.main()
