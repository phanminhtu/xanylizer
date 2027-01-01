import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class StringSplitCountPredicateExtensionTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_source_count_precedence(self):
        source = (ROOT / 'tests/python-binding/string_split_count_predicate_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/string_split_count_predicate_extension.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_missing_split_vector_proof(self):
        case = ROOT / 'tests/binding/string_split_count_predicate_extension.cs.fixture'
        metadata = json.loads(case.with_name('string_split_count_predicate_extension.json').read_text())
        metadata['System.String'][47].pop('SplitCharVector')
        source = case.read_text().replace('// call:notNull', '// skip')
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_missing_count_signature_inventory(self):
        case = ROOT / 'tests/binding/string_split_count_predicate_extension.cs.fixture'
        metadata = json.loads(case.with_name('string_split_count_predicate_extension.json').read_text())
        metadata['System.Linq.Enumerable'][34].pop('Count')
        source = case.read_text().replace('// call:notNull', '// skip')
        self.assertEqual(self.fixture(source, metadata), 1)


if __name__ == '__main__':
    unittest.main()
