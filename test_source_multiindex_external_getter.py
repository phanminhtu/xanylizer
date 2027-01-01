import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class SourceMultiindexExternalGetterTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_missing_exact_cli_getter(self):
        case = ROOT / 'tests/binding/source_multiindex_external_getter.cs.fixture'
        metadata = json.loads(case.with_name('source_multiindex_external_getter.json').read_text())
        metadata['System.Data.DataColumn'][4].pop('DefaultValue')
        source = case.read_text().replace('// call:convert', '// skip')
        self.assertEqual(self.fixture(source, metadata), 6)

    def test_unknown_indexer_operand_cannot_assume_result(self):
        case = ROOT / 'tests/binding/source_multiindex_external_getter.cs.fixture'
        metadata = json.loads(case.with_name('source_multiindex_external_getter.json').read_text())
        source = case.read_text().replace('void Run(int x,int y,string name)', 'void Run(int x,dynamic y,string name)')
        source = source.replace('// read:grid,cell', '// read:grid').replace('// call:convert', '// skip')
        source = source.replace('Grid[x,y] // read:grid\n          .Flag(1); // call:flag',
                                'Grid[x,y] // read:grid\n          .Flag(1); // skip')
        self.assertEqual(self.fixture(source, metadata), 6)


if __name__ == '__main__':
    unittest.main()
