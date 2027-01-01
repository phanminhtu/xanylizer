import json
from pathlib import Path
import runpy
import tempfile
import unittest


class SourceGenericListDictionaryTests(unittest.TestCase):
    def test_exact_generic_result_and_complete_dictionary_candidates(self):
        root=Path(__file__).resolve().parent
        fixture=root/'tests/binding/source_generic_list_one_key_dictionary.cs.fixture'
        source=fixture.read_text()
        metadata=json.loads(fixture.with_name('source_generic_list_one_key_dictionary.json').read_text())
        run_case=runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case=Path(directory)/'guard.cs.fixture'
            info=case.with_name('guard.json')
            info.write_text(json.dumps(metadata))
            case.write_text(source)
            self.assertEqual(run_case(case),2)
            for bad in (
                source.replace('public static class Extensions {','''public static class Extensions {
        public static Dictionary<string,T> ToDictionary<T>(this List<T> values, Func<T,string> key) => null;'''),
                source.replace('where T : class => new List<T>()','where T : class => new List<T>()')
                      .replace('public List<T> GetList<T>', 'public IEnumerable<T> GetList<T>'),
                source.replace('public string Name { get; set; }','public object Name { get; set; }'),
            ):
                case.write_text(bad.replace('// read:name','// skip'))
                self.assertEqual(run_case(case),2)
            case.write_text(source.replace('// read:name','// skip'))
            group=metadata['System.Linq.Enumerable'][32]['ToDictionary']
            metadata['System.Linq.Enumerable'][32]['ToDictionary']=group[:-1]
            info.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case),2)
            metadata['System.Linq.Enumerable'][32]['ToDictionary']=group
            metadata.pop('System.ValueTuple`2')
            info.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case),2)


if __name__=='__main__':
    unittest.main()
