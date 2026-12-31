import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class DataRowWhereNominalStringKeyTests(unittest.TestCase):
    def test_visible_source_where_competitor_blocks_framework_parameter(self):
        self.assertEqual(CASES.run_case(ROOT / 'tests/python-binding/datarow_where_nominal_string_key_collision.cs.fixture'), 2)

    def test_missing_signature_key_or_nonstring_source_key_abstains(self):
        case = ROOT / 'tests/binding/datarow_where_nominal_string_key.cs.fixture'
        source = case.read_text().replace('r[DDE.Table.PrimaryName].NotNull()) // call:has',
                                         'r[DDE.Table.PrimaryName]\n                    .NotNull()) // skip')
        metadata = json.loads(case.with_name('datarow_where_nominal_string_key.json').read_text())
        for guard in ('where', 'indexer', 'key'):
            with self.subTest(guard=guard), tempfile.TemporaryDirectory() as directory:
                fixture = Path(directory) / 'guard.cs.fixture'
                fixture.write_text(source.replace('string PrimaryName', 'object PrimaryName') if guard == 'key' else source)
                data = json.loads(json.dumps(metadata))
                if guard == 'where':
                    data['System.Linq.Enumerable'][31].pop('Where')
                elif guard == 'indexer':
                    data['System.Data.DataRow'][6].remove(['string'])
                fixture.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(CASES.run_case(fixture), 2)


if __name__ == '__main__':
    unittest.main()
