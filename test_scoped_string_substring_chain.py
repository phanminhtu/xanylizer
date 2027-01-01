import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ScopedStringSubstringChainTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def test_long_argument_does_not_assume_builtin_substring(self):
        source = (ROOT / 'tests/python-binding/scoped_string_substring_guards.cs.fixture').read_text()
        metadata = json.loads((ROOT / 'tests/binding/scoped_string_substring_chain.json').read_text())
        self.assertEqual(self.fixture(source, metadata), 1)

    def test_missing_metadata(self):
        case = ROOT / 'tests/binding/scoped_string_substring_chain.cs.fixture'
        source = case.read_text().replace('// call:decode,convert', '// skip')
        for slot, name in ((4, 'Length'), (11, 'Substring')):
            with self.subTest(slot=slot):
                metadata = json.loads(case.with_name('scoped_string_substring_chain.json').read_text())
                metadata['System.String'][slot].pop(name)
                self.fixture(source, metadata)


if __name__ == '__main__':
    unittest.main()
