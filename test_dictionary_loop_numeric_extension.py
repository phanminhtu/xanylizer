import importlib.util,json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)

class DictionaryLoopNumericExtensionTests(unittest.TestCase):
    def fixture(self,source,metadata):
        with tempfile.TemporaryDirectory() as directory:
            case=Path(directory)/'guard.cs.fixture'
            case.write_text(source,encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata),encoding='utf-8')
            return CASES.run_case(case)

    def test_unknown_cli_dictionary_indexer_does_not_prove_type(self):
        case=ROOT/'tests/binding/dictionary_loop_numeric_extension.cs.fixture'
        metadata=json.loads(case.with_name('dictionary_loop_numeric_extension.json').read_text())
        metadata['System.Collections.Generic.Dictionary`2'][9]=None
        source=case.read_text().replace('// call:mark','// skip').replace('// call:toInt,format','// skip')
        self.assertEqual(self.fixture(source,metadata),2)

    def test_unknown_dynamic_key_cannot_infer_numeric_operand(self):
        case=ROOT/'tests/binding/dictionary_loop_numeric_extension.cs.fixture'
        metadata=json.loads(case.with_name('dictionary_loop_numeric_extension.json').read_text())
        source=case.read_text().replace('Table table)', 'Table table,dynamic unknown)')
        source=source.replace('row[table.Id].ToString()', 'unknown')
        source=source.replace('// call:mark','// skip').replace('// call:toInt,format','// skip')
        self.assertEqual(self.fixture(source,metadata),2)

if __name__=='__main__':
    unittest.main()
