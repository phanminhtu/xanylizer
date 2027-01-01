import importlib.util,json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)

class ConstructedVarDictionaryForeachTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_missing_exact_enumeration_metadata(self):
        case = ROOT / 'tests/binding/dictionary_constructed_var_foreach.cs.fixture'
        metadata = json.loads(case.with_name('dictionary_constructed_var_foreach.json').read_text())
        metadata['System.Collections.Generic.Dictionary`2'][27].pop('ForeachCurrent')
        self.assertEqual(self.fixture(case.read_text().replace('// call:format','// skip'),metadata),1)

    def test_unproved_factory_does_not_infer_constructed_slot(self):
        case = ROOT / 'tests/binding/dictionary_constructed_var_foreach.cs.fixture'
        metadata = json.loads(case.with_name('dictionary_constructed_var_foreach.json').read_text())
        source = case.read_text().replace('new Dictionary<Guid,decimal>()','UnknownFactory()')
        self.assertEqual(self.fixture(source.replace('// call:format','// skip'),metadata),1)

if __name__ == '__main__':
    unittest.main()
