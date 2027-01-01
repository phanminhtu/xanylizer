from pathlib import Path
import runpy
import tempfile
import unittest


class RecursiveClassSlotMemberTests(unittest.TestCase):
    def test_only_exact_same_lexical_self_constraint(self):
        root=Path(__file__).resolve().parent
        fixture=root/'tests/binding/recursive_class_slot_member_access.cs.fixture'
        source=fixture.read_text()
        run_case=runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']
        import re
        with tempfile.TemporaryDirectory() as directory:
            case=Path(directory)/'guard.cs.fixture'
            case.write_text(source)
            self.assertEqual(run_case(case),5)
            for bad in (
                source.replace('where T : Factory<T>, new()', 'where T : class, new()'),
                source.replace('where T : Factory<T>, new()', 'where T : Other<T>, new()')
                      .replace('namespace Sample {','namespace Sample { public class Other<T> {}'),
                source.replace('class Factory<T> where', 'class Factory<T> : Base where')
                      .replace('namespace Sample {','namespace Sample { public class Base {}'),
            ):
                case.write_text(re.sub(r'// (read|write):\w+','// skip',bad))
                self.assertEqual(run_case(case),5)
            bad=source.replace('public string Read(T instance)', 'public string Read<T>(T instance)')
            case.write_text(bad.replace('// read:cached','// skip'))
            self.assertEqual(run_case(case),5)
            bad=source.replace('protected string cachedFileName','protected static string cachedFileName')
            case.write_text(bad.replace('// write:cached','// skip').replace('// read:cached','// skip'))
            self.assertEqual(run_case(case),5)


if __name__=='__main__':
    unittest.main()
