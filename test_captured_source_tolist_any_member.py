import json
from pathlib import Path
import runpy
import tempfile
import unittest


class CapturedSourceToListAnyTests(unittest.TestCase):
    def test_complete_producer_and_predicate_scope(self):
        root=Path(__file__).resolve().parent
        fixture=root/'tests/binding/captured_source_tolist_any_member.cs.fixture'
        source=fixture.read_text()
        metadata=json.loads(fixture.with_name('captured_source_tolist_any_member.json').read_text())
        run_case=runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case=Path(directory)/'guard.cs.fixture'
            info=case.with_name('guard.json')
            info.write_text(json.dumps(metadata))
            case.write_text(source)
            self.assertEqual(run_case(case),1)
            # A visible return-only generic extension cannot infer its slot
            # from this receiver: retain the exact framework ToList proof.
            safe=source.replace('namespace Sample {','''namespace Sample {
    static class Extensions {
        public static List<T> ToList<T>(this object value) => null;
    }''')
            case.write_text(safe)
            self.assertEqual(run_case(case),1)
            for bad in (
                source.replace('namespace Sample {','''namespace Sample {
    static class Extensions {
        public static List<Item> ToList(this IEnumerable<Item> data) => null;
    }''').replace('// read:prim','// skip'),
                source.replace('namespace Sample {','''namespace Sample {
    static class Extensions {
        public static bool Any<T>(this List<T> data, System.Func<T,bool> predicate) => false;
    }''').replace('// read:prim','// skip'),
                source.replace('key => !records.Any','static key => !records.Any').replace('// read:prim','// skip'),
                source.replace('record => object.Equals(record.PrimValue, key)','record => object.Equals(record.PrimValue, null)').replace('// read:prim','// skip'),
                source.replace('key => !records.Any(record','records => !records.Any(record').replace('// read:prim','// skip'),
            ):
                case.write_text(bad)
                self.assertEqual(run_case(case),1)
            # No exact Framework candidate group => no contextual receiver.
            case.write_text(source.replace('// read:prim','// skip'))
            any_group=metadata['System.Linq.Enumerable'][31].pop('Any')
            info.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case),1)
            metadata['System.Linq.Enumerable'][31]['Any']=any_group
            metadata['System.Object'][29]['ToList']=[]
            info.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case),1)


if __name__=='__main__':
    unittest.main()
