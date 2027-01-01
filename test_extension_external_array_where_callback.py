import json
import runpy
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
run_case = runpy.run_path(str(ROOT / 'tools/test-binding-cases.py'))['run_case']

class ExternalArrayWhereCallbackTests(unittest.TestCase):
    def test_missing_predicate_inventory_conversion_or_interface_member_abstains(self):
        fixture = ROOT / 'tests/binding/extension_external_array_where_callback.cs.fixture'
        source = fixture.read_text()
        metadata = json.loads(fixture.with_name('extension_external_array_where_callback.json').read_text())
        for problem in ('predicate', 'conversion', 'interface', 'where'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'guard.cs.fixture'
                data = json.loads(json.dumps(metadata))
                content = source
                if problem in ('predicate', 'conversion'):
                    if problem == 'predicate':
                        data['System.Attribute'] = data['System.Attribute'][:37]
                    else:
                        data['System.Reflection.PropertyInfo'][14] = True
                    content = content.replace('props.Visit(p => Console.WriteLine(p.Name)); // call:sequence',
                                              'props.Visit(p => Console.WriteLine(p.Name)); // skip')
                    content = content.replace('fields.Visit(p => Console.WriteLine(p.Name)); // call:sequence',
                                              'fields.Visit(p => Console.WriteLine(p.Name)); // skip')
                elif problem == 'interface':
                    data['System.ComponentModel.IComponent'][2].append('GetType')
                    content = content.replace('fields.Visit(p => Console.WriteLine(p.Name)); // call:sequence',
                                              'fields.Visit(p => Console.WriteLine(p.Name)); // skip')
                else:
                    data['System.Object'][29].pop('Where')
                    content = content.replace('// call:sequence','// skip')
                file.write_text(content)
                file.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(file), 3)

class ExternalArrayAnonymousSelectorTests(unittest.TestCase):
    def test_unknown_select_inventory_and_array_member_abstain(self):
        fixture = ROOT / 'tests/binding/anonymous_external_array_selector.cs.fixture'
        source = fixture.read_text().replace('Value = p.Name });', 'Value = p.Name }); // skip')
        metadata = json.loads(fixture.with_name('anonymous_external_array_selector.json').read_text())
        for problem in ('select', 'array', 'source'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'guard.cs.fixture'
                data = json.loads(json.dumps(metadata))
                text = source
                if problem == 'select':
                    data['System.Object'][29].pop('Select')
                elif problem == 'array':
                    data['System.Array'][2].append('Select')
                else:
                    text = text.replace('class Reader {', '''
    static class Alternate {
        public static R Select<R>(this PropertyInfo[] source, Func<Item,R> callback) => default;
    }
    class Item { public int Name { get; set; } }
    class Reader {''')
                file.write_text(text)
                file.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(file), 2)

class ReflectionScalarAnonymousSelectorTests(unittest.TestCase):
    def test_unknown_scalar_groups_abstain(self):
        fixture = ROOT / 'tests/binding/anonymous_reflection_scalar_selector.cs.fixture'
        source = fixture.read_text().replace('?.ToString()) });', '?.ToString()) }); // skip')
        metadata = json.loads(fixture.with_name('anonymous_reflection_scalar_selector.json').read_text())
        for typename, slot, member in (
                ('System.Reflection.PropertyInfo',37,'GetValue'),
                ('System.Web.HttpUtility',37,'UrlEncode'),
                ('System.Object',11,'ToString')):
            with self.subTest(typename=typename), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'guard.cs.fixture'
                data = json.loads(json.dumps(metadata))
                data[typename][slot].pop(member)
                file.write_text(source)
                file.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(file), 2)

class AnonymousReflectionPipelineTests(unittest.TestCase):
    def test_unknown_or_competing_pipeline_scope_abstains(self):
        fixture = ROOT / 'tests/binding/anonymous_reflection_scalar_pipeline.cs.fixture'
        source = fixture.read_text().replace('// call:predicate','// skip').replace(
            '.Select(x => $"{x.Key}={x.Value}");', '.Select(x => $"{x.Key}={x.Value}"); // skip')
        metadata = json.loads(fixture.with_name('anonymous_reflection_scalar_pipeline.json').read_text())
        for problem in ('where_inventory', 'select_inventory', 'source_where', 'predicate_collision',
                        'cli_predicate_collision', 'static_import'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'guard.cs.fixture'
                data = json.loads(json.dumps(metadata))
                text = source
                if problem in ('where_inventory', 'select_inventory'):
                    data['System.Object'][29].pop('Where' if problem == 'where_inventory' else 'Select')
                elif problem == 'source_where':
                    text = text.replace('static class Predicates {', '''
    static class Alternate {
        public static System.Collections.Generic.IEnumerable<T> Where<T>(
            this System.Collections.Generic.IEnumerable<T> source, Func<T,bool> predicate) => source;
    }
    static class Predicates {''')
                elif problem == 'predicate_collision':
                    text = text.replace('static class Predicates {', '''
    static class Predicates {
        public static bool Present(this string value) => true;''')
                elif problem == 'cli_predicate_collision':
                    data['System.Object'][22].append('Present')
                    data['System.Object'][26]['Present'] = ['System.Linq']
                else:
                    text = text.replace('using System.Linq;', 'using System.Linq;\nusing static System.Math;')
                file.write_text(text)
                file.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(file), 2)

