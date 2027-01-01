import json
from pathlib import Path
import runpy
import tempfile
import unittest


class SelectedInheritedLocalTests(unittest.TestCase):
    def test_exact_selected_getter_and_extension_group(self):
        root = Path(__file__).resolve().parent
        fixture = root/'tests/binding/selected_inherited_local_scalar_extension.cs.fixture'
        source = fixture.read_text()
        metadata = json.loads(fixture.with_name('selected_inherited_local_scalar_extension.json').read_text())
        run_case = runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory)/'guard.cs.fixture'
            info = case.with_name('guard.json')
            info.write_text(json.dumps(metadata))
            case.write_text(source)
            self.assertEqual(run_case(case),4)
            for bad in (
                source.replace('public string Text','public object Text'),
                source.replace('public static string Parse(this object value)', 'public static T Parse<T>(this object value)'),
            ):
                case.write_text(bad.replace('// call:parse','// read:text'))
                self.assertEqual(run_case(case),4)
            # A visible CLI extension name prevents the deferred generic
            # extension even though the selected local getter is known.
            metadata['System.Object'][22] = ['Parse']
            metadata['System.Object'][26] = {'Parse':['Sample']}
            info.write_text(json.dumps(metadata))
            case.write_text(source.replace('// call:parse','// read:text'))
            self.assertEqual(run_case(case),4)

    def test_selected_slot_consumer_rejects_competing_or_different_group(self):
        root = Path(__file__).resolve().parent
        fixture = root/'tests/binding/selected_inherited_local_scalar_extension.cs.fixture'
        source = fixture.read_text()
        metadata = json.loads(fixture.with_name('selected_inherited_local_scalar_extension.json').read_text())
        run_case = runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory)/'guard.cs.fixture'
            info = case.with_name('guard.json')
            info.write_text(json.dumps(metadata))
            # A competing overload or a different formal cannot be selected
            # by the class-slot identity proof.
            for bad in (
                source.replace('public new void Add(T item) {}','public new void Add(T item) {} public void Add(object item) {}'),
                source.replace('public new void Add(T item) {}','public void Add(string item) {}'),
            ):
                case.write_text(bad.replace('// call:baseCall,add','// call:baseCall'))
                self.assertEqual(run_case(case),4)

    def test_scoped_interpolation_does_not_discard_unknown_handler_group(self):
        root = Path(__file__).resolve().parent
        fixture = root/'tests/binding/selected_inherited_local_scalar_extension.cs.fixture'
        source = fixture.read_text()
        metadata = json.loads(fixture.with_name('selected_inherited_local_scalar_extension.json').read_text())
        run_case = runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']
        # The nearer class may accept a target-typed interpolation. Keep its
        # group opaque and do not cross it based on a supposed static string.
        source = source.replace('    public class Derived : Parent {','''    public class Handler {}
    public class Derived : Parent {
        public Result Request(Handler first, Handler second, string third = "") => new Result();''')
        start, end = source.index('            var response'), source.index('            for (int')
        source = source[:start] + '            Result response = new Result();\n' + source[end:]
        source = source.replace('// call:baseCall,add','// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory)/'guard.cs.fixture'
            case.write_text(source)
            case.with_name('guard.json').write_text(json.dumps(metadata))
            self.assertEqual(run_case(case),1)


if __name__ == '__main__':
    unittest.main()
