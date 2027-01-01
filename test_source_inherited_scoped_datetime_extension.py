import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class SourceInheritedScopedDateTimeTests(unittest.TestCase):
    def fixture(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            return CASES.run_case(case)

    def data(self):
        case = ROOT / 'tests/binding/source_inherited_scoped_datetime_extension.cs.fixture'
        return case.read_text(), json.loads(case.with_name('source_inherited_scoped_datetime_extension.json').read_text())

    def test_competing_generic_base_method_blocks_result_proof(self):
        source, metadata = self.data()
        source = source.replace('public class Middle<T> : Base where T:class {}',
                                'public class Middle<T> : Base where T:class { public new object Largest(string column=null, object whereColumn=null,object whereValue=null,Query query=null) => null; } // target:middle')
        source = source.replace('// call:largest', '// skip').replace('// call:object', '// skip')
        self.assertEqual(self.fixture(source, metadata), 2)

    def test_missing_exact_datetime_cli_method(self):
        source, metadata = self.data()
        metadata['System.DateTime'][11].pop('AddYears')
        self.assertEqual(self.fixture(source.replace('// call:object', '// skip'), metadata), 2)

    def test_typed_datetime_extension_competitor_blocks_object_guess(self):
        source, metadata = self.data()
        source = source.replace('   public static DateTime ConvertValue(this string',
                                '   public static DateTime ConvertValue(this object value, DateTime fallback) => fallback;\n   public static DateTime ConvertValue(this string')
        self.assertEqual(self.fixture(source.replace('// call:object', '// skip'), metadata), 2)

    def test_visible_cli_extension_competitor(self):
        source, metadata = self.data()
        obj = metadata['System.Object']
        obj[22].append('ConvertValue')
        obj[26]['ConvertValue'] = ['Sample']
        self.assertEqual(self.fixture(source.replace('// call:object', '// skip'), metadata), 2)


if __name__ == '__main__':
    unittest.main()