class ClosedCliCollectionCastTests(unittest.TestCase):
    def test_closed_generic_ancestry_must_be_complete_and_nonquery(self):
        fixture = ROOT / 'tests/binding/extension_closed_cli_collection_cast_action.cs.fixture'
        source = fixture.read_text().replace('// call:each','// skip')
        metadata = json.loads(fixture.with_name('extension_closed_cli_collection_cast_action.json').read_text())
        for problem in ('missing', 'count', 'unknown_slot', 'queryable', 'source_cast'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'guard.cs.fixture'
                data = json.loads(json.dumps(metadata))
                text = source
                collection = data['System.Text.RegularExpressions.MatchCollection']
                if problem == 'missing':
                    collection[:] = collection[:38]
                elif problem == 'count':
                    collection[38]['ConcreteInterfaces'].pop()
                elif problem == 'unknown_slot':
                    collection[38]['ConcreteInterfaces'][0] = (
                        'external::System.Collections.Generic.IEnumerable' + chr(96) + '1<external::Missing>')
                elif problem == 'queryable':
                    collection[38]['ConcreteInterfaces'][0] = (
                        'external::System.Linq.IQueryable' + chr(96) +
                        '1<external::System.Text.RegularExpressions.Match>')
                else:
                    text = text.replace('static class Walkers {', '''
    class AlternateSequence {
        public void Each(Action<Match> action) {}
    }
    static class Alternative {
        public static AlternateSequence Cast<T>(this MatchCollection source) => new AlternateSequence(); // target:cast
    }
    static class Walkers {''')
                    text = text.replace('// skip', '// call:cast')
                file.write_text(text)
                file.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(file), 1)

class NominalCallbackArgumentTests(unittest.TestCase):
    def test_method_group_or_conversion_uncertainty_abstains(self):
        fixture = ROOT / 'tests/binding/extension_external_nominal_callback_argument.cs.fixture'
        source = fixture.read_text().replace('// call:each','// skip')
        metadata = json.loads(fixture.with_name('extension_external_nominal_callback_argument.json').read_text())
        for problem in ('missing_group','competing_group','base','external_extension','source_extension'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'guard.cs.fixture'
                data = json.loads(json.dumps(metadata))
                text = source
                if problem == 'missing_group':
                    data['System.IO.MemoryStream'][11].pop('WriteTo')
                elif problem == 'competing_group':
                    data['System.IO.MemoryStream'][11]['WriteTo'][1].append(['object'])
                elif problem == 'base':
                    data['System.IO.MemoryStream'][1][0] = 'Unknown.Stream'
                elif problem == 'external_extension':
                    data['System.Object'][22].append('WriteTo')
                    data['System.Object'][26]['WriteTo'] = ['System.IO']
                else:
                    text = text.replace('static class Walkers {', '''
    static class Alternative {
        public static void WriteTo(this object receiver, Stream target) {}
    }
    static class Walkers {''')
                file.write_text(text)
                file.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(file), 1)

class SelectedSourceArrayResultTests(unittest.TestCase):
    def test_unknown_or_different_producer_and_consumer_abstain(self):
        fixture = ROOT / 'tests/binding/extension_selected_source_array_result.cs.fixture'
        source = fixture.read_text()
        metadata = json.loads(fixture.with_name('extension_selected_source_array_result.json').read_text())
        for problem in ('nonarray_return','different_element','instance_producer',
                        'cli_consumer','concrete_overload','array_metadata'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'guard.cs.fixture'
                data = json.loads(json.dumps(metadata))
                text = source
                if problem in ('nonarray_return','different_element','instance_producer'):
                    text = text.replace('// call:each','// skip').replace('.HasRows(); // call:has','.HasRows(); // skip',1)
                    if problem == 'nonarray_return':
                        text = text.replace('static class Producers {', '''
    static class Producers {
        public static object RowsFor(this DataTable table, int query) => null;''')
                    elif problem == 'different_element':
                        text = text.replace('static class Producers {', '''
    static class Producers {
        public static int[] RowsFor(this DataTable table, int query) => null;''')
                    else:
                        text = text.replace('public DataTable Table { get; set; }','public ProducerOwner Table { get; set; }')
                        text = text.replace('static class Producers {','''
    public class ProducerOwner {
        public DataRow[] RowsFor(string query) => new DataRow[0]; // target:instance
    }
    static class Producers {''')
                        text = text.replace('RowsFor(this DataTable table, string query) => table.Select(query)',
                                            'RowsFor(this ProducerOwner table, string query) => new DataRow[0]')
                        text = text.replace('// call:producer','// call:instance')
                elif problem == 'cli_consumer':
                    data['System.Object'][22].append('Each')
                    data['System.Object'][26]['Each'] = ['System']
                    text = text.replace('// call:each','// skip')
                elif problem == 'concrete_overload':
                    text = text.replace('static class Consumers {', '''
    static class Consumers {
        public static bool HasRows(this object value) => false;''')
                    text = text.replace('// call:has','// skip')
                else:
                    data.pop('System.Array')
                    text = text.replace('// call:each','// skip').replace('// call:has','// skip')
                file.write_text(text)
                file.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(file), 5)


if __name__ == '__main__':
    unittest.main()
