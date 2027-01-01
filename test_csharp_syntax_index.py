import ast
import codecs
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from csharp_syntax_index import build_index
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import FileSyntaxCache, analyze, parse_source
from query_index import Index


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class SyntaxIndexTests(unittest.TestCase):
    def test_indexer_concat_boxed_optional_extension_requires_exact_scope_and_string_operands(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/source_indexer_boxed_optional_extension_concat.cs.fixture'
        source = original.read_text().replace('// call:mark', '// skip').replace('// read:grid,stringkey', '// read:grid')
        metadata = json.loads(original.with_name('source_indexer_boxed_optional_extension_concat.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    source.replace('string separator = null', 'string separator'),
                    source.replace('public static string Stamp', 'public static object Stamp'),
                    source.replace('public DateTime Date', 'public object Date'),
                    source.replace('public string OTA', 'public int OTA'),
                    source.replace('int row = 1', 'long row = 1'),
                    source.replace('room.Date.Stamp()+room.OTA+"Set"', 'room.Date.Stamp()+room.OTA'),
                    source.replace('public static string Stamp(this object value, string separator = null) => separator;', 'public static string Stamp(this object value, string separator = null) => separator;\n        public static string Stamp(this DateTime value) => "";')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 2)
            case.write_text(source)
            metadata['System.Object'][22] = ['Stamp']
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)
            metadata['System.Object'][22] = []
            metadata['System.DateTime'][2] = ['Stamp']
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)

    def test_datetime_format_argument_requires_exact_source_getter_and_complete_cli_group(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/source_datetime_format_string_argument.cs.fixture'
        source = original.read_text().replace('// call:text', '// read:viewer')
        metadata = json.loads(original.with_name('source_datetime_format_string_argument.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(json.dumps(metadata))
            for variant in (
                    source.replace('public DateTime When', 'public DateTime? When'),
                    source.replace('public DateTime When', 'public dynamic When'),
                    source.replace('ToString("yyyyMMdd")', 'ToString("yyyyMMdd"u8)').replace(
                        'ToString(@"hhmm")', 'ToString("hhmm"u8)'),
                    source.replace('ToString("yyyyMMdd")', 'ToString(format: "yyyyMMdd")').replace(
                        'ToString(@"hhmm")', 'ToString(format: @"hhmm")')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 3)
            case.write_text(source)
            for name, slot, changed in (
                    ('System.DateTime', 11, {}),
                    ('System.DateTime', 11, {'ToString': ['string', [[], ['string']]]}),
                    ('System.DateTime', 11, {'ToString': ['string', [[], ['string'], ['string'], ['string', '@external::System.IFormatProvider']]]}),
                    ('System.DateTime', 0, 'class'),
                    ('System.ValueType', 1, ['Other']),
                    ('System.IFormatProvider', 0, 'class')):
                old = metadata[name][slot]
                metadata[name][slot] = changed
                case.with_name('negative.json').write_text(json.dumps(metadata))
                self.assertEqual(run_case(case), 3)
                metadata[name][slot] = old

    def test_hashset_contains_nested_scalar_requires_exact_var_signature_and_getter(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/hashset_contains_nested_scalar_argument.cs.fixture'
        source = original.read_text().replace('// call:visible', '// skip')
        metadata = json.loads(original.with_name('hashset_contains_nested_scalar_argument.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    source.replace('HashSet<Type>', 'HashSet<object>'),
                    source.replace('cell.DeclaringType', 'cell.Name'),
                    source.replace('cachedTypes.Contains(cell.DeclaringType)', 'cachedTypes.Unknown(cell.DeclaringType)'),
                    source.replace('cachedTypes.Contains(cell.DeclaringType)', 'cachedTypes.Contains(value: cell.DeclaringType)'),
                    source.replace('public const string Camera', 'public static dynamic Camera'),
                    source.replace('namespace N {', 'namespace N { class HashSet<T> { public bool Contains(T value) => true; }')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)
            case.write_text(source)
            for key, slot, value in (
                    ('System.Collections.Generic.HashSet' + chr(96) + '1', 25, {}),
                    ('System.Collections.Generic.HashSet' + chr(96) + '1', 25, {'Contains': False}),
                    ('System.Reflection.MemberInfo', 24, {})):
                saved = metadata[key][slot]
                metadata[key][slot] = value
                companion.write_text(json.dumps(metadata))
                self.assertEqual(run_case(case), 1)
                metadata[key][slot] = saved

    def test_nested_cli_foreach_needs_getter_pattern_and_exact_open_constraint(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/python-binding/nested_cli_foreach_open_constraint.cs.fixture'
        self.assertEqual(run_case(original), 1)
        source = original.read_text().replace('// call:find', '// skip')
        metadata = json.loads(original.with_name('nested_cli_foreach_open_constraint.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(json.dumps(metadata))
            case.write_text(source.replace('foreach(var child', 'foreach(object child'))
            self.assertEqual(run_case(case), 1)
            case.write_text(source)
            for declaring, slot in (('Vendor.Node', 24), ('Vendor.NodeCollection', 51),
                                    ('System.Object', 22)):
                old = metadata[declaring][slot]
                metadata[declaring][slot] = {} if slot != 22 else None
                case.with_name('negative.json').write_text(json.dumps(metadata))
                self.assertEqual(run_case(case), 1)
                metadata[declaring][slot] = old
            metadata['Vendor.Node'][2].append('Find')
            case.with_name('negative.json').write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 1)
            metadata['Vendor.Node'][2].remove('Find')
            case.with_name('negative.json').write_text(json.dumps(metadata))
            for constraint in ('Other', 'class'):
                case.write_text(source.replace('public static T Find<T>(this Node parent) where T : Node { // target:find',
                    'public static T Find<T>(this Node parent) where T : Node => null; // target:find\n'
                    '        public static T Run<T>(Node parent) where T : ' + constraint + ' {'))
                self.assertEqual(run_case(case), 1)

    def test_scoped_clr_ref_requires_exact_mutable_local_and_metadata(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/scoped_clr_ref_extension.cs.fixture'
        source = original.read_text().replace('// call:stream', '// skip').replace('// call:memory', '// skip')
        metadata = json.loads(original.with_name('scoped_clr_ref_extension.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(json.dumps(metadata))
            for variant in (
                    source.replace('Stream stream = null;', 'var stream = new MemoryStream();')
                          .replace('MemoryStream memory = null;', 'var memory = new MemoryStream();'),
                    source.replace('Stream stream = null;', 'Stream stream;')
                          .replace('MemoryStream memory = null;', 'MemoryStream memory;'),
                    source.replace('Stream stream = null;', 'using Stream stream = null;')
                          .replace('MemoryStream memory = null;', 'using MemoryStream memory = null;'),
                    source.replace('Stream stream = null;', 'Stream stream = null, sibling = null;')
                          .replace('MemoryStream memory = null;', 'MemoryStream memory = null, sibling2 = null;')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 2)
            case.write_text(source)
            del metadata['System.IO.Stream']
            del metadata['System.IO.MemoryStream']
            case.with_name('negative.json').write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)

    def test_using_source_factory_result_requires_exact_dictionary_and_list_metadata(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/using_source_factory_nested_argument.cs.fixture'
        source = original.read_text().replace('// call:open', '// skip')
        metadata = json.loads(original.with_name('using_source_factory_nested_argument.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    source.replace('public List<object> Values', 'private List<object> Values'),
                    source.replace('Values[0]', 'Values["unknown"]'),
                    source.replace('combos["hotel"]', 'combos[10]'),
                    source.replace('public Record Create(object value = null, string name = null) => new Record();', 'public Record Create(object value = null, string name = null) => new Record();\n        public Record Create<T>(T value, string name) => new Record();').replace('// call:create','// skip')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 2)
            case.write_text(source)
            saved = metadata['System.Collections.Generic.List' + chr(96) + '1'][17]
            metadata['System.Collections.Generic.List' + chr(96) + '1'][17] = None
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)
            metadata['System.Collections.Generic.List' + chr(96) + '1'][17] = saved
            metadata['System.Collections.Generic.Dictionary' + chr(96) + '2'][9] = None
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)

    def test_source_internal_control_point_vector_requires_cli_signature_and_ancestry(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/source_internal_control_point_vector.cs.fixture'
        source = original.read_text().replace('// call:open', '// skip')
        metadata = json.loads(original.with_name('source_internal_control_point_vector.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    source.replace('internal bool Open', 'private bool Open'),
                    source.replace('Open(Control grid', 'Open(MouseEventArgs grid'),
                    source.replace('PointToScreen(arg.Location)', 'PointToScreen(arg.X)'),
                    source.replace('Control cell = item as Control', 'object cell = item'),
                    source.replace('class Grid : Panel {', 'class Grid : Panel { private Point PointToScreen(Point point) => point;')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)
            case.write_text(source)
            for key, slot, value in (
                    ('System.Windows.Forms.Control', 48, {}),
                    ('System.Windows.Forms.Control', 48, {'PointToScreen': [['@external::System.Drawing.Point',['@external::System.Drawing.Point']],['@external::System.Drawing.Point',['object']]]}),
                    ('System.Windows.Forms.MouseEventArgs', 24, {}),
                    ('System.Windows.Forms.Panel', 15, ['PointToScreen'])):
                saved = metadata[key][slot]
                metadata[key][slot] = value
                companion.write_text(json.dumps(metadata))
                self.assertEqual(run_case(case), 1)
                metadata[key][slot] = saved
            # The new internal-only vector must not regress an already
            # supported public source signature with an exact source formal.
            companion.write_text(json.dumps(metadata))
            case.write_text(original.read_text().replace('internal bool Open(Control grid', 'public bool Open(Grid grid'))
            self.assertEqual(run_case(case), 1)

    def test_implicit_interface_callback_requires_exact_source_parameter_indexer_and_key(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/implicit_interface_callback_indexer.cs.fixture'
        source = original.read_text().replace('// call:bind', '// skip')
        metadata = json.loads(original.with_name('implicit_interface_callback_indexer.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    source.replace('void Bind(Record record, Column column);', 'private void Bind(Record record, Column column) {}'),
                    source.replace('void Bind(Record record, Column column);', 'void Bind(Record record, object column);'),
                    source.replace('string columnName =', 'var columnName ='),
                    source.replace('string columnName =', 'dynamic columnName ='),
                    source.replace('entries.ForEach(entry =>', 'entries.ForEach(static entry =>'),
                    source.replace('Record record)', 'object record)'),
                    source.replace('public T this[string key]', 'public object this[string key]')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)
            case.write_text(source)
            metadata.pop('System.Collections.ObjectModel.KeyedCollection' + chr(96) + '2')
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 1)

    def test_negative_pattern_assignment_receiver_requires_exact_initialization_and_argument(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/negative_pattern_assignment_receiver.cs.fixture'
        source = original.read_text().replace('// call:bind', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(original.with_name('negative_pattern_assignment_receiver.json').read_text())
            for variant in (
                    source.replace('hotel = new Combo();', 'hotel = null;'),
                    source.replace('hotel = new Combo();', 'hotel = new Other();'),
                    source.replace('hotel = new Combo();', 'master.ReplaceEditor("ID",null); hotel = new Combo();'),
                    source.replace('if (!(master.GetEditor("ID") is Combo hotel))', 'if (!(master.GetEditor("ID") is Combo hotel) && true)'),
                    source.replace('            hotel.Bind', '            Label: hotel.Bind'),
                    source.replace('Catalog.Tables["hotel"]', 'unknown'),
                    source.replace('public void Bind(Table table)', 'public void Bind(object table)'),
                    source.replace('public Table this[string key]', 'public object this[string key]')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)

    def test_guarded_out_callback_requires_dominance_and_exact_list_ref_signature(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/captured_guard_out_list_ref.cs.fixture'
        source = original.read_text()
        skipped = source.replace('// call:create', '// skip').replace('// call:insert', '// skip')
        metadata = json.loads(original.with_name('captured_guard_out_list_ref.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    skipped.replace('out Table table', 'out var table'),
                    skipped.replace('if(!tables.TryGetValue("raw",out Table table))', 'if(false && !tables.TryGetValue("raw",out Table table))'),
                    skipped.replace('                return;', '                Console.WriteLine("no exit");'),
                    skipped.replace('Task.Run(() =>', 'Task.Run(static () =>')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 2)
            for variant in (
                    source.replace('List<Record> rows = new List<Record>()', 'List<object> rows = new List<object>()'),
                    source.replace('string message =', 'const string message ='),
                    source.replace('Insert(rows,ref message)', 'Insert(rows,message)'),
                    source.replace('public int Insert(IEnumerable<Record>', 'public int Insert(IEnumerable<object>')):
                case.write_text(variant.replace('// call:insert', '// skip'))
                self.assertEqual(run_case(case), 2)
            metadata['System.Collections.Generic.List' + chr(96) + '1'][7] = [None, []]
            companion.write_text(json.dumps(metadata))
            case.write_text(source.replace('// call:insert', '// skip'))
            self.assertEqual(run_case(case), 2)

    def test_explicit_loop_local_callback_requires_exact_scope_and_scalar_identity(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        source = (root / 'tests/binding/explicit_loop_local_lambda_argument.cs.fixture').read_text().replace('// call:read', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            for variant in (
                    source.replace('string filename =', 'var filename ='),
                    source.replace('string filename =', 'dynamic filename ='),
                    source.replace('Task.Run(() =>', 'Task.Run(static () =>'),
                    source.replace('reader.Read(filename)', 'reader.Read(unknown)'),
                    source.replace('public string Read(string text)', 'public string Read(object text)').replace('=> text;', '=> null;'),
                    source.replace('reader.Read(filename)', 'reader.Read(filename + "")')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)

    def test_internal_inherited_cli_argument_requires_exact_base_and_single_group(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/internal_inherited_cli_upcast_optional.cs.fixture'
        source = original.read_text().replace('// call:register', '// skip')
        metadata = json.loads(original.with_name('internal_inherited_cli_upcast_optional.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    source.replace('internal void Register', 'private void Register'),
                    source.replace('internal void Register', 'protected void Register'),
                    source.replace('bool first = false', 'bool first'),
                    source.replace('internal void Register(Stream', 'internal void Register<T>(Stream'),
                    source.replace('class Derived : Base {}', 'class Derived<T> : Base {}').replace('is Derived ', 'is Derived<int> '),
                    source.replace('internal void Register(Stream stream, bool first = false) {}', 'internal void Register(Stream stream, bool first = false) {}\n        internal void Register(FileStream stream, bool first = false) {}')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 2)
            case.write_text(source)
            metadata['System.IO.FileStream'][1] = ['System.Object']
            metadata['System.IO.MemoryStream'][1] = ['System.Object']
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)

    def test_captured_var_factory_requires_unique_static_exact_return_and_scope(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/captured_static_nominal_result.cs.fixture'
        source = original.read_text().replace('// call:apply', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(original.with_name('captured_static_nominal_result.json').read_text())
            for variant in (
                    source.replace('private static XDocument', 'private XDocument'),
                    source.replace('private static XDocument', 'private static object'),
                    source.replace('private static XDocument GetSettings()', 'private static XDocument GetSettings<T>()'),
                    source.replace('private static XDocument GetSettings()', 'private static XDocument GetSettings(int count = 0)'),
                    source.replace('private void Apply', 'private static XDocument GetSettings(int count) => null;\n        private void Apply'),
                    source.replace('Window[] windows)', 'Window[] windows, Func<XDocument> GetSettings)'),
                    source.replace('Save += () =>', 'Save += static () =>')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)

    def test_nested_local_lambda_capture_proves_outer_constructor_and_direct_local(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/lexical_outer_nested_lambda_capture.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('lexical_outer_nested_lambda_capture.json').read_text())
        skipped = source.replace('// call:read', '// skip').replace('// call:find', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    skipped.replace('void AddProperties', 'static void AddProperties'),
                    skipped.replace('new Property(() =>', 'new Property(static () =>').replace('}, text =>', '}, static text =>'),
                    source.replace('string path =', 'var path =').replace('// call:read', '// skip'),
                    source.replace('Type type =', 'var type =').replace('// call:find', '// skip'),
                    source.replace('Read(target,path)', 'Read(unknown,path)').replace('// call:read', '// skip'),
                    source.replace('Find(settings,type)', 'Find(settings,unknown)').replace('// call:find', '// skip')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 2)
            metadata['System.ComponentModel.CustomTypeDescriptor'][2] = ['Read','Find']
            companion.write_text(json.dumps(metadata))
            case.write_text(skipped)
            self.assertEqual(run_case(case), 2)

    def test_mixed_static_instance_external_identity_and_loop_typeof_require_proof(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/static_external_identity_overload.cs.fixture'
        source = original.read_text()
        metadata = original.with_name('static_external_identity_overload.json').read_text()
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(metadata)
            # The static method is not selected merely by excluding a
            # competing instance declaration. Its exact identity must win.
            blocked = source.split('        public object Run<T>')[0] + '    } }\n'
            blocked = blocked.replace('public static object Convert(Type type,', 'public static object Convert(object type,')
            blocked = blocked.replace('private void Convert(DataRow row, object obj, DataSet data)', 'private void Convert(Type row, DataRow obj, DataSet data)')
            case.write_text(blocked.replace('// call:convert', '// skip'))
            self.assertEqual(run_case(case), 1)
            # For loop operands, only the actual caller type slot and
            # dominated explicitly typed external values are accepted.
            for variant in (
                    source.replace('typeof(T)', 'typeof(Unknown)'),
                    source.replace('foreach(DataRow row', 'foreach(object row'),
                    source.replace('if(source is DataSet ds)', 'if(source is object ds)'),
                    source.replace('typeof(T),row,ds', 'typeof(T),row,Unknown')):
                case.write_text(variant.replace('); // call:convert\n                    }', '); // skip\n                    }'))
                self.assertEqual(run_case(case), 2)

    def test_using_resource_getter_vector_requires_direct_typed_parameter_and_readable_member(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/using_resource_source_getter_vector.cs.fixture'
        source = original.read_text().replace('// call:open', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(original.with_name('using_resource_source_getter_vector.json').read_text())
            for variant in (
                    source.replace('Room room', 'dynamic room'),
                    source.replace('public decimal Price', 'private decimal Price'),
                    source.replace('public decimal Price', 'public dynamic Price'),
                    source.replace('public decimal Price', 'public static decimal Price'),
                    source.replace('room.Price', 'room.Unknown'),
                    source.replace('Dialog f = new Dialog()', 'var f = new Dialog()')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 2)

    def test_event_lambda_static_scalar_requires_unshadowed_exact_source_type(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        source = (root / 'tests/binding/source_scalar_event_lambda.cs.fixture').read_text()
        source = source.replace('// call:update', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            for variant in (
                    source.replace('void Run()', 'void Run(object Keys)'),
                    source.replace('(s,e) =>', '(Keys,e) =>'),
                    source.replace('public const string Refresh = "R";', 'public static dynamic Refresh;'),
                    source.replace('public const string Refresh', 'private const string Refresh'),
                    source.replace('Keys.Refresh', 'Keys.Unknown'),
                    source.replace('(s,e) =>', 'static (s,e) =>')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 2)

    def test_source_this_external_zero_extension_requires_complete_scope_and_base(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/source_this_external_zero_extension.cs.fixture'
        source = original.read_text()
        skipped = source.replace('// call:paint', '// skip')
        metadata = json.loads(original.with_name('source_this_external_zero_extension.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            case.write_text(skipped.replace('public static void Paint(this Exception value) {}', 'public static void Paint<T>(this T value) {}'))
            self.assertEqual(run_case(case), 1)
            case.write_text(skipped)
            metadata['System.Object'][22] = ['Paint']
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 1)
            metadata['System.Object'][22] = []
            metadata['System.Exception'][2] = ['Paint']
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 1)

    def test_enum_initializer_bitwise_members_reject_unknown_and_forward_values(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/enum_initializer_bitwise_members.cs.fixture'
        source = original.read_text()
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.write_text(source.replace('All = Menu | Pan // read:menu,pan', 'All = Missing | Unknown // skip'))
            self.assertEqual(run_case(case), 1)
            case.write_text(source.replace('        Menu = 1, // target:menu\n        Pan = 2, // target:pan\n        All = Menu | Pan // read:menu,pan', '        All = Menu | Pan, // skip\n        Menu = 1, // target:menu\n        Pan = 2 // target:pan'))
            self.assertEqual(run_case(case), 1)
    def test_field_delegate_cast_member_requires_exact_object_operand_and_delegate(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/field_delegate_exact_cast_write.cs.fixture'
        source = original.read_text().replace('// write:text', '// skip').replace('// write:count', '// skip')
        metadata = json.loads(original.with_name('field_delegate_exact_cast_write.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            case.write_text(source.replace('e.TypedValue.Value', 'e.Unknown'))
            self.assertEqual(run_case(case), 2)
            case.write_text(source)
            metadata['System.Reflection.CustomAttributeTypedArgument'][4]['Value'] = 'string'
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)
            metadata['System.Reflection.CustomAttributeTypedArgument'][4]['Value'] = 'object'
            metadata['System.Collections.Generic.Dictionary' + chr(96) + '2'][10] = None
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)

    def test_static_field_positional_requires_exact_delegate_and_no_unknown_arguments(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/static_field_lambda_positional.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('static_field_lambda_positional.json').read_text())
        skipped = source.replace('// call:apply', '// skip').replace('// call:other', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            case.write_text(skipped.replace('static (form, band, name, e)', '(form, band, name, e)'))
            self.assertEqual(run_case(case), 2)
            case.write_text(skipped.replace('Apply(form, name, e.TypedValue.Value)', 'Apply(form, name, Unknown(e))').replace('Apply(form, name, e)', 'Apply(form, name, Unknown(e))'))
            self.assertEqual(run_case(case), 2)
            case.write_text(skipped)
            metadata['System.Collections.Generic.Dictionary' + chr(96) + '2'][10] = None
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)

    def test_source_enum_dictionary_scalar_operand_requires_exact_key_and_cli_slot(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/enum_dictionary_static_indexer_operand.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('enum_dictionary_static_indexer_operand.json').read_text())
        skipped = source.replace('// read:item', '// skip').replace('// write:item', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            case.write_text(skipped.replace('enum Header { First }', 'enum Header { First } enum Other { First }').replace('this[Header header]', 'this[Other header]'))
            self.assertEqual(run_case(case), 2)
            case.write_text(skipped)
            metadata['System.Collections.Generic.Dictionary' + chr(96) + '2'][9] = None
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)
    def test_exact_source_enum_zero_extension_requires_identity_and_visible_scope(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/source_enum_exact_extension.cs.fixture'
        source = original.read_text().replace('// call:warning', '// skip')
        meta = json.loads(original.with_name('source_enum_exact_extension.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(meta))
            for variant in (
                    source.replace('int Run(bool selected)', 'int Run(bool selected, object Warning)'),
                    source.replace('enum Warning { Indigo, Red }', 'enum Warning { Red }'),
                    source.replace('public static int Paint(this Warning value) => 1;', 'public static int Paint(this Warning value, int x) => 1;'),
                    source.replace('public static int Paint(this object value) => 0;', 'public static int Paint<T>(this T value) => 0;'),
                    source.replace('using System;', 'using System; using OtherScope;') +
                        '\nnamespace OtherScope { static class E { public static int Paint(this object v) => 0; } }'):
                case.write_text(variant)
                # Missing enum member independently invalidates only one call.
                if 'enum Warning { Red }' in variant:
                    variant = variant.replace(': Warning.Red\n                .Paint(); // skip',
                                              ': Warning.Red\n                .Paint(); // call:warning')
                    case.write_text(variant)
                self.assertEqual(run_case(case), 2)
            case.write_text(source)
            meta['System.Object'][22] = ['Paint']
            companion.write_text(json.dumps(meta))
            self.assertEqual(run_case(case), 2)
    def test_operator_parameter_calls_require_exact_receiver_slots_and_complete_group(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/operator_parameter_instance_calls.cs.fixture'
        source = original.read_text()
        print_skip = source.replace('// call:print', '// skip')
        bag_skip = source.replace('// call:bag', '// skip')
        stringify_skip = source.replace('// call:stringify', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            for variant in (
                    print_skip.replace('Builder.Print(s);', 'Builder.Print("literal");'),
                    print_skip.replace('public void Print(string', 'private void Print(string'),
                    print_skip.replace('public void Print(string value = "") {}',
                                       'public void Print(string value = "") {} public void Print(object value) {}'),
                    print_skip.replace('public void Print(string', 'public void Print(object'),
                    stringify_skip.replace('public new string ToString()', 'public override string ToString()'),
                    bag_skip.replace('public void Add(T child) {} // target:bag', 'public void Add(object child) {} // target:bag'),
                    bag_skip.replace('operator +(Bag<T> t, T child)', 'operator +(Bag<int> t, T child)'),
                    bag_skip.replace('t.Add(child); // skip', 'System.Action action = () => t.Add(child); // skip', 1)):
                case.write_text(variant)
                self.assertEqual(run_case(case), 5)

    def test_switch_section_ref_scalar_local_requires_same_case_mutability_and_exact_mode(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/switch_section_ref_scalar_local.cs.fixture'
        source = original.read_text().replace('// call:ref', '// skip')
        metadata = original.with_name('switch_section_ref_scalar_local.json').read_text()
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(metadata)
            for variant in (
                    source.replace('string result = "";','var result = "";'),
                    source.replace('string result = "";','const string result = "";'),
                    source.replace('string result = "";','string result;'),
                    source.replace('string result = "";','string result = ""; break; case "Other":'),
                    source.replace('ref string result,','out string result,'),
                    source.replace('foreach (DataRow row in tb.Rows)', 'foreach (DataRow result in tb.Rows)')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)

    def test_private_nested_own_nominal_return_requires_lexical_base_identity(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        fixture = root / 'tests/binding/nested_own_stream_result_argument.cs.fixture'
        self.assertEqual(run_case(fixture), 2)
        source = fixture.read_text().replace('// call:stream', '// skip').replace('// call:wrap', '')
        original = json.loads(fixture.with_name('nested_own_stream_result_argument.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / fixture.name
            companion = case.with_name('nested_own_stream_result_argument.json')
            values = dict(original)
            values.pop('System.IO.MemoryStream')
            companion.write_text(json.dumps(values))
            case.write_text(source)
            self.assertEqual(run_case(case), 1)
            companion.write_text(json.dumps(original))
            for variant in (
                    source.replace('Wrapper : MemoryStream', 'Wrapper : System.Exception'),
                    source.replace('private Stream Wrap(Stream value) => value;',
                                   'private Stream Wrap(Stream value) => value; private object Wrap(Wrapper value) => value;'),
                    source.replace('private sealed class Wrapper : MemoryStream { }',
                                   'private sealed class Wrapper : MemoryStream { public static implicit operator int(Wrapper value) => 0; }')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)

    def test_nominal_source_argument_fallback_requires_exact_complete_return_and_capture(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/exact_nominal_argument_source_result.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('exact_nominal_argument_source_result.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            getter_skip = source.replace(': Receive( // call:stream', ': Receive( // skip')
            wrap_skip = source.replace('return Receive( // call:stream', 'return Receive( // skip')
            capture_skip = source.replace('// call:row', '// skip')
            uri_skip = source.replace('// call:uri', '// skip')
            for variant in (
                    getter_skip.replace('internal Stream ClientStream', 'private Stream ClientStream'),
                    wrap_skip.replace('private Stream Wrap(Stream item)', 'private object Wrap(Stream item)'),
                    wrap_skip.replace('private Stream Wrap(Stream item) => item;', 'private Stream Wrap(Stream item) => item; private Stream Wrap<T>(T item) => null;').replace('// call:wrap',''),
                    capture_skip.replace('DataRow sale =', 'var sale ='),
                    capture_skip.replace('rows.Visit(element =>', 'rows.Visit(static element =>'),
                    source.replace('// call:uri', '// call:obj').replace('class DerivedClient : HttpClient {}', 'class DerivedClient : HttpClient { public new object BaseAddress {get;} }')):
                case.write_text(variant)
                self.assertGreaterEqual(run_case(case), 5)
            metadata['System.Net.Http.HttpClient'][4] = {}
            companion.write_text(json.dumps(metadata))
            case.write_text(uri_skip)
            self.assertGreaterEqual(run_case(case), 5)

    def test_captured_for_tuple_key_requires_lexical_int_and_native_string_result(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/captured_loop_tuple_indexer_write.cs.fixture'
        source = original.read_text().replace(
            'locations[(row["ID"] + i.ToString(),column.Key)] = (total,column.Value)); // write:writekey',
            'locations[(row["ID"] + i.ToString(),column.Key)] = (total,column.Value)); // skip')
        metadata = json.loads(original.with_name('captured_loop_tuple_indexer_write.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    source.replace('for (int i =', 'for (var i ='),
                    source.replace('for (int i =', 'for (long i ='),
                    source.replace('i.ToString()', 'i.ToString("X")'),
                    source.replace('Columns.Visit(column => // call:visit\n                        locations',
                                   'Columns.Visit(static column => // call:visit\n                        locations')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 4)
            metadata['System.Int32'][11] = {}
            companion.write_text(json.dumps(metadata))
            case.write_text(source)
            self.assertEqual(run_case(case), 4)

    def test_indexer_extension_result_requires_exact_signature_and_cli_scope(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/static_source_indexer_extension_result.cs.fixture'
        source = original.read_text().replace('// read:long,tables', '// read:tables').replace('// call:unpack', '')
        metadata = json.loads(original.with_name('static_source_indexer_extension_result.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    source.replace('public static long Unpack(this long value)', 'public static object Unpack(this long value)'),
                    source.replace('public static long Unpack(this long value)', 'public static long Unpack(this long value, int x = 0)'),
                    source.replace('public static long Unpack(this long value)', 'public static long Unpack(this object value)'),
                    source.replace('public static long Unpack(this long value) => value;',
                        'public static long Unpack(this long value) => value; public static long Unpack<T>(this T x) => 0;')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)
            case.write_text(source)
            metadata['System.Object'][22] = ['Unpack']
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 1)
            metadata['System.Object'][22] = []
            metadata['System.Int64'][2].append('Unpack')
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 1)

    def test_constructor_initializer_nominal_null_and_type_require_exact_conversion(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/constructor_initializer_nominal_null_type.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('constructor_initializer_nominal_null_type.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            engine_skip = source.replace('// call:engine', '// skip')
            type_skip = source.replace('// call:type', '// skip')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    engine_skip.replace('private Engine(Table table, object value, string name, DataRow row) {}',
                        'private Engine(Table table, object value, string name, DataRow row) {} private Engine(Table table, object value, string name, object row) {}'),
                    engine_skip.replace('private Engine(Table table, object value, string name, DataRow row)',
                        'private Engine(object table, object value, string name, DataRow row)'),
                    type_skip.replace('class Item {}', 'class Item : MissingBase {}'),
                    type_skip.replace('item.GetType()', 'item.GetType(1)')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 2)
            case.write_text(engine_skip)
            metadata['System.Data.DataRow'][0] = 'struct'
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)
            metadata['System.Data.DataRow'][0] = 'class'
            metadata['System.Object'][11] = {}
            case.write_text(type_skip)
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)

    def test_unqualified_method_group_roles_exclude_real_local_and_opaque_delegate_shadows(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/unqualified_method_group_role_shadow.cs.fixture'
        source = original.read_text()
        metadata = original.with_name('unqualified_method_group_role_shadow.json').read_text()
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(metadata)
            load_skip = source.replace('// call:load', '// skip')
            status_skip = source.replace('// call:status', '// skip')
            for variant in (
                    status_skip.replace('new UpdateString(UpdateStatus)', 'new Unknown(UpdateStatus)'),
                    status_skip.replace('if(invoke) {', 'System.Action<string> UpdateStatus = s => {}; if(invoke) {'),
                    status_skip.replace('private void UpdateStatus(string text) {}', 'private void UpdateStatus(string text) {} private void UpdateStatus(object text) {}'),
                    load_skip.replace('Load(rows.Rows[0]);', 'System.Action<DataRow> Load = r => {}; Load(rows.Rows[0]);'),
                    load_skip.replace('private void Load(DataRow row)', 'private void Load(object row)'),
                    load_skip.replace('private void Load(DataRow row)', 'private void Load(DataRow row, int count = 0)')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 2)

    def test_field_source_dispatch_requires_declared_delegate_and_cli_identity(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/field_initializer_source_dispatch.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('field_initializer_source_dispatch.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    source.replace('static (form, _, file)', '(form, _, file)').replace('// call:filter', '// skip'),
                    source.replace('private void Filter(FileInfo file)', 'private void Filter(object file)').replace('// call:filter', '// skip'),
                    source.replace('private void Sort(int band) {}', 'private void Sort(int band) {} private void Sort(object band) {}').replace('// call:sort', '// skip'),
                    source.replace('private static Color Mix(', 'private Color Mix(').replace('// call:mix', '// skip'),
                    source.replace('private void Process(int band)', 'private void Process(object band)').replace('// call:process,convert', '// call:convert'),
                    source.replace('public static int IntValue(this object value)', 'public static int IntValue(this object value,int x=0)').replace('// call:process,convert', '// call:convert')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 5)
            case.write_text(source.replace('// call:mix', '// skip'))
            metadata['System.Drawing.SystemColors'][21].pop('Window')
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 5)
            metadata['System.Drawing.SystemColors'][21]['Window'] = '@external::System.Drawing.Color'
            metadata['System.Object'][22] = ['IntValue']
            companion.write_text(json.dumps(metadata))
            case.write_text(source.replace('// call:process,convert', '// call:convert'))
            self.assertEqual(run_case(case), 5)

    def test_internal_zero_access_requires_exact_derived_path_and_readable_chain(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/internal_inherited_zero_chain.cs.fixture'
        source = original.read_text()
        meta = original.with_name('internal_inherited_zero_chain.json').read_text()
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(meta)
            save_skip = source.replace('// call:save', '// skip')
            update_skip = source.replace('// call:update', '// skip')
            for variant in (
                    save_skip.replace('internal bool Save()', 'private bool Save()'),
                    save_skip.replace('internal bool Save()', 'protected bool Save()'),
                    save_skip.replace('internal bool Save()', 'internal bool Save(int count = 0)'),
                    save_skip.replace('internal bool Save() => true;', 'internal bool Save() => true; internal bool Save(int count = 0) => true;'),
                    save_skip.replace('class Editor : ControlRoot', 'class Editor : MissingBase'),
                    update_skip.replace('public Engine DDE', 'private Engine DDE'),
                    update_skip.replace('internal bool Update()', 'private bool Update()')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 3)
    def test_recursive_class_slot_requires_single_effective_self_bound_and_exact_public_signature(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/recursive_class_constraint_receiver.cs.fixture'
        source = original.read_text().replace('// call:after', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            for variant in (
                    source.replace('where T : Root<T>, new()', 'where T : class, new()'),
                    source.replace('where T : Root<T>, new()', 'where T : Root<T>, IExtra, new()').replace('namespace N {', 'namespace N { interface IExtra {}'),
                    source.replace('protected static T Make(bool flag)', 'protected static T Make<T>(bool flag)'),
                    source.replace('public virtual void After(bool', 'protected virtual void After(bool'),
                    source.replace('void After(bool', 'void After(object'),
                    source.replace('public virtual void After(bool loadedFromFile) {}',
                        'public virtual void After(bool loadedFromFile) {} public void After(object value) {}'),
                    source.replace('abstract class Root<T>', 'abstract class Root<T> : MissingBase')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)

    def test_closed_generic_source_own_method_requires_complete_fixed_identity(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/closed_source_generic_own_method.cs.fixture'
        source = original.read_text().replace('// call:contains', '// skip')
        metadata = json.loads(original.with_name('closed_source_generic_own_method.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for variant in (
                    source.replace('bool Contains(string name)', 'bool Contains(object name)'),
                    source.replace('bool Contains(string name)', 'bool Contains(string name, int optional = 1)'),
                    source.replace('bool Contains(string name)', 'bool Contains(T name)'),
                    source.replace('public bool Contains(string name)', 'private bool Contains(string name)'),
                    source.replace('bool Contains(string name) => true;', 'bool Contains(string name) => true;\n        public bool Contains(object name) => false;')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)
            case.write_text(source)
            metadata.pop('System.Collections.ObjectModel.KeyedCollection' + chr(96) + '2')
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 1)

    def test_switch_ref_fields_require_mutability_identity_and_scope(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/explicit_ref_field_switch.cs.fixture'
        source = original.read_text().replace('// call:dialog', '// skip')
        metadata = original.with_name('explicit_ref_field_switch.json').read_text()
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(metadata)
            for variant in (
                    source.replace('protected DateTime Start, End;', 'protected readonly DateTime Start, End;'),
                    source.replace('protected DateTime Start, End;', 'protected DateTime Start { get; set; } protected DateTime End;'),
                    source.replace('protected DateTime Start, End;', 'private DateTime Start, End;'),
                    source.replace('bool flag = false;', 'var flag = false;'),
                    source.replace('bool flag = false;', 'bool flag = false; break; case 1:'),
                    source.replace('void Run(int choice)', 'static void Run(int choice)'),
                    source.replace('ref DateTime end)', 'out DateTime end)'),
                    source.replace('ref DateTime end) {}', 'ref DateTime end) {}\n        public void ShowDialog(ref bool flag, ref DateTime start, ref object end) {}')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 1)

    def test_static_ref_type_positions_reject_opaque_shadows_and_competing_signatures(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/static_ref_type_position.cs.fixture'
        source = original.read_text()
        metadata = original.with_name('static_ref_type_position.json').read_text()
        native_skip = source.replace('// call:state', '// skip')
        parse_skip = source.replace('// call:parse', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(metadata)
            for variant in (
                    native_skip.replace('Native.State state = 0;', 'const Native.State state = 0;'),
                    native_skip.replace('Native.State state = 0;', 'Native.State state = 0; object Native = null;'),
                    native_skip.replace('ref State state, int unused)', 'out State state, int unused)'),
                    parse_skip.replace('HttpProxy client;', 'HttpProxy client; object HttpProxy = null;'),
                    parse_skip.replace('public static bool TryParse(string address, out HttpProxy result)',
                        'public static bool TryParse(object address, out HttpProxy result) {result=null;return false;}\n        public static bool TryParse(string address, out HttpProxy result)')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 3)

    def test_own_protected_capture_requires_closed_lexical_scope_and_unique_signature(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/own_protected_capture.cs.fixture'
        source = original.read_text()
        metadata = original.with_name('own_protected_capture.json').read_text()
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(metadata)
            room_skipped = source.replace('// call:array,room', '// call:array').replace('// call:room', '// skip')
            update_skipped = source.replace('// call:array,update', '// call:array').replace('// call:update', '// skip')
            for variant in (
                    room_skipped.replace('DateTime from = DateTime.Now;', 'var from = DateTime.Now;'),
                    room_skipped.replace('protected virtual int Room(DateTime',
                                         'protected virtual int Room(object a, object b, object c) => 0;\n        protected virtual int Room(DateTime'),
                    update_skipped.replace('void Next(Arg input)', 'void Next(ref Arg input)'),
                    update_skipped.replace('types.Visit(item => ((Parent)Activator.CreateInstance(item)).Update(input))',
                                           'types.Visit(static item => ((Parent)Activator.CreateInstance(item)).Update(input))').replace(
                        'Parallel.ForEach(types, item => {', 'Parallel.ForEach(types, static item => {', 1),
                    update_skipped.replace('Next(Arg input)', 'Next(Arg other)').replace(
                        'types.Visit(item => ((Parent)Activator.CreateInstance(item)).Update(input))',
                        'types.Visit(input => ((Parent)Activator.CreateInstance(input)).Update(input))').replace(
                        'Parallel.ForEach(types, item => {\n                var instance',
                        'Parallel.ForEach(types, input => {\n                var instance', 1),
                    update_skipped.replace('protected virtual int Update(Arg', 'protected virtual int Update(object')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 4)

    def test_captured_ref_arguments_reject_var_static_and_other_section(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/scoped_source_ref_loop_calls.cs.fixture'
        source = original.read_text().replace('// call:list', '// skip')
        metadata = original.with_name('scoped_source_ref_loop_calls.json').read_text()
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            case.with_name('negative.json').write_text(metadata)
            for variant in (
                    source.replace('Result Result = new Result();', 'var Result = new Result();'),
                    source.replace('Task.Run(() =>', 'Task.Run(static () =>'),
                    source.replace('Task.Run(() =>', 'break; case 2: Task.Run(() =>'),
                    source.replace('void Run(int kind)', 'void Run(int kind, ref Result Result)').replace(
                                   '                    Result Result = new Result();', ''),
                    source.replace('List<string> texts = new List<string>();', 'var texts = new List<string>();')):
                case.write_text(variant)
                self.assertEqual(run_case(case), 3)

    def test_exact_base_override_chain_rejects_opaque_or_nonoverride_groups(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/exact_base_override_chain.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('exact_base_override_chain.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            # A different (nonidentity) overload on a nearer base may
            # leave a deeper exact signature applicable; do not guess.
            case.write_text(source.replace('protected override void Click(string value) {}',
                'protected override void Click(string value) {}\n        protected void Click(object value) {}').replace(
                    '// call:click', '// skip'))
            self.assertEqual(run_case(case), 2)
            case.write_text(source.replace('protected override void Click(string value) {}',
                'protected new virtual void Click(string value) {}').replace('// call:click', '// skip'))
            self.assertEqual(run_case(case), 2)
            metadata['System.Exception'][2] = ['Click']
            companion.write_text(json.dumps(metadata))
            case.write_text(source.replace('// call:click', '// skip'))
            self.assertEqual(run_case(case), 2)
    def test_constructed_cli_qualifier_requires_complete_member_and_nested_inventory(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/static_qualifier_constructed_cli_base.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('static_qualifier_constructed_cli_base.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            case.write_text(source.replace('// call:image', '// skip').replace('// call:bytes', '// skip'))
            definition = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
            for typename, slot, value in (
                    (definition, 2, ['Images']), (definition, 15, ['Images']),
                    ('System.Object', 2, ['Images']), ('System.Object', 15, ['Images']),
                    (definition, 15, None), (definition, 1, ['Opaque.Base'])):
                variant = json.loads(json.dumps(metadata))
                variant[typename][slot] = value
                companion.write_text(json.dumps(variant))
                # A malformed metadata nested-name table is a direct helper
                # test; fixture loader requires iterable slots.
                if value is None:
                    continue
                self.assertEqual(run_case(case), 2)
            bindings = ReceiverBindings(['N.Layout', 'N.Images'], external_types={
                definition: ('class', ('System.Object',), frozenset(), '', {}, {}, (),
                             (None, ()), {}, None, None, {}, frozenset(), None, False, None),
                'System.Object': ('class', (), frozenset(), '')})
            ref = ('N.Layout', 'external::' + definition + '<#string,global::N.Layout>')
            self.assertFalse(bindings.constructed_cli_base_qualifier_safe(ref, 'Images'))

    def test_constructor_initializer_intrinsics_require_metadata_and_unambiguous_null(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/constructor_initializer_exact_intrinsics.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('constructor_initializer_exact_intrinsics.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            case.write_text(source.replace('        private Child(string host) // target:host',
                '        private Child(object other) : this("", 10) {}\n'
                '        private Child(string host) // target:host').replace('// call:host', '// skip'))
            self.assertEqual(run_case(case), 5)
            case.write_text(source.replace('protected Parent(', 'private Parent(').replace('// call:base', '// read:enum'))
            self.assertEqual(run_case(case), 5)
            metadata['System.Array'][4] = {}
            metadata['System.String'][21] = {}
            companion.write_text(json.dumps(metadata))
            case.write_text(source.replace('// call:bytes', '// skip').replace('// call:all', '// skip'))
            self.assertEqual(run_case(case), 5)

    def test_static_type_position_qualifier_rejects_value_and_opaque_type_roles(self):
        from csharp_receiver_binding import static_type_position_only_shadow
        cases = [
            ('void Run() { Model.Flag = true; Model other = new Model(); }', True),
            ('void Run() { Model.Flag = true; Model other = default; }', True),
            ('void Run(Other Model) { Model.Flag = true; }', False),
            ('void Run() { Model.Flag = true; var other = Model; }', False),
            ('void Run() { Model.Flag = true; System.Action<Other> a = Model => Model.Flag = true; }', False),
            ('void Run() { Model.Flag = true; var other = new Other(); }', False),
        ]
        bindings = ReceiverBindings(['N.Caller', 'N.Model', 'N.Other'])
        bindings.classes.update(('N.Caller', 'N.Model', 'N.Other'))
        for body, expected in cases:
            with self.subTest(body=body):
                raw = ('class Caller { ' + body + ' }').encode()
                codec, tree = parse_source(raw)
                method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
                stack = [method]
                while stack:
                    current = stack.pop()
                    if current.type == 'member_access_expression':
                        node = current.child_by_field_name('expression')
                        break
                    stack.extend(reversed(current.named_children))
                self.assertEqual(static_type_position_only_shadow(method, node, 'Model', raw, codec, bindings,
                                                                'N.Caller', {}, ('N.Caller', 'global::N.Model')), expected)
                self.assertFalse(static_type_position_only_shadow(method, node, 'Model', raw, codec, bindings,
                                                                'N.Caller', {}, ('N.Caller', 'global::N.Other')))
    def test_enum_dictionary_local_indexer_requires_exact_key_and_cli_slot(self):
        import runpy
        base = Path(__file__).resolve().parent
        fixture = base / 'tests/binding/enum_dictionary_local_indexer.cs.fixture'
        metadata_path = fixture.with_name('enum_dictionary_local_indexer.json')
        run_case = runpy.run_path(str(base / 'tools' / 'test-binding-cases.py'))['run_case']
        source = fixture.read_text(encoding='utf-8')
        skipped = source.replace('// read:name', '// skip').replace('// read:label', '// skip').replace('// read:other', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / fixture.name
            info = case.with_name(metadata_path.name)
            metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(skipped.replace('Code code', 'Mode code'), encoding='utf-8')
            self.assertEqual(run_case(case), 3)
            case.write_text(skipped.replace('Code code', 'object code'), encoding='utf-8')
            self.assertEqual(run_case(case), 3)
            case.write_text(skipped, encoding='utf-8')
            metadata['System.Collections.Generic.Dictionary' + chr(96) + '2'][9] = None
            info.write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(run_case(case), 3)

    def test_source_explicit_vector_local_rejects_rank_and_noninteger_key(self):
        import runpy
        base = Path(__file__).resolve().parent
        fixture = base / 'tests/binding/source_explicit_array_local_read.cs.fixture'
        source = fixture.read_text(encoding='utf-8').replace('// read:name', '// skip').replace('// read:other', '// skip')
        run_case = runpy.run_path(str(base / 'tools' / 'test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / fixture.name
            for bad in (source.replace('new Entry[size]', 'new Entry[size, size]').replace(
                            'new Other[size]', 'new Other[size, size]'),
                        source.replace('entries[i]', 'entries["x"]').replace('values[0]', 'values[1.5]'),
                        source.replace('new Entry[size]', 'new Entry[size][]').replace(
                            'new Other[size]', 'new Other[size][]')):
                case.write_text(bad, encoding='utf-8')
                self.assertEqual(run_case(case), 2)

    def test_initial_query_source_member_excludes_later_and_nested_scopes(self):
        import runpy
        base = Path(__file__).resolve().parent
        fixture = base / 'tests/binding/initial_query_source_members.cs.fixture'
        source = fixture.read_text(encoding='utf-8').replace('// read:grid,data,rows', '// skip')
        run_case = runpy.run_path(str(base / 'tools' / 'test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / fixture.name
            for bad in (source.replace('from int row in Grid.Data.Rows // skip', 'from int x in new[] { 1 } from int row in Grid.Data.Rows // skip'),
                        source.replace('from int row in Grid.Data.Rows // skip', 'from int row in new[] { 1 } where Grid.Data.Rows.Length > 0 // skip'),
                        source.replace('public int Run() {', 'public int Run(Container Grid) {')):
                case.write_text(bad, encoding='utf-8')
                self.assertEqual(run_case(case), 2)

    def test_external_generic_nested_absence_requires_complete_base_slots_and_inventory(self):
        base = Path(__file__).resolve().parent
        metadata = json.loads((base / 'tests/binding/lexical_nested_type_generic_cli_base.json').read_text())
        types = {name: tuple(info) for name, info in metadata.items()}
        bindings = ReceiverBindings(['N.Outer'], external_types=types)
        reference = ('N.Outer', 'external::System.ComponentModel.BindingList' + chr(96) + '1<global::N.Outer>')
        self.assertTrue(bindings.external_nested_type_absent(reference, 'Descriptor'))
        self.assertFalse(bindings.external_nested_type_absent(
            ('N.Outer', 'external::System.ComponentModel.BindingList' + chr(96) + '1<global::N.Outer,#int>'), 'Descriptor'))
        parent = 'System.Collections.ObjectModel.Collection' + chr(96) + '1'
        original = types[parent]
        types[parent] = original[:15] + (['Descriptor'],) + original[16:]
        self.assertFalse(bindings.external_nested_type_absent(reference, 'Descriptor'))
        types[parent] = original[:15]
        self.assertFalse(bindings.external_nested_type_absent(reference, 'Descriptor'))
        types[parent] = original
        child = 'System.ComponentModel.BindingList' + chr(96) + '1'
        original = types[child]
        types[child] = original[:7] + ((None, ()),) + original[8:]
        self.assertFalse(bindings.external_nested_type_absent(reference, 'Descriptor'))
        types[child] = original[:7] + (((parent, (1,)), ()),) + original[8:]
        self.assertFalse(bindings.external_nested_type_absent(reference, 'Descriptor'))

    def test_source_delegate_value_read_requires_exact_declared_type_and_scope(self):
        bindings = ReceiverBindings(['N.Factory', 'N.Factory+Refresh', 'N.Factory+Private', 'N.Other'])
        bindings.add_type('N.Factory+Refresh', 'delegate', None, None, {'public'})
        bindings.add_type('N.Factory+Private', 'delegate', None, None, {'private'})
        bindings.add_type('N.Other', 'class', None, None)
        self.assertTrue(bindings.declared_source_delegate_value('@global::N.Factory.Refresh', 'N.Other'))
        self.assertFalse(bindings.declared_source_delegate_value('@global::N.Factory.Private', 'N.Other'))
        self.assertTrue(bindings.declared_source_delegate_value('@global::N.Factory.Private', 'N.Factory'))
        self.assertFalse(bindings.declared_source_delegate_value('@global::N.Other', 'N.Factory'))
        self.assertFalse(bindings.declared_source_delegate_value('@global::N.Factory.Absent', 'N.Factory'))
        self.assertFalse(bindings.declared_source_delegate_value('@global::N.Factory.Refresh[]', 'N.Factory'))

    def test_scoped_select_after_source_pipeline_requires_complete_framework_and_no_source_extensions(self):
        import runpy
        base = Path(__file__).resolve().parent
        fixture = base / 'tests/binding/linq_source_pipeline_select_scope.cs.fixture'
        source = fixture.read_text(encoding='utf-8').replace('// read:name', '// skip')
        metadata_path = fixture.with_name('linq_source_pipeline_select_scope.json')
        run_case = runpy.run_path(str(base / 'tools' / 'test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / fixture.name
            info = case.with_name(metadata_path.name)
            metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source + '\nnamespace N { static class Rival { public static string Select<T>(this IEnumerable<T> rows, System.Func<T,string> selector) => ""; } }', encoding='utf-8')
            self.assertEqual(run_case(case), 5)
            case.write_text(source, encoding='utf-8')
            metadata['System.Linq.Enumerable'][31].pop('Select')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(run_case(case), 5)
    def test_source_delegate_conditional_invoke_requires_applicable_declared_signature(self):
        import runpy
        base = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(base / 'tools' / 'test-binding-cases.py'))['run_case']
        source = """namespace N {
            public delegate void Callback(object value, bool edit, bool option = false);
            class Reader {
                public Callback callback; // target:field
                void Run(object value, bool edit) {
                    callback?.Invoke(value, edit); // read:field
                }
            }
        }"""
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'delegate_guards.cs.fixture'
            for bad in (source.replace('value, edit);', 'value, "wrong");'),
                        source.replace('bool option = false', 'bool option'),
                        source.replace('value, edit);', 'value: value, edit: edit);')):
                case.write_text(bad, encoding='utf-8')
                self.assertEqual(run_case(case), 1)

    def test_direct_list_property_select_requires_complete_framework_and_no_source_extension(self):
        import runpy
        base = Path(__file__).resolve().parent
        fixture = base / 'tests/binding/closed_list_property_select_member.cs.fixture'
        metadata_path = fixture.with_name('closed_list_property_select_member.json')
        source = fixture.read_text(encoding='utf-8').replace('// read:label', '// skip')
        run_case = runpy.run_path(str(base / 'tools' / 'test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / fixture.name
            info = case.with_name(metadata_path.name)
            metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source + '\nnamespace N { static class Rival { public static string Select<T>(this IEnumerable<T> rows, System.Func<T,string> selector) => ""; } }', encoding='utf-8')
            self.assertEqual(run_case(case), 2)
            case.write_text(source, encoding='utf-8')
            metadata['System.Linq.Enumerable'][31].pop('Select')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(run_case(case), 2)

    def test_concrete_list_property_action_requires_exact_cli_instance_and_delegate(self):
        import runpy
        base = Path(__file__).resolve().parent
        fixture = base / 'tests/binding/closed_list_property_instance_action.cs.fixture'
        metadata_path = fixture.with_name('closed_list_property_instance_action.json')
        source = fixture.read_text(encoding='utf-8').replace('// write:label', '// skip').replace('// read:name,qty', '// skip')
        run_case = runpy.run_path(str(base / 'tools' / 'test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / fixture.name
            info = case.with_name(metadata_path.name)
            case.write_text(source, encoding='utf-8')
            name = 'System.Collections.Generic.List' + chr(96) + '1'
            for bad in ('slot', 'delegate', 'type_shadow'):
                metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
                if bad == 'slot':
                    metadata[name][39] = {}
                elif bad == 'delegate':
                    metadata.pop('System.Action' + chr(96) + '1')
                else:
                    # A class with an identically named non-CLR List must
                    # not receive this concrete CLR instance proof.
                    case.write_text(source + '\nnamespace N { class List<T> {} }', encoding='utf-8')
                info.write_text(json.dumps(metadata), encoding='utf-8')
                self.assertEqual(run_case(case), 3)

    def test_own_fieldlike_event_delegate_invoke_declines_unproved_values(self):
        import runpy
        base = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(base / 'tools' / 'test-binding-cases.py'))['run_case']
        fixture = base / 'tests/binding/own_fieldlike_event_delegate_invoke.json'
        metadata = json.loads(fixture.read_text(encoding='utf-8'))
        source = """using System.Drawing;
        namespace N {
            class C {
                public delegate void Callback(object sender, Rectangle rect); // target:invoke
                public event Callback Changed;
                void Run(Rectangle rect) {
                    Changed?.Invoke(this, rect); // call:invoke
                }
            }
        }"""
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'event_guards.cs.fixture'
            info = case.with_name('event_guards.json')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source, encoding='utf-8')
            self.assertEqual(run_case(case), 1)
            for rejected in (
                source.replace('this, rect', 'this, 1'),
                source.replace('this, rect', 'sender: this, rect: rect'),
                source.replace('public event Callback Changed;', 'public event Callback Changed { add {} remove {} }'),
                source.replace('void Run(Rectangle rect)', 'void Run(Rectangle rect, object Changed)'),
                source.replace('void Run(Rectangle rect)', 'static void Run(Rectangle rect)'),
                source.replace('void Run(Rectangle rect)', '} class Derived : C { void Run(Rectangle rect)'),
                source.replace('public event Callback Changed;', 'public event Callback Changed; public event Callback Changed;'),
            ):
                with self.subTest(rejected=rejected):
                    case.write_text(rejected.replace('// call:invoke', '// skip'), encoding='utf-8')
                    self.assertEqual(run_case(case), 1)
            ordinary = source.replace('public event Callback Changed;', 'public Callback Changed; // target:field')
            case.write_text(ordinary.replace('// call:invoke', '// read:field'), encoding='utf-8')
            self.assertEqual(run_case(case), 1)
            # A missing CLR declaration must not create a guessed signature.
            metadata.pop('System.Drawing.Rectangle')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source.replace('// call:invoke', '// skip'), encoding='utf-8')
            self.assertEqual(run_case(case), 1)

    def test_same_name_datetime_reads_require_exact_instance_signature_or_selected_extension(self):
        import runpy
        base = Path(__file__).resolve().parent
        fixture = base / 'tests/binding/same_name_external_nonzero_call_reads.cs.fixture'
        source = fixture.read_text(encoding='utf-8')
        metadata_path = fixture.with_name('same_name_external_nonzero_call_reads.json')
        run_case = runpy.run_path(str(base / 'tools' / 'test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / fixture.name
            info = case.with_name(metadata_path.name)
            metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
            info.write_text(json.dumps(metadata), encoding='utf-8')
            bad = source.replace('ToString("yyyyMMdd"); // read:date', 'ToString(3); // skip')
            case.write_text(bad, encoding='utf-8')
            self.assertEqual(run_case(case), 4)
            metadata['System.DateTime'][11].pop('ToString')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source.replace('ToString("yyyyMMdd"); // read:date', 'ToString("yyyyMMdd"); // skip'), encoding='utf-8')
            self.assertEqual(run_case(case), 4)
            info.write_text(metadata_path.read_text(encoding='utf-8'), encoding='utf-8')
            case.write_text(source.replace('return DateTime // read:date', 'return DateTime // skip').replace(
                '.Encode(1); // call:encode', '.Encode(1); // skip').replace('this object value', 'object value'), encoding='utf-8')
            self.assertEqual(run_case(case), 4)

    def test_same_name_enum_property_attribute_requires_exact_type_and_direct_argument(self):
        import runpy
        base = Path(__file__).resolve().parent
        fixture = base / 'tests/binding/same_name_enum_property_attribute.cs.fixture'
        source = fixture.read_text(encoding='utf-8')
        run_case = runpy.run_path(str(base / 'tools' / 'test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / fixture.name
            skipped = source.replace('// read:wide', '// skip').replace('// read:warm', '// skip')
            for bad in (skipped.replace('public Format Format', 'public string Format').replace('public Tone Tone', 'public string Tone'),
                        skipped.replace('Format.Wide', 'Format.Missing').replace('Tone.Warm', 'Tone.Missing'),
                        skipped.replace('DefaultValue(Format.Wide)', 'DefaultValue((Format.Wide))').replace('Flag(Tone.Warm)', 'Flag((Tone.Warm))'),
                        skipped.replace('using External;', 'using External; using Other;') +
                        '\nnamespace Other { enum Format { Wide } enum Tone { Warm } }'):
                case.write_text(bad, encoding='utf-8')
                self.assertEqual(run_case(case), 2)

    def test_exact_closed_nonpublic_access_requires_visibility_identity_and_modes(self):
        from csharp_scalar_binding import ScalarArguments, ScalarSignature
        from csharp_syntax_index import exact_closed_nonpublic_instance_access
        bindings = ReceiverBindings(['N.Model', 'N.Other', 'N.Record'])
        bindings.classes.update(('N.Model', 'N.Other', 'N.Record'))
        bindings.kinds.update({name: 'class' for name in bindings.classes})
        ref = ('N.Other', 'global::N.Model')
        info = {'supported': True, 'assembly_accessible': True}
        args = ScalarArguments(['string'], [None], [], ['out'])
        sig = ScalarSignature(['string'], ['value'], [False], modes=['out'])
        def check(arguments=args, signature=sig, receiver=ref, caller='N.Other',
                  metadata=info, declaring='N.Model'):
            return exact_closed_nonpublic_instance_access(arguments, signature, receiver, caller,
                                                         declaring, metadata, bindings)
        self.assertEqual(check(), 'assembly')
        self.assertEqual(check(metadata={'supported': True, 'lexical_private': True},
                               caller='N.Model+Nested'), 'private')
        self.assertIsNone(check(metadata={'supported': True, 'lexical_private': True}))
        self.assertIsNone(check(metadata={'supported': True}))  # protected/unknown
        protected = {'supported': True, 'lexical_protected_virtual': True}
        self.assertEqual(check(metadata=protected, caller='N.Model'), 'protected')
        self.assertIsNone(check(metadata=protected, caller='N.Model+Nested'))
        self.assertIsNone(check(metadata=protected, caller='N.Other'))
        self.assertIsNone(check(metadata=dict(info, override=True)))
        self.assertIsNone(check(metadata=dict(info, static=True)))
        self.assertIsNone(check(receiver=('N.Other', 'global::N.Other')))
        self.assertIsNone(check(arguments=None))
        self.assertIsNone(check(arguments=ScalarArguments(['string'], [None], [], ['ref'])))
        self.assertIsNone(check(arguments=ScalarArguments(['object'], [None], [], ['out'])))
        self.assertIsNone(check(arguments=ScalarArguments(['string'], ['value'], [], ['out'])))
        self.assertIsNone(check(signature=ScalarSignature(['string'], ['value'], [False], 1, ['out'])))
        self.assertIsNone(check(arguments=['@external::Unverified.Type'],
            signature=ScalarSignature(['@external::Unverified.Type'], ['value'], [False])))
        bindings.incomplete_type_bases.add('N.Model')
        self.assertIsNone(check())
    def test_lexical_pattern_and_return_out_guards_abstain_on_unproved_paths(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/lexical_pattern_and_return_out_guards.cs.fixture'), 9)

    def test_ordered_group_foreach_requires_exact_comparer_overload_and_slots(self):
        import runpy
        root = Path(__file__).resolve().parent
        fixture = root / 'tests/binding/linq_ordered_group_foreach_comparer.cs.fixture'
        source = fixture.read_text(encoding='utf-8').replace(
            'schema.OrderBy(item => item.Name, StringComparer.OrdinalIgnoreCase)) // read:name',
            'schema.OrderBy(item => item.Name, StringComparer.OrdinalIgnoreCase)) // skip')
        metadata_path = fixture.with_name('linq_ordered_group_foreach_comparer.json')
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / fixture.name
            info = case.with_name(metadata_path.name)
            case.write_text(source, encoding='utf-8')
            for bad in ('groupby', 'orderby', 'key', 'element', 'current'):
                metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
                if bad == 'groupby':
                    proofs = metadata['System.Linq.Enumerable'][32]['GroupBy']
                    metadata['System.Linq.Enumerable'][32]['GroupBy'] = [
                        row for row in proofs if not (row[0] == 2 and len(row[2]) == 3)]
                elif bad == 'orderby':
                    metadata['System.Linq.Enumerable'][34]['OrderBy'] = []
                elif bad == 'key':
                    metadata['System.Linq.IGrouping' + chr(96) + '2'][8]['Key'] = 1
                elif bad == 'element':
                    metadata['System.Linq.IGrouping' + chr(96) + '2'][7][1][0][1] = [0]
                else:
                    metadata['System.Collections.Generic.IEnumerator' + chr(96) + '1'][8]['Current'] = 1
                info.write_text(json.dumps(metadata), encoding='utf-8')
                with self.subTest(bad=bad):
                    self.assertEqual(run_case(case), 4)
            # A nonmatching foreach source identifier must not borrow an
            # unrelated enclosing group's element type.
            info.write_text(metadata_path.read_text(encoding='utf-8'), encoding='utf-8')
            case.write_text(source.replace('in schema.OrderBy', 'in unrelated.OrderBy'), encoding='utf-8')
            self.assertEqual(run_case(case), 4)

    def test_same_name_anonymous_projection_does_not_read_static_qualifier_or_shadow(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/same_name_field_anonymous_projection_guards.cs.fixture'), 2)

    def test_source_string_constant_contexts_abstain_on_unproved_qualifiers_and_nonconst_values(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/source_string_constant_context_guards.cs.fixture'), 11)

    def test_private_byte_vector_extension_requires_same_declaring_class(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/private_byte_vector_extension_same_owner.cs.fixture'
        metadata = json.loads(original.with_name('private_byte_vector_extension_same_owner.json').read_text())
        source = original.read_text()
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            # Same namespace is not enough to access another class's private extension.
            case.write_text(source.replace('        public static bool Read(object value)',
                '    }\n    static class Other {\n        public static bool Read(object value)').replace(
                    '// call:header', '// skip'))
            self.assertEqual(run_case(case), 4)
            # A potentially competing source extension is not silently ignored.
            case.write_text(source.replace('        public static bool Read(object value)',
                '        public static bool HasHeader(this byte[] value, int extra = 0) => false;\n'
                '        public static bool Read(object value)').replace('// call:header', '// skip'))
            self.assertEqual(run_case(case), 4)
            # Exact CLI absence is required, even for a known private declaration.
            metadata['System.Object'][22] = ['HasHeader']
            metadata['System.Object'][26] = {'HasHeader': None}
            companion.write_text(json.dumps(metadata))
            case.write_text(source.replace('// call:header', '// skip'))
            self.assertEqual(run_case(case), 4)

    def test_explicit_external_base_getter_requires_exact_class_chain(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/extension_explicit_external_base_getter.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('extension_explicit_external_base_getter.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            case.write_text(source.replace('// call:boxed', '// skip'))
            key = 'System.Data.DataColumn'
            for row in (['interface', [], ['DefaultValue'], '', {'DefaultValue': 'object'}],
                        ['class', ['Unresolved.Base'], [], ''],
                        ['class', ['System.ComponentModel.MarshalByValueComponent'], ['DefaultValue'], '', {}]):
                companion.write_text(json.dumps(dict(metadata, **{key: row})))
                self.assertEqual(run_case(case), 4)
            # Exact inherited getter on the metadata-proved class, rather than
            # silently assuming the getter belongs to the immediate class.
            metadata[key] = ['class', ['System.ComponentModel.MarshalByValueComponent'], [], '']
            metadata['System.ComponentModel.MarshalByValueComponent'] = [
                'class', ['System.Object'], ['DefaultValue'], '', {'DefaultValue': 'object'}]
            companion.write_text(json.dumps(metadata))
            case.write_text(source)
            self.assertEqual(run_case(case), 4)

    def test_dictionary_projection_copy_constructor_abstains_on_competitors(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/dictionary_projection_copy_constructor.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('dictionary_projection_copy_constructor.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            for invalid in (
                    source.replace('public Layout(Layout other)', 'public Layout(object value) {}\n        public Layout(Layout other)'),
                    source.replace('string title, int priority, bool required, int n = 0',
                                   'string title, int priority = 0, bool required = true, int n = 0'),
                    source.replace('public Layout(Layout other)', 'private Layout(Layout other)')):
                case.write_text(invalid.replace('// call:values,add', '// skip'))
                self.assertEqual(run_case(case), 1)
            # A competing CLI extension name blocks the proof only when its
            # exact namespace is visible. An unknown namespace also blocks.
            metadata['System.Object'][22] = ['Visit']
            metadata['System.Object'][26] = {'Visit': ['Demo']}
            companion.write_text(json.dumps(metadata))
            case.write_text(source.replace('// call:values,add', '// skip'))
            self.assertEqual(run_case(case), 1)
            metadata['System.Object'][26] = {'Visit': None}
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 1)
            metadata['System.Object'][26] = {'Visit': ['Hidden']}
            companion.write_text(json.dumps(metadata))
            case.write_text(source)
            self.assertEqual(run_case(case), 1)

    def test_captured_negative_guard_requires_lexical_dominance_and_no_shadow(self):
        cases = [
            ('if (!(input is Table table)) return; System.Func<string> f=()=>table.Name;', True),
            ('if (input is not Table table) throw new System.Exception(); System.Func<System.Func<string>> f=()=>()=>table.Name;', True),
            ('if (!(input is Table table)) return; System.Func<string> f=static ()=>table.Name;', False),
            ('if (!(input is Table table)) return; System.Func<Other,string> f=(Other table)=>table.Name;', False),
            ('if (!(input is Table table)) return; System.Func<string> f=()=>{ Other table=new Other(); return table.Name; };', False),
            ('if (!(input is Table table)) return; System.Func<System.Func<string>> f=()=>{ Other table=new Other(); return ()=>table.Name; };', False),
            ('{ if (!(input is Table table)) return; } System.Func<string> f=()=>table.Name;', False),
            ('if (input is Table table) { System.Func<string> f=()=>table.Name; }', False),
            ('if (input is not Table table || false) return; System.Func<string> f=()=>table.Name;', False),
            ('System.Func<string> f=()=>table.Name; if (!(input is Table table)) return;', False),
            ('if (!(input is Table table)) return; entry: System.Func<string> f=()=>table.Name;', False),
            ('if (!(input is Table table)) return; System.Func<string> f=delegate { return table.Name; };', False),
            ('if (!(input is Table table)) return; switch (input) { default: System.Func<string> f=()=>table.Name; break; }', False),
        ]
        for body, expected in cases:
            with self.subTest(body=body):
                raw = ('class Consumer { void Run(object input) {' + body + '} }').encode()
                codec, tree = parse_source(raw)
                pending = [tree.root_node]
                receiver = method = None
                while pending:
                    node = pending.pop()
                    if node.type == 'method_declaration':
                        method = node
                    if node.type == 'member_access_expression':
                        part = node.child_by_field_name('name')
                        if part and raw[part.start_byte:part.end_byte] == b'Name':
                            receiver = node.child_by_field_name('expression')
                    pending.extend(node.named_children)
                self.assertIsNotNone(receiver)
                result = ReceiverBindings([]).positive_pattern_kind(receiver, method, raw, codec)
                self.assertEqual(raw[result.start_byte:result.end_byte] if result else None,
                                 b'Table' if expected else None)

    def test_array_string_replace_scoped_framework_proof(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/python-binding/extension_array_string_replace_scope.cs.fixture'
        self.assertEqual(run_case(original), 1)
        source = original.read_text()
        metadata = json.loads(original.with_name('extension_array_string_replace_scope.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            case.write_text(source.replace('// call:array', '// skip'))
            for origin in (['Demo'], None):
                metadata['System.Object'][26] = {'Replace': origin}
                companion.write_text(json.dumps(metadata))
                self.assertEqual(run_case(case), 1)
            metadata['System.Object'][26] = {'Replace': ['Hidden.Library']}
            companion.write_text(json.dumps(metadata))
            case.write_text(('using Unrelated;\n' + source).replace('// call:array', '// skip'))
            self.assertEqual(run_case(case), 1)
            # An unproved metadata overload cannot be mistaken for the exact
            # String.Replace(string,string) instance overload.
            metadata['System.String'][11]['Replace'][1] = [['char','char']]
            companion.write_text(json.dumps(metadata))
            case.write_text(source.replace('// call:array', '// skip'))
            self.assertEqual(run_case(case), 1)

    def test_array_byte_append_format_requires_exact_overload_proof(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        original = root / 'tests/python-binding/extension_array_byte_append_format.cs.fixture'
        self.assertEqual(run_case(original), 1)
        source = original.read_text()
        metadata = json.loads(original.with_name('extension_array_byte_append_format.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            case.write_text(source.replace('// call:array', '// skip'))
            proof = metadata['System.Text.StringBuilder'][36]
            for invalid in ({}, {'AppendFormat': 'unknown'}):
                metadata['System.Text.StringBuilder'][36] = invalid
                companion.write_text(json.dumps(metadata))
                self.assertEqual(run_case(case), 1)
            metadata['System.Text.StringBuilder'][36] = proof
            metadata['System.Byte'][14] = True
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 1)
            metadata['System.Byte'][14] = False
            companion.write_text(json.dumps(metadata))
            case.write_text(source.replace('builder.AppendFormat("{0:x2}", b)',
                                           '{ builder.AppendFormat("{0:x2}", b); b = 0; }').replace('// call:array', '// skip'))
            self.assertEqual(run_case(case), 1)
        from csharp_assembly_cache import _decode
        row = metadata['System.Text.StringBuilder']
        decoded, _ = _decode(json.dumps([{'System.Text.StringBuilder': row}, None, None, None]), False)
        self.assertEqual(decoded['System.Text.StringBuilder'][36], {'AppendFormat': 'string_object'})
        row[36] = {'AppendFormat': 'unknown'}
        with self.assertRaises(ValueError):
            _decode(json.dumps([{'System.Text.StringBuilder': row}, None, None, None]), False)

    def test_typed_nearest_group_abstains_on_invalid_or_unproved_calls(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/typed_nearest_source_group_guards.cs.fixture'), 7)

    def test_unqualified_inapplicable_group_abstains_on_unproved_conversion(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/unqualified_inherited_inapplicable_group_guards.cs.fixture'), 5)

    def test_bound_source_call_return_requires_unique_symbol_and_closed_unique_return(self):
        from csharp_syntax_index import bound_source_call_return
        caller, result, other = 'N.Caller', 'N.Result', 'N.Other'
        b = ReceiverBindings([caller, result, other])
        rows = {caller: [('.Fetch', 'Method'), ('.Other', 'Method')]}
        b.add_method_return(caller, 'Fetch', (caller, 'global::N.Result'), False, True, (0, 1))
        b.add_method_return(caller, 'Other', (caller, 'global::N.Other'), False, True, (0, 0))
        selected = {(caller, 0)}
        self.assertEqual(bound_source_call_return(b, rows, selected), (caller, 'global::N.Result'))
        self.assertIsNone(bound_source_call_return(b, rows, set()))
        self.assertIsNone(bound_source_call_return(b, rows, {(caller, 0), (caller, 1)}))
        b.add_method_return(caller, 'Fetch', (caller, 'global::N.Other'), False, True, (0, 0))
        self.assertIsNone(bound_source_call_return(b, rows, selected))
        b.method_returns[caller, 'Fetch'] = ((caller, '!T'), False, (0, 0))
        self.assertIsNone(bound_source_call_return(b, rows, selected))

    def test_bound_source_call_return_uses_selected_declaration_not_overload_name(self):
        from csharp_syntax_index import bound_source_call_return
        owner, one, two = 'N.C', 'N.One', 'N.Two'
        b = ReceiverBindings([owner, one, two])
        rows = {owner: [('.Open', 'Method', 'a.cs', 1, 4), ('.Open', 'Method', 'a.cs', 2, 4)]}
        b.method_returns[(owner, 'Open')] = None  # Overload group: no name fallback.
        b.bound_method_returns[(owner, 'a.cs', 1, 4)] = (owner, 'global::N.One')
        b.bound_method_returns[(owner, 'a.cs', 2, 4)] = (owner, 'global::N.Two')
        self.assertEqual(bound_source_call_return(b, rows, {(owner, 0)}, exact_declaration=True), (owner, 'global::N.One'))
        self.assertEqual(bound_source_call_return(b, rows, {(owner, 1)}, exact_declaration=True), (owner, 'global::N.Two'))
        self.assertIsNone(bound_source_call_return(b, rows, {(owner, 0), (owner, 1)}, exact_declaration=True))
        b.bound_method_returns[(owner, 'a.cs', 2, 4)] = (owner, '!T')
        self.assertIsNone(bound_source_call_return(b, rows, {(owner, 1)}, exact_declaration=True))
        del b.bound_method_returns[(owner, 'a.cs', 2, 4)]
        b.method_returns[(owner, 'Open')] = ((owner, 'global::N.One'), False, (0, 1))
        self.assertIsNone(bound_source_call_return(b, rows, {(owner, 1)}, exact_declaration=True))

    def test_direct_conditional_receiver_does_not_guess_chained_access(self):
        from csharp_syntax_index import direct_conditional_condition
        raw = b'class C { void M(C c) { _=c?.P; c?.Run(); _=c?.P.Name; _=c?.Run()?.Name; } }'
        _, tree = parse_source(raw)
        pending, direct = [tree.root_node], []
        while pending:
            node = pending.pop()
            if node.type == 'member_binding_expression':
                condition = direct_conditional_condition(node)
                if condition:
                    direct.append((raw[node.start_byte:node.end_byte], condition.type))
            pending.extend(node.named_children)
        self.assertIn((b'.P', 'identifier'), direct)
        self.assertIn((b'.Run', 'identifier'), direct)
        self.assertEqual(direct.count((b'.P', 'identifier')), 1)
        self.assertEqual(direct.count((b'.Run', 'identifier')), 1)

    def test_ordinary_conditional_getter_condition_rejects_calls_indexers_and_writes(self):
        from csharp_syntax_index import ordinary_conditional_getter_condition
        raw = b"""class C { void M(C c) {
            _ = c?.P.Name;
            _ = c?.P.Q?.Name;
            c?.P.Touch();
            _ = c?.Run().Name;
            _ = c?.P[0].Name;
            c?.P.Name = null;
        } }"""
        _, tree = parse_source(raw)
        pending, roots = [tree.root_node], []
        while pending:
            node = pending.pop()
            if node.type == 'member_binding_expression':
                condition = ordinary_conditional_getter_condition(node)
                roots.append((raw[node.start_byte:node.end_byte],
                              raw[condition.start_byte:condition.end_byte] if condition else None))
            pending.extend(reversed(node.named_children))
        self.assertEqual(roots, [(b'.P', b'c'), (b'.P', b'c'), (b'.Name', None),
                                 (b'.P', None), (b'.Run', None), (b'.P', None), (b'.P', None)])

    def test_framework_data_row_anonymous_shape_requires_exact_visible_extension_candidates(self):
        from copy import deepcopy
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            fixture = Path(__file__).parent / 'tests/binding/anonymous_data_row_selector.cs.fixture'
            source = fixture.read_text(encoding='utf-8')
            local = root / 'A.cs'
            local.write_text(source, encoding='utf-8')
            (root / '.gitignore').write_text('analysis-out/\nmsbuild.json\n', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                           'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {name: (kind, tuple(bases), frozenset(members), indexer, *getters)
                        for name, (kind, bases, members, indexer, *getters) in
                        json.loads(fixture.with_name('anonymous_data_row_selector.json').read_text()).items()}
            target = '<anonymous type: int Number, string Label, System.DateTime When>'
            def run(metadata, replace=True):
                with patch('csharp_syntax_index.reference_types', return_value=(metadata, {})):
                    return Index(build_index(project, evidence, replace=replace))
            def assert_present(idx):
                for name in ('Number', 'Label', 'When'):
                    result = idx.findusage(target + '.' + name)
                    self.assertEqual(result['status'], 'found')
                    self.assertEqual([item['kind'] for item in result['items']], ['SyntaxWrite'])
            def assert_absent(idx):
                self.assertNotIn(target, {row[0] for row in idx.data['Types']})

            assert_present(run(external, False))
            bad = deepcopy(external)
            bad['System.Data.DataRowExtensions'][31]['Field'] = [
                row for row in bad['System.Data.DataRowExtensions'][31]['Field']
                if row[2] != ['System.Data.DataRow', '#string']]
            assert_absent(run(bad))
            bad = deepcopy(external)
            bad['System.Object'][26]['Field'] = None
            assert_absent(run(bad))
            bad = deepcopy(external)
            bad['System.Object'][29]['AsEnumerable'].append('System.Data|System.Data.UnknownExtension')
            assert_absent(run(bad))
            # Non-visible exact owners are safely irrelevant.
            other = deepcopy(external)
            other['System.Object'][29]['AsEnumerable'].append('Outside|Outside.UnknownExtension')
            other['System.Object'][26]['AsEnumerable'].append('Outside')
            assert_present(run(other))
            # A locally visible source extension cannot be ignored.
            local.write_text(source + """
namespace N {
    static class Shadow {
        public static string Field<T>(this System.Data.DataRow row, string name) => name;
    }
}
""", encoding='utf-8')
            subprocess.run(['git', '-C', str(root), 'add', 'A.cs'], check=True, capture_output=True)
            subprocess.run(['git', '-C', str(root), '-c', 'user.name=Test',
                            '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'shadow'],
                           check=True, capture_output=True)
            assert_absent(run(external))

    def test_grouped_data_row_anonymous_requires_exact_framework_pipeline(self):
        from copy import deepcopy
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            fixture = Path(__file__).parent / 'tests/binding/anonymous_grouped_data_row.cs.fixture'
            source = fixture.read_text(encoding='utf-8')
            local = root / 'A.cs'
            local.write_text(source, encoding='utf-8')
            (root / '.gitignore').write_text('analysis-out/\nmsbuild.json\n', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                           'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                        for name, (kind, bases, members, indexer, *rest) in
                        json.loads(fixture.with_name('anonymous_grouped_data_row.json').read_text()).items()}
            target = '<anonymous type: string Date, int Count>'
            def run(metadata, replace=True):
                with patch('csharp_syntax_index.reference_types', return_value=(metadata, {})):
                    idx = Index(build_index(project, evidence, replace=replace))
                if target not in {row[0] for row in idx.data['Types']}:
                    return None
                return tuple(tuple(item['kind'] for item in idx.findusage(target + '.' + name)['items'])
                             for name in ('Date', 'Count'))
            self.assertEqual(run(external, False), (('SyntaxWrite', 'SyntaxRead'), ('SyntaxWrite',)))
            immutable = 'System.Collections.Immutable.ImmutableArray' + chr(96) + '1'
            immutable_extensions = 'System.Linq.ImmutableArrayExtensions'
            # Older CLI reference sets have no ImmutableArray receiver
            # or Select declaration. A complete inventory proves absence
            # instead of requiring unrelated modern framework metadata.
            older = deepcopy(external)
            older.pop(immutable)
            older.pop(immutable_extensions)
            older['System.Object'][29]['Select'].remove('System.Linq|' + immutable_extensions)
            self.assertEqual(run(older), (('SyntaxWrite', 'SyntaxRead'), ('SyntaxWrite',)))
            missing_visible_type = deepcopy(external)
            missing_visible_type.pop(immutable)
            self.assertIsNone(run(missing_visible_type))
            bad_visible_kind = deepcopy(external)
            bad_visible_kind[immutable] = ('interface',) + bad_visible_kind[immutable][1:]
            self.assertIsNone(run(bad_visible_kind))
            for typename, slot, name in (
                    ('System.Linq.IGrouping' + chr(96) + '2', 34, 'Key'),
                    ('System.Data.DataRowExtensions', 31, 'Field'),
                    ('System.Linq.Enumerable', 32, 'GroupBy'),
                    ('System.Linq.Enumerable', 34, 'Count')):
                bad = deepcopy(external)
                bad[typename][slot].pop(name)
                self.assertIsNone(run(bad), name)
            bad = deepcopy(external)
            bad['System.DateTime'][11]['ToString'] = ('string', ((),))
            self.assertIsNone(run(bad))
            # The exact visible String Count receiver cannot be
            # excluded if its CLR identity/kind is unavailable.
            bad = deepcopy(external)
            bad.pop('System.String')
            self.assertIsNone(run(bad))
            bad = deepcopy(external)
            bad['System.Linq.Enumerable'][34].pop('OrderBy')
            self.assertEqual(run(bad), (('SyntaxWrite',), ('SyntaxWrite',)))
            bad = deepcopy(external)
            bad['System.Object'][26]['Count'] = None
            self.assertIsNone(run(bad))
            bad = deepcopy(external)
            bad['System.Object'][26]['OrderBy'].append('N')
            bad['System.Object'][29]['OrderBy'].append('N|N.Unknown')
            self.assertEqual(run(bad), (('SyntaxWrite',), ('SyntaxWrite',)))
            # Invisible external collision does not contaminate a complete
            # exact namespace proof for the existing framework declarations.
            other = deepcopy(external)
            other['System.Object'][26]['Count'].append('Other')
            other['System.Object'][29]['Count'].append('Other|Other.Unknown')
            self.assertEqual(run(other), (('SyntaxWrite', 'SyntaxRead'), ('SyntaxWrite',)))
            source_cases = (
                (source.replace('class Grid : DataColumn {}', 'class Grid { public object DefaultValue { get; set; } }'),
                 (('SyntaxWrite', 'SyntaxRead'), ('SyntaxWrite',))),
                (source.replace('class Grid : DataColumn {}', 'class Grid { public dynamic DefaultValue { get; set; } }'), None),
                (source.replace('row.Field<DateTime>', 'row.Field<int>'), None),
                (source.replace('x => x.Date', 'x => x.Count'), (('SyntaxWrite',), ('SyntaxWrite', 'SyntaxRead'))),
                (source.replace('x => x.Date', 'x => x.Date.Trim()'), (('SyntaxWrite',), ('SyntaxWrite',))),
                (source + '\nnamespace N { static class Rival { public static int Count<T>(this System.Linq.IGrouping<string,T> g) => 0; } }', None),
                (source + '\nnamespace N { static class Rival { public static int Count(this object g) => 0; } }', None),
                (source + '\nnamespace N { static class Rival { public static int Count(this System.Collections.Generic.IEnumerable<System.Data.DataRow> g) => 0; } }', None),
                (source + '\nnamespace N { static class Rival { public static int OrderBy<T>(this System.Collections.Generic.IEnumerable<T> s, System.Func<T,string> f) => 0; } }',
                 (('SyntaxWrite',), ('SyntaxWrite',))),
            )
            for candidate, expected in source_cases:
                local.write_text(candidate, encoding='utf-8')
                subprocess.run(['git', '-C', str(root), 'add', 'A.cs'], check=True, capture_output=True)
                subprocess.run(['git', '-C', str(root), '-c', 'user.name=Test',
                                '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'case'],
                               check=True, capture_output=True)
                self.assertEqual(run(external), expected, candidate)

    def test_switch_dictionary_callback_requires_proven_cli_extension_scope(self):
        from copy import deepcopy
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            fixture = Path(__file__).parent / 'tests/binding/switch_section_dictionary_action.cs.fixture'
            source = fixture.read_text(encoding='utf-8')
            (root / 'A.cs').write_text(source, encoding='utf-8')
            (root / '.gitignore').write_text('analysis-out/\nmsbuild.json\n', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                           'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {name: (kind, tuple(bases), frozenset(members), indexer, *getters)
                        for name, (kind, bases, members, indexer, *getters) in
                        json.loads(fixture.with_name('switch_section_dictionary_action.json').read_text()).items()}
            lines = {line.split('target:')[1]: i for i, line in enumerate(source.splitlines(), 1)
                     if 'target:' in line}
            def totals(metadata, replace=True):
                with patch('csharp_syntax_index.reference_types', return_value=(metadata, {})):
                    index = Index(build_index(project, evidence, replace=replace))
                row = next(row for row in index.data['Types'] if row[0] == 'E.Ext')
                shard = index.verified_shard((index.path.parent / row[1]).resolve(), row[5])
                result = {}
                for name, line in lines.items():
                    if name not in ('each', 'append'):
                        continue
                    target = next(i for i, member in enumerate(shard['Members']) if
                                  any(decl[1] == line for decl in member[2]))
                    result[name] = index.findusage('E.Ext#' + str(target))['total']
                return result
            self.assertEqual(totals(external, False), {'each': 2, 'append': 2})
            # An extension collision in the caller's lexical namespace, an
            # uncertain owner, or a missing inventory cannot be treated as
            # absence for the newly recovered switch-local callback.
            visible = deepcopy(external)
            visible['System.Object'][26]['Select'].append('N')
            self.assertEqual(totals(visible), {'each': 0, 'append': 0})
            unknown = deepcopy(external)
            unknown['System.Object'][26]['Select'] = None
            self.assertEqual(totals(unknown), {'each': 0, 'append': 0})
            incomplete = deepcopy(external)
            incomplete['System.Object'] = incomplete['System.Object'][:22]
            self.assertEqual(totals(incomplete), {'each': 0, 'append': 0})

    def test_anonymous_static_byte_vector_scalar_requires_exact_qualifier_argument_and_metadata(self):
        from csharp_anonymous_binding import static_byte_vector_scalar
        from csharp_extension_binding import ExtensionBindings
        raw = b"""using System;
        class A {
            void Run(byte[] bytes, int[] ints, object unknown) {
                var a = new { Value = Convert.ToBase64String(bytes) };
                var b = new { Value = Convert.ToBase64String(ints) };
                var c = new { Value = Convert.ToBase64String(unknown) };
                var d = new { Value = Convert.ToBase64String(bytes, 0, 1) };
                var e = new { Value = Convert.ToBase64String(inArray: bytes) };
            }
            void Unknown(byte[] bytes, object Convert) {
                var x = new { Value = Convert.ToBase64String(bytes) };
            }
        }"""
        codec, tree = parse_source(raw)
        cls = tree.root_node.named_children[-1]
        methods = cls.child_by_field_name('body').named_children
        bindings = ReceiverBindings(['A'])
        bindings.external_types['System.Convert'] = ('class', (), frozenset({'ToBase64String'}), None,
            *([None] * 19), {'ToBase64String(byte[])': 'string'})
        bindings.global_namespaces.add('System')
        extensions = ExtensionBindings()
        def check():
            actual = []
            for method in methods:
                pending = [method]
                while pending:
                    node = pending.pop()
                    if node.type == 'invocation_expression':
                        actual.append(static_byte_vector_scalar(node, method, 'A', raw, codec, bindings,
                                                               {}, (extensions, {'System'})))
                    pending.extend(reversed(node.named_children))
            return actual
        self.assertEqual(check(), ['string', None, None, None, None, None])
        bindings.external_types['System.Convert'] = bindings.external_types['System.Convert'][:23] + ({},)
        self.assertEqual(check(), [None] * 6)

    def test_anonymous_scalar_shapes_group_exact_properties_and_reject_unknown_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = (Path(__file__).parent / 'tests/binding/anonymous_scalar_shape.cs.fixture').read_text(encoding='utf-8')
            source = source.replace('void Run(string text)', 'void Run(string text, dynamic unknown)').replace(
                'Probe(); // call:probe', 'var unresolved = new { Unknown = unknown };\n            Probe(); // call:probe')
            (root / 'A.cs').write_text(source, encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, evidence))
            owners = {row[0]: row for row in index.data['Types'] if row[0].startswith('<anonymous')}
            first = '<anonymous type: int Code, string Text, <anonymous type: bool Ready> Nested>'
            expected = {first, '<anonymous type: bool Ready>', '<anonymous type: string Text, int Code>',
                        '<anonymous type: <anonymous type: int Id>[] Items>', '<anonymous type: int Id>'}
            self.assertEqual(set(owners), expected)
            for owner, name, count in ((first, '.Code', 2), (first, '.Text', 2),
                                       ('<anonymous type: bool Ready>', '.Ready', 2),
                                       ('<anonymous type: int Id>', '.Id', 2),
                                       ('<anonymous type: string Text, int Code>', '.Code', 1)):
                entry = owners[owner]
                shard = index.verified_shard((index.path.parent / entry[1]).resolve(), entry[5])
                i = next(i for i, member in enumerate(shard['Members']) if member[0] == name)
                self.assertEqual(len(shard['Members'][i][2]), count)
                result = index.findusage(owner + '#' + str(i))
                self.assertEqual(result['status'], 'found')
                self.assertEqual([item['kind'] for item in result['items']], ['SyntaxWrite'] * count)

    def test_anonymous_shape_proves_only_unambiguous_unsuffixed_long_decimal(self):
        from csharp_anonymous_binding import anonymous_shape
        raw = b"""class A {
            void Run() {
                var below = new { Value = 2147483648 };
                var maximumUnsigned = new { Value = 4294967295 };
                var firstLong = new { Value = 4294967296 };
                var maximumSigned = new { Value = 9223372036854775807 };
                var overflow = new { Value = 9223372036854775808 };
                var suffixedUnsigned = new { Value = 4294967296UL };
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['A'])
        pending, shapes = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'anonymous_object_creation_expression':
                shapes.append(anonymous_shape(node, method, 'A', raw, codec, bindings, {}, {}))
            pending.extend(reversed(node.named_children))
        self.assertEqual([shape[0] if shape else None for shape in shapes],
                         [None, None, '<anonymous type: long Value>', '<anonymous type: long Value>', None, None])

    def test_anonymous_explicit_named_collection_types_do_not_merge_different_slots(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            fixture = Path(__file__).parent / 'tests/binding/anonymous_named_shape.cs.fixture'
            (root / 'A.cs').write_text(fixture.read_text(encoding='utf-8'), encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {name: (kind, tuple(bases), frozenset(members), indexer, *getters)
                        for name, (kind, bases, members, indexer, *getters) in
                        json.loads(fixture.with_name('anonymous_named_shape.json').read_text()).items()}
            with patch('csharp_syntax_index.reference_types', return_value=(external, {})):
                index = Index(build_index(project, evidence))
            owners = {row[0]: row for row in index.data['Types'] if row[0].startswith('<anonymous')}
            first = '<anonymous type: int Id, System.Collections.Generic.List<int> Flags, N.Entry Model>'
            second = '<anonymous type: int Id, System.Collections.Generic.List<string> Flags, N.Entry Model>'
            nested = '<anonymous type: string Name, System.Collections.Generic.List<int> Ids>'
            self.assertEqual(set(owners), {first, second, nested, '<anonymous type: ' + nested + '[] Items>'})
            for owner, count in ((first, 2), (second, 1)):
                entry = owners[owner]
                shard = index.verified_shard((index.path.parent / entry[1]).resolve(), entry[5])
                i = next(i for i, member in enumerate(shard['Members']) if member[0] == '.Flags')
                self.assertEqual(len(shard['Members'][i][2]), count)
                self.assertEqual(len(index.findusage(owner + '#' + str(i))['items']), count)

    def test_projected_anonymous_names_share_exact_shape_and_preserve_source_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            fixture = Path(__file__).parent / 'tests/binding/anonymous_projected_shape.cs.fixture'
            (root / 'A.cs').write_text(fixture.read_text(encoding='utf-8'), encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, evidence))
            owner = '<anonymous type: int Id, string label>'
            for target in (owner + '.Id', owner + '.label'):
                result = index.findusage(target)
                self.assertEqual(result['status'], 'found')
                self.assertEqual([x['kind'] for x in result['items']], ['SyntaxWrite'])
            source = index.findusage('N.Entry.Id')
            self.assertEqual([x['kind'] for x in source['items']], ['SyntaxRead'])

    def test_anonymous_external_nominal_extension_result_uses_selected_return_type(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            fixture = Path(__file__).parent / 'tests/binding/anonymous_nominal_extension_result.cs.fixture'
            (root / 'A.cs').write_text(fixture.read_text(encoding='utf-8'), encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {name: (kind, tuple(bases), frozenset(members), indexer, *getters)
                        for name, (kind, bases, members, indexer, *getters) in
                        json.loads(fixture.with_name('anonymous_nominal_extension_result.json').read_text()).items()}
            with patch('csharp_syntax_index.reference_types', return_value=(external, {})):
                index = Index(build_index(project, evidence))
            self.assertEqual(index.findusage('<anonymous type: string Text, bool Flag>.Text')['status'], 'found')
            self.assertNotIn('<anonymous type: int Text, bool Flag>', {entry[0] for entry in index.data['Types']})

    def test_external_subtraction_requires_exact_operator_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            fixture = Path(__file__).parent / 'tests/binding/external_subtraction_result.cs.fixture'
            (root / 'A.cs').write_text(fixture.read_text(encoding='utf-8'), encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {name: (kind, tuple(bases), frozenset(members), indexer, *getters)
                        for name, (kind, bases, members, indexer, *getters) in
                        json.loads(fixture.with_name('external_subtraction_result.json').read_text()).items()}
            with patch('csharp_syntax_index.reference_types', return_value=(external, {})):
                index = Index(build_index(project, evidence))
            self.assertEqual(index.findusage('<anonymous type: int Days, bool Flag>.Days')['status'], 'found')
            incomplete = dict(external)
            incomplete['System.DateTime'] = incomplete['System.DateTime'][:20]
            with patch('csharp_syntax_index.reference_types', return_value=(incomplete, {})):
                index = Index(build_index(project, evidence, replace=True))
            self.assertEqual(index.query('calls', 'N.Reader.Run', detail=True, limit=0)[0]['items'], [])

    def test_external_event_lambda_never_guesses_missing_event_or_delegate_proof(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            fixture = Path(__file__).parent / 'tests/binding/external_event_lambda_context.cs.fixture'
            (root / 'A.cs').write_text(fixture.read_text(encoding='utf-8'), encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {name: (kind, tuple(bases), frozenset(members), indexer, *getters)
                        for name, (kind, bases, members, indexer, *getters) in
                        json.loads(fixture.with_name('external_event_lambda_context.json').read_text()).items()}
            for type_name, prefix in (('System.IO.FileSystemWatcher', 18), ('System.IO.FileSystemEventHandler', 19)):
                incomplete = dict(external)
                incomplete[type_name] = incomplete[type_name][:prefix]
                with patch('csharp_syntax_index.reference_types', return_value=(incomplete, {})):
                    index = Index(build_index(project, evidence, replace=True))
                self.assertEqual(index.query('calls', 'N.Reader.Run', detail=True, limit=0)[0]['items'], [])

    def test_generic_source_result_never_guesses_dynamic_or_competing_inaccessible_group(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = """
class Entry { public void Touch() {} }
class Base { public T Read<T>(int key) where T:class => default; }
class Derived : Base { private T Read<T>(string key) where T:class => default; }
class Reader {
    void Run(dynamic unknown) {
        var first = new Base().Read<Entry>(unknown);
        first.Touch();
        for (int i = 0; i < 2; i++) {
            var dynamicItem = new Base().Read<Entry>(unknown);
            dynamicItem.Touch();
        }
        var second = new Derived().Read<Entry>("x");
        second.Touch();
    }
}
"""
            (root / 'A.cs').write_text(source, encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, evidence))
            self.assertEqual(index.findusage('Entry.Touch')['items'], [])

    def test_inferred_out_var_rejects_ambiguous_output_and_unknown_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = """
class A { public void Touch() {} }
class B { public void Touch() {} }
class C {
    public bool Get(string key, out A value) { value = null; return true; }
    public bool Get(string key, out B value) { value = null; return true; }
    public bool Other(string key, out A value) { value = null; return true; }
    public bool Other(long key, out A value) { value = null; return true; }
}
class Reader {
    void Run(C c, dynamic unknown) {
        c.Get("x", out var ambiguous);
        ambiguous.Touch();
        c.Other(unknown, out var unproved);
        unproved.Touch();
        foreach (int n in new int[] { 1 }) {
            c.Other(unknown, out var loopUnproved);
            loopUnproved.Touch();
            c.Get("x", out var loopAmbiguous);
            loopAmbiguous.Touch();
        }
    }
}
"""
            (root / 'A.cs').write_text(source, encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, evidence))
            self.assertEqual(index.data['ReferenceCount'], 0)

    def test_base_constructor_never_selects_alternative_to_inaccessible_exact_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            # A compiler would reject this call; the syntax index must not
            # pretend that the accessible but less specific long overload wins.
            source = 'class Base { private Base(int x) {} public Base(long x) {} } class Child : Base { public Child() : base(1) {} }'
            (root / 'A.cs').write_text(source, encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test',
                         '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, evidence))
            self.assertEqual(index.data['ReferenceCount'], 0)

    def test_enum_attribute_context_only_direct_member_arguments(self):
        from csharp_syntax_index import enum_attribute_context
        source = b"""[A(E.V)] class C {
            [A(E.V)] int P { get; set; }
            [field:A(E.V)] int Q { get; set; }
            [A(E.V)] C() {}
            void M([A(E.V)] int x) {}
            [A(E.V)] void N() {}
            [A(nameof(E.V))] void O() {}
        }"""
        _, tree = parse_source(source)
        pending = [tree.root_node]
        matches = []
        while pending:
            node = pending.pop()
            if node.type == 'member_access_expression':
                context = enum_attribute_context(node, [(0, len(source), 'C')])
                if context:
                    matches.append(source[context[2].start_byte:context[2].end_byte].decode())
            pending.extend(node.named_children)
        self.assertCountEqual(matches, ['P', 'C', 'N'])

    def test_file_syntax_cache_is_bounded_and_projection_specific(self):
        raw = b'class C {}'
        parsed = parse_source(raw)
        syntax = analyze(raw, parsed)
        cache = FileSyntaxCache(budget=4096)
        cache.remember('C.cs', raw, parsed, syntax)
        self.assertEqual(cache.get('C.cs', raw), (parsed, syntax))
        cache.remember('Other.cs', raw, parsed, syntax)
        self.assertIsNone(cache.get('Other.cs', raw))
        with self.assertRaisesRegex(ValueError, 'projection changed'):
            cache.get('C.cs', raw + b' ')
        self.assertEqual(cache.get('C.cs', raw, release=True), (parsed, syntax))
        self.assertEqual(cache.used, 0)
        self.assertIsNone(cache.get('C.cs', raw))

    def test_reuse_file_syntax_model_across_index_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('global using System; class A { void Run(B b) { b.Touch(); } }', encoding='utf-8')
            (root / 'B.cs').write_text('class B { public void Touch() {} }', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': f} for f in ('A.cs', 'B.cs')]}}),
                              encoding='utf-8')
            with patch('csharp_type_catalog.parse_source', wraps=parse_source) as catalog_parse, \
                    patch('csharp_syntax_index.parse_source', wraps=parse_source) as bind_parse:
                index = Index(build_index(project, export))
                self.assertEqual(catalog_parse.call_count, 2)
                self.assertEqual(bind_parse.call_count, 0)
                expected = index.data['Types']
                self.assertEqual(index.findusage('B.Touch', limit=0)['total'], 1)
            with patch('csharp_syntax_index.FileSyntaxCache', return_value=FileSyntaxCache(budget=0)), \
                    patch('csharp_syntax_index.parse_source', wraps=parse_source) as bind_parse:
                index = Index(build_index(project, export, replace=True))
                self.assertGreaterEqual(bind_parse.call_count, 4)
                self.assertEqual(index.data['Types'], expected)

    def test_unqualified_source_member_names_are_file_order_independent(self):
        reader = '''namespace N;
class Entry : RootList<Entry> {
    public bool Active => IsRoot && true;
    public int Value { get => Count; set { Count = value; } }
    void Run() { if (IsRoot) { } }
    void Shadow(bool IsRoot) { if (IsRoot) { } }
}
'''
        declaration = '''namespace N;
class Factory<T> where T : class, new() { }
class RootList<T> : Factory<T> where T : class, new() {
    protected bool IsRoot;
    protected int Count { get; set; }
}
'''
        for first in (True, False):
            with self.subTest(reader_first=first), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                project = root / 'A.csproj'
                project.write_text('<Project />', encoding='utf-8')
                files = ('AReader.cs', 'ZDeclaration.cs') if first else ('ZReader.cs', 'ADeclaration.cs')
                for file, source in zip(files, (reader, declaration)):
                    (root / file).write_text(source, encoding='utf-8')
                for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                             'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                    subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
                export = root / 'msbuild.json'
                export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                              'DefineConstants': ''},
                                              'Items': {'Compile': [{'Identity': f} for f in (files if first else files[::-1])]}}),
                                  encoding='utf-8')
                index = Index(build_index(project, export))
                roots = index.findusage('N.RootList' + chr(96) + '1.IsRoot', limit=0)
                self.assertEqual(roots['total'], 2, roots)
                self.assertEqual({row['member'] for row in roots['items']}, {'N.Entry.Active', 'N.Entry.Run'})
                counts = index.findusage('N.RootList' + chr(96) + '1.Count', limit=0)
                self.assertCountEqual([row['operation'] for row in counts['items']], ['Read', 'Write'])
                self.assertTrue(all(row['file'] == files[0] for row in roots['items'] + counts['items']))

    def test_nullable_source_reference_kind_is_file_order_independent(self):
        engine = """namespace N;
sealed partial class Engine {
    private Grid? grid;
    private Engine? child;
    internal void Detach(Grid target) {}
    void Reset() { child?.Detach(grid); }
    sealed class Records {
        private Engine owner;
        void Clear(Engine previous, Engine[] items) {
            previous.Detach(owner.grid);
            foreach (Engine item in items)
                item.Detach(owner.grid);
        }
    }
}
"""
        grid = """namespace N;
sealed class Grid {
    private Engine? engine;
    void Reset() { engine?.Detach(this); }
}
"""
        for first in (True, False):
            with self.subTest(engine_first=first), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                project = root / 'A.csproj'
                project.write_text('<Project />', encoding='utf-8')
                files = ('AEngine.cs', 'ZGrid.cs') if first else ('ZEngine.cs', 'AGrid.cs')
                for file, source in zip(files, (engine, grid)):
                    (root / file).write_text(source, encoding='utf-8')
                for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                             'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                    subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
                export = root / 'msbuild.json'
                export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                              'DefineConstants': ''},
                                              'Items': {'Compile': [{'Identity': f} for f in sorted(files)]}}),
                                  encoding='utf-8')
                index = Index(build_index(project, export))
                result = index.findusage('N.Engine.Detach', limit=0)
                self.assertCountEqual([(r['file'], r['line']) for r in result['items'] if r['kind'] == 'SyntaxInvocation'],
                                      [(files[0], 6), (files[0], 10), (files[0], 12), (files[1], 4)])

    def test_field_initializer_extension_requires_exact_applicability_and_simple_context(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text("""using System;
using E;
namespace N {
    class Model {
        static object Unknown;
        int good = "x".Only("y");
        int wrong = "x".Only(1);
        int unknown = "x".Only(Unknown);
        int[] complex = { "x".Only("y") };
        Func<string,int> callback = x => x.Only("y");
        int ordinary = Build();
        static int Build() => 0;
    }
}
namespace E {
    static class Ext {
        public static int Only(this string receiver, string key) => 1;
    }
}
""", encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            def invocations(name):
                rows = index.query('calls', 'N.Model.' + name, detail=True, limit=0)[0]['items']
                return [r['member'] for r in rows if r['kind'] == 'SyntaxInvocation']
            self.assertEqual(invocations('good'), ['E.Ext.Only'])
            for field in ('wrong', 'unknown', 'complex', 'callback', 'ordinary'):
                self.assertEqual(invocations(field), [], field)

    def test_linq_contextual_scalar_extension_requires_proven_applicability(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = """using System.Linq;
using E;
namespace N {
    class Item { public string Name { get; set; } }
    class Model {
        void Run(Item[] items, string key, object unknown, int number) {
            items.Any(x => x.Name.Only(key + "x"));
            items.Any(x => x.Name.Only(unknown));
            items.Any(x => x.Name.Only(number));
            items.Any(x => x.Name.Only(x));
            items.Any(x => x.Name.Only(key: key));
            items.Any(x => x.Name.Only("x"u8));
            items.Any(x => x.Name.Only(number + 1));
        }
    }
}
namespace E {
    static class Ext {
        public static bool Only(this string value, string key) => true;
    }
}
"""
            (root / 'A.cs').write_text(source, encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {'System.Linq.Enumerable': ('class', (), frozenset({'Any'}), '')}
            with patch('csharp_syntax_index.reference_types', return_value=(external, {})):
                index = Index(build_index(project, export))
            calls = index.query('calls', 'N.Model.Run', detail=True, limit=0)[0]['items']
            self.assertEqual([r['member'] for r in calls if r['kind'] == 'SyntaxInvocation'], ['E.Ext.Only'])

    def test_external_property_and_indexer_chains_as_extension_receivers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('''using Lib;
using E;
namespace N {
    class Caller {
        void Run(Match match) {
            match.Groups[2].Value.ToDecimal();
            match.Groups[1].Value.Trim().ToDecimal();
            match.Unknown[0].Value.ToDecimal();
        }
    }
}
namespace E {
    static class Ext {
        public static void ToDecimal(this object value) {}
        public static void ToDecimal(this string value) {}
    }
}
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {
                'Lib.Match': ('class', (), frozenset({'Groups'}), '', {'Groups': '@external::Lib.Groups'}),
                'Lib.Groups': ('class', (), frozenset(), '@external::Lib.Group'),
                'Lib.Group': ('class', ('Lib.Capture',), frozenset(), ''),
                'Lib.Capture': ('class', (), frozenset({'Value'}), '', {'Value': 'string'}),
            }
            with patch('csharp_syntax_index.reference_types', return_value=(external, {})):
                index = Index(build_index(project, export))
            calls = index.query('calls', 'N.Caller.Run', detail=True, limit=0)[0]['items']
            self.assertEqual([r['member'] for r in calls if r['kind'] == 'SyntaxInvocation'], ['E.Ext.ToDecimal'] * 2)

    def test_nominal_external_chain_requires_getter_and_exact_indexer_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            # Negative cases deliberately include syntax-only invalid keys.
            (root / 'A.cs').write_text('''using Lib;
using E;
namespace N {
    class Caller {
        void Run(Table table, object unknown, int index) {
            table.Rows[index].ConvertValue();
            table.Rows[unknown].ConvertValue();
            table.Rows[0L].ConvertValue();
            table.Legacy[0].ConvertValue();
            table.Missing[0].ConvertValue();
            table.Mixed[0].ConvertValue();
            table.Rows[index].Collision();
        }
    }
}
namespace E {
    static class Ext {
        public static void ConvertValue(this Row value) {}
        public static void Collision(this Row value) {}
    }
}
''', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {
                'System.Object': ('class', (), frozenset(), ''),
                'Lib.Table': ('class', ('System.Object',), frozenset({'Rows', 'Legacy', 'Missing', 'Mixed'}),
                              '', {'Rows': '@external::Lib.Rows', 'Legacy': '@external::Lib.Legacy',
                                   'Mixed': '@external::Lib.Mixed'}),
                'Lib.Rows': ('class', ('System.Object',), frozenset(), '@external::Lib.Row', {}, {}, (('int',),)),
                'Lib.Legacy': ('class', ('System.Object',), frozenset(), '@external::Lib.Row'),
                'Lib.Mixed': ('class', ('System.Object',), frozenset(), None, {}, {}, (('int',),)),
                'Lib.Row': ('class', ('System.Object',), frozenset({'Collision'}), ''),
            }
            with patch('csharp_syntax_index.reference_types', return_value=(external, {})):
                index = Index(build_index(project, export))
            calls = index.query('calls', 'N.Caller.Run', detail=True, limit=0)[0]['items']
            self.assertEqual([r['member'] for r in calls if r['kind'] == 'SyntaxInvocation'],
                             ['E.Ext.ConvertValue'])

    def test_assignment_receiver_does_not_override_unknown_shadow(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            # The unresolved local (including deliberately invalid syntax-only
            # access on object) must never fall back to the instance field.
            (root / 'A.cs').write_text('''namespace N;
class Widget { public void Show() {} public int Size; }
class Other { public void Show() {} public int Size; }
class Case {
    Widget Grid;
    void Capture(Other Grid) {
        void Local() { Grid.Show(); }
    }
    void Lambda() {
        System.Action<Other> action = Grid => { Grid.Show(); Grid.Size = 2; };
    }
    void Unknown() {
        var Grid = System.Activator.CreateInstance(typeof(Other));
        Grid.Show();
    }
}
''', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            self.assertEqual(index.query('refs', 'N.Case.Grid', detail=True, limit=0)[0]['items'], [])
            self.assertEqual(index.query('refs', 'N.Widget.Show', detail=True, limit=0)[0]['items'], [])
            self.assertEqual(index.query('refs', 'N.Widget.Size', detail=True, limit=0)[0]['items'], [])

    def test_indexer_accessor_uses_exact_containing_indexer_and_value_shadow(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = '''namespace N;
class Owner {
    int first, second;
    int value;
    public int this[int index] { get => first; set { first = value; } }
    public int this[string key] => second;
}
'''
            (root / 'A.cs').write_text(source, encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            indexers = index.query('symbol', 'N.Owner.this', limit=0)
            self.assertEqual(len(indexers), 2)
            by_line = {row['declarations'][0][1]: row['id'] for row in indexers}
            first = index.query('calls', by_line[5], detail=True, limit=0)[0]['items']
            second = index.query('calls', by_line[6], detail=True, limit=0)[0]['items']
            self.assertCountEqual([(r['member'], r['kind']) for r in first],
                                  [('N.Owner.first', 'SyntaxRead'), ('N.Owner.first', 'SyntaxWrite')])
            self.assertEqual([(r['member'], r['kind']) for r in second], [('N.Owner.second', 'SyntaxRead')])
            self.assertEqual(index.findusage('N.Owner.value')['total'], 0)

    def test_explicit_interface_member_does_not_collide_with_ordinary_member(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = '''namespace N;
interface IItem { long ID { get; } }
class Item : IItem {
    public int ID { get; set; }
    long IItem.ID => ID;
    void Run(Item other) { other.ID = 1; }
}
'''
            (root / 'A.cs').write_text(source, encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            direct = index.findusage('N.Item.ID', limit=0)
            self.assertEqual(direct['status'], 'found')
            self.assertCountEqual([row['operation'] for row in direct['items']], ['Read', 'Write'])
            implementation = index.findusage('N.Item.N.IItem.ID', limit=0)
            self.assertEqual(implementation['status'], 'found')
            self.assertNotEqual(implementation['symbol']['id'], direct['symbol']['id'])
            self.assertEqual(implementation['total'], 0)
            self.assertIn('N.Item.N.IItem.ID', {row['member'] for row in direct['items']})

    def test_constructor_only_writes_require_declaring_direct_constructor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            # Include illegal writes to prove the constructor-only exception
            # cannot escape its direct receiver, type, staticness or scope.
            source = '''namespace N;
class Owner {
    protected readonly int Field;
    public int Auto { get; }
    public int Computed => 1;
    private static readonly int Shared;
    static Owner() { Shared = 7; Field = 99; }
    public Owner(Owner other) {
        Field = 1;
        this.Auto = 1;
        other.Field = 2;
        other.Auto = 2;
        Shared = 3;
        Computed = 1;
        System.Action a = () => { Field = 3; Auto = 3; };
    }
    void M() { Field = 4; Auto = 4; Shared = 4; }
}
class Child : Owner { public Child() : base(null) { Field = 5; } }
'''
            (root / 'A.cs').write_text(source, encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            for name, expected in (('Field', 'Field = 1;'), ('Auto', 'this.Auto = 1;'), ('Shared', 'Shared = 7;')):
                uses = index.findusage('N.Owner.' + name, kind='Write', limit=0)
                self.assertEqual([row['line'] for row in uses['items']],
                                 [source[:source.index(expected)].count('\n') + 1], name)
            self.assertEqual(index.findusage('N.Owner.Computed', kind='Write')['total'], 0)

    def test_initializer_access_uses_exact_source_declaration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            # Include an invalid instance read and a lambda initializer to
            # ensure this bounded syntax pass does not infer their references.
            (root / 'A.cs').write_text('''namespace N;
class Data { public int Count; }
class Item {
    public int Value { get; set; }
    public int Locked { get; private set; }
    public Data Child { get; set; }
}
static class Settings { public static Data Current = new Data(); }
class Model {
    public int Value { get; set; }
    void Explicit() { var item = new Item { Value = 1, Locked = 2 }; }
    void Implicit() { Item item = new() { Value = 1 }; }
    void Nested() { var item = new Item { Child = { Count = 1 } }; }
    private int first = Settings.Current.Count, second = Settings.Current.Count;
    public int Property { get; set; } = Settings.Current.Count;
    private int invalid = first;
    private System.Func<int> deferred = () => Settings.Current.Count;
}
''', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            for member in ('first', 'second', 'Property'):
                calls = index.query('calls', 'N.Model.' + member, detail=True, limit=0)[0]['items']
                self.assertCountEqual([(row['member'], row['kind']) for row in calls],
                                      [('N.Settings.Current', 'SyntaxRead'), ('N.Data.Count', 'SyntaxRead')])
            explicit = index.query('calls', 'N.Model.Explicit', detail=True, limit=0)[0]['items']
            self.assertEqual([(row['member'], row['kind']) for row in explicit], [('N.Item.Value', 'SyntaxWrite')])
            nested = index.query('calls', 'N.Model.Nested', detail=True, limit=0)[0]['items']
            self.assertEqual([(row['member'], row['kind']) for row in nested], [('N.Item.Child', 'SyntaxRead')])
            for member in ('invalid', 'deferred', 'Implicit'):
                self.assertEqual(index.query('calls', 'N.Model.' + member, detail=True, limit=0)[0]['items'], [])

    def test_internal_static_members_respect_accessor_visibility(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            # Deliberately include inaccessible references to check conservative binding.
            (root / 'A.cs').write_text('''namespace N;
class State {
    internal static int Counter { get; set; }
    public static int ReadOnly { get; private set; }
    public static int WriteOnly { private get; set; }
    private protected static int Hidden { get; set; }
    protected internal static int Shared { get; set; }
}
class Caller {
    void Run() {
        State.Counter++;
        State.ReadOnly = 1;
        var value = State.ReadOnly;
        State.WriteOnly = 2;
        var blocked = State.WriteOnly;
        State.Hidden = 3;
        State.Shared++;
    }
}
''', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            calls = index.query('calls', 'N.Caller.Run', detail=True, limit=0)[0]['items']
            self.assertCountEqual([(row['member'], row['kind']) for row in calls], [
                ('N.State.Counter', 'SyntaxReadWrite'), ('N.State.ReadOnly', 'SyntaxRead'),
                ('N.State.WriteOnly', 'SyntaxWrite'), ('N.State.Shared', 'SyntaxReadWrite')])

    def test_static_call_results_require_unique_accessible_methods_and_unshadowed_type(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('''namespace N;
class Result { public bool Ready; }
class Other { public bool Ready; }
class Alternative { public Other Create() => new Other(); }
static class Factory {
    public static Result Create() => new Result();
    private static Result Hidden() => new Result();
    public static Result Pick(int value) => new Result();
    public static Other Pick(string value) => new Other();
}
class Reader {
    void Good() { var ready = Factory.Create().Ready; }
    void Shadow(Alternative Factory) { var ready = Factory.Create().Ready; }
    void Overloaded() { var ready = Factory.Pick(1).Ready; }
    void Hidden() { var ready = Factory.Hidden().Ready; }
}
class Parent { public Alternative Factory; }
class Child : Parent {
    void Shadow() { var ready = Factory.Create().Ready; }
}
''', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            def reads(method):
                return [item['member'] for row in index.query('calls', method, detail=True, limit=0)
                        for item in row['items'] if item['kind'] == 'SyntaxRead']
            self.assertEqual(reads('N.Reader.Good'), ['N.Result.Ready'])
            for method in ('N.Reader.Shadow', 'N.Reader.Overloaded', 'N.Reader.Hidden', 'N.Child.Shadow'):
                self.assertNotIn('N.Result.Ready', reads(method))

    def test_static_member_chains_respect_shadows_and_visibility(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('''namespace N;
class Settings { public int Value; }
class Other { public int Value; }
class Holder { public Other Current; }
static class Config {
    internal static Settings Current = new Settings();
    private static Settings Hidden = new Settings();
}
class Reader {
    void Good() { var value = Config.Current.Value; }
    void Shadow(Holder Config) { var value = Config.Current.Value; }
    void Hidden() { var value = Config.Hidden.Value; }
    void Captured(Holder Config) {
        void Local() { var value = Config.Current.Value; }
        Local();
    }
}
''', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            def reads(method):
                return [item['member'] for row in index.query('calls', 'N.Reader.' + method, detail=True, limit=0)
                        for item in row['items'] if item['kind'] == 'SyntaxRead']
            self.assertIn('N.Settings.Value', reads('Good'))
            self.assertIn('N.Other.Value', reads('Shadow'))
            for method in ('Shadow', 'Hidden', 'Local'):
                self.assertNotIn('N.Settings.Value', reads(method))

    def test_nested_static_type_receivers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('''namespace N {
using static Constants.Indent;
using Named = Constants.Indent;
class Constants {
    public static class Indent { public const string Text = ""; public static void Run() {} }
    private static class Hidden { public const string Text = ""; }
}
class Other { public string Text; }
class Holder { public Other Indent; }
class Settings {
    public Node Root { get; } = new Node();
    public class Node { public Leaf Child { get; } = new Leaf(); }
    public class Leaf { public int Value; public void Run() {} }
}
class Caller {
    void Good() { var text = Constants.Indent.Text; Constants.Indent.Run(); }
    void Imported() { var text = Text; Run(); var formatted = $"{Text}"; }
    void Alias() { var text = Named.Text; Named.Run(); }
    void Shadow(Holder Constants) { var text = Constants.Indent.Text; }
    void Hidden() { var text = Constants.Hidden.Text; }
    void Nested(Settings settings) { var value = settings.Root.Child.Value; settings.Root.Child.Run(); }
}
}
''', encoding='utf-8')
            (root / 'b.cs').write_text('''namespace M;
using static N.Constants.Indent;
class Caller { void Imported() { var text = Text; Run(); } }
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}, {'Identity': 'b.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            def calls(method):
                return [(item['member'], item['kind']) for row in index.query('calls', 'N.Caller.' + method, detail=True, limit=0)
                        for item in row['items']]
            self.assertCountEqual(calls('Good'), [('N.Constants+Indent.Text', 'SyntaxRead'),
                                                  ('N.Constants+Indent.Run', 'SyntaxInvocation')])
            self.assertCountEqual(calls('Imported'), [('N.Constants+Indent.Text', 'SyntaxRead'),
                                                      ('N.Constants+Indent.Text', 'SyntaxRead'),
                                                      ('N.Constants+Indent.Run', 'SyntaxInvocation')])
            self.assertCountEqual(calls('Alias'), [('N.Constants+Indent.Text', 'SyntaxRead'),
                                                 ('N.Constants+Indent.Run', 'SyntaxInvocation')])
            self.assertNotIn(('N.Constants+Indent.Text', 'SyntaxRead'), calls('Shadow'))
            self.assertEqual(calls('Hidden'), [])
            imported = [item['member'] for row in index.query('calls', 'M.Caller.Imported', detail=True, limit=0)
                        for item in row['items']]
            self.assertCountEqual(imported, ['N.Constants+Indent.Text', 'N.Constants+Indent.Run'])
            self.assertIn(('N.Settings+Leaf.Value', 'SyntaxRead'), calls('Nested'))
            self.assertIn(('N.Settings+Leaf.Run', 'SyntaxInvocation'), calls('Nested'))

    def test_source_extensions_on_known_receivers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'Caller.cs').write_text('''using E;
namespace N;
class Caller {
    string Text;
    object Value;
    Item Item;
    void Run(string input) {
        Text.xFind("a"); this.Text.xFind("b"); input.xFind("c");
        Value.ToText(); Item.ToText(); Text.ToText(); Value.ToText(1); Text.Contains("x"); Text.Ambiguous(1);
        string local = ""; local.xFind("d");
    }
    void Shadow(int Text) { Text.xFind("x"); }
}
class Item {}
''', encoding='utf-8')
            (root / 'Extensions.cs').write_text('''namespace E;
static class Ext {
    public static bool xFind(this string text, string value) => true;
    public static string ToText(this object value) => "";
    public static string ToText(this string value) => "";
    public static string ToText(this object value, int count) => "";
    public static bool Contains(this string text, string value) => true;
    public static bool Ambiguous(this string text, int value) => true;
    public static bool Ambiguous(this string text, long value) => true;
}
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'Caller.cs'}, {'Identity': 'Extensions.cs'}]}}),
                              encoding='utf-8')
            index = Index(build_index(project, export))
            calls = index.query('calls', 'N.Caller.Run', detail=True, limit=0)[0]['items']
            self.assertCountEqual([r['member'] for r in calls if r['kind'] == 'SyntaxInvocation'],
                                  ['E.Ext.xFind'] * 4 + ['E.Ext.ToText'] * 4 + ['E.Ext.Ambiguous'])
            shadow = index.query('calls', 'N.Caller.Shadow', detail=True, limit=0)[0]['items']
            self.assertFalse([r for r in shadow if r['kind'] == 'SyntaxInvocation'])

    def test_extension_result_prepass_and_unproved_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'Caller.cs').write_text('''using E;
using System.Text.RegularExpressions;
namespace N;
class Caller {
    void Run(string text, dynamic unknown) {
        text.Extract("a", RegexOptions.IgnoreCase).Clean();
        var result = text.Extract("b");
        result.Clean();
        text.Extract(1).Clean();
        text.Extract(unknown).Clean();
        text.Generic("a").Clean();
        text.Contains("a").Clean();
        text.Ambig("a").Clean();
        text.Hidden("a").Clean();
    }
}
''', encoding='utf-8')
            (root / 'Extensions.cs').write_text('''using System.Text.RegularExpressions;
namespace E {
    static class Ext {
        public static string Extract(this string value, string pattern, RegexOptions options = RegexOptions.None) => value;
        public static string Clean(this string value) => value;
        public static T Generic<T>(this string value, T item) => item;
        public static string Contains(this string value, string pattern) => value;
        public static string Ambig(this string value, string pattern) => value;
    }
    static class Other { public static string Ambig(this string value, string pattern) => value; }
}
namespace Hidden {
    static class Ext { public static string Hidden(this string value, string pattern) => value; }
}
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            for i, order in enumerate([('Caller.cs', 'Extensions.cs'), ('Extensions.cs', 'Caller.cs')]):
                export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                              'Items': {'Compile': [{'Identity': f} for f in order]}}), encoding='utf-8')
                external = {'System.Text.RegularExpressions.RegexOptions':
                            ('struct', ('System.Enum',), frozenset({'None', 'IgnoreCase'}), '')}
                with patch('csharp_syntax_index.reference_types', return_value=(external, {})):
                    index = Index(build_index(project, export, replace=bool(i)))
                calls = index.query('calls', 'N.Caller.Run', detail=True, limit=0)[0]['items']
                self.assertEqual(sum(r['member'] == 'E.Ext.Clean' and r['kind'] == 'SyntaxInvocation' for r in calls), 2)

    def test_class_with_external_interface_inherits_source_methods(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('''using Lib;
namespace N;
class Base : IMarker { public void Go() {} }
class Derived : Base { void Run() { Go(); this.Go(); } }
class Unknown : Missing { void Run() { Go(); } }
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {'Lib.IMarker': ('interface', (), frozenset(), '')}
            with patch('csharp_syntax_index.reference_types', return_value=(external, {})):
                index = Index(build_index(project, export))
            calls = index.query('calls', 'N.Derived.Run', detail=True, limit=0)[0]['items']
            self.assertEqual([r['member'] for r in calls if r['kind'] == 'SyntaxInvocation'], ['N.Base.Go'] * 2)
            unknown = index.query('calls', 'N.Unknown.Run', detail=True, limit=0)[0]['items']
            self.assertFalse([r for r in unknown if r['kind'] == 'SyntaxInvocation'])

    def test_constrained_generic_class_inference(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('''using Lib;
namespace N;
class Base {
    public void Get(object value) {}
    public void Get<T>(Expr<T> expression, bool child = false) where T : Base {}
    void Run(Expr<Base> expression) {
        Get("text"); Get(42); Get(null); Get(new object());
        Get(expression); Get<Base>(expression);
    }
}
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {'Lib.Expr`1': ('class', (), frozenset(), '')}
            with patch('csharp_syntax_index.reference_types', return_value=(external, {})):
                index = Index(build_index(project, export))
            calls = index.query('calls', 'N.Base.Run', detail=True, limit=0)[0]['items']
            self.assertEqual([r['member'] for r in calls if r['kind'] == 'SyntaxInvocation'], ['N.Base.Get'] * 6)

    def test_object_extension_ignores_unrelated_class_receiver(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('''using Lib;
using E;
namespace N {
    class Item : IMarker {}
    class Other : Item {}
    class Caller {
        void Run(Item item, Other other) { item.Flag(); other.Flag(); }
    }
}
namespace E {
    static class Ext {
        public static void Flag(this object value) {}
        public static void Flag(this N.Other value) {}
    }
}
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            external = {'Lib.IMarker': ('interface', (), frozenset(), '')}
            with patch('csharp_syntax_index.reference_types', return_value=(external, {})):
                index = Index(build_index(project, export))
            calls = index.query('calls', 'N.Caller.Run', detail=True, limit=0)[0]['items']
            self.assertEqual([r['member'] for r in calls if r['kind'] == 'SyntaxInvocation'], ['E.Ext.Flag'])

    def test_extension_scalar_overloads(self):
        from csharp_extension_binding import ExtensionBindings
        raw = b'''static class Ext {
            public static void Pick(this string text, int value) {}
            public static void Pick(this string text, long value) {}
            public static void Number(this object value) {}
            public static void Number(this int value) {}
        }'''
        codec, tree = parse_source(raw)
        bindings = ExtensionBindings()
        pending = [tree.root_node]
        index = 0
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type == 'method_declaration':
                name = node.child_by_field_name('name')
                bindings.add_method('N.Ext', raw[name.start_byte:name.end_byte].decode(codec), index, node, raw, codec)
                index += 1
        self.assertEqual(bindings.resolve('Pick', 'string', 1, {'N'}, ['int']), 0)
        self.assertEqual(bindings.resolve('Pick', 'string', 1, {'N'}, ['long']), 1)
        self.assertIsNone(bindings.resolve('Pick', 'string', 1, {'N'}))
        self.assertEqual(bindings.resolve('Number', 'int', 0, {'N'}, []), 3)
        self.assertEqual(bindings.resolve('Number', 'long', 0, {'N'}, []), 2)

    def test_generic_array_extension_rejects_unknown_competitors(self):
        from csharp_extension_binding import ExtensionBindings, declared_array_call
        raw = b"""namespace N;
        static class Ext {
            public static void Visit<T>(this T[] values, global::System.Action<T> action) {}
            public static void Visit<T>(this global::System.Collections.Generic.IEnumerable<T> values,
                                        global::System.Action<T> action) {}
            public static void Unknown<T>(this T[] values) {}
            public static void Unknown<T>(this T value) {}
        }
        class Caller {
            void Run(int[] array, global::System.Collections.Generic.List<int> list) {
                array.Visit(x => {});
                list.Visit(x => {});
                array.Unknown();
            }
        }"""
        codec, tree = parse_source(raw)
        types = ReceiverBindings(['N.Ext', 'N.Caller'])
        aliases = types.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        pending = [tree.root_node]
        found = []
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type == 'method_declaration':
                name = node.child_by_field_name('name')
                extensions.add_method('N.Ext', raw[name.start_byte:name.end_byte].decode(codec),
                                      node.start_byte, node, raw, codec, types, aliases)
            elif node.type == 'invocation_expression':
                method = node.parent
                while method and method.type != 'method_declaration':
                    method = method.parent
                receiver = node.child_by_field_name('function').child_by_field_name('expression')
                found.append(declared_array_call(node, receiver, method, 'N.Caller', raw, codec, types, aliases))
        self.assertEqual(found, [(1, 'int', False), None, (0, 'int', False)])
        self.assertIsNotNone(extensions.resolve_array('Visit', 1, {'N'}))
        self.assertIsNone(extensions.resolve_array('Unknown', 0, {'N'}))

    def test_source_indexer_choice_requires_exact_known_access(self):
        from csharp_syntax_index import source_indexer_choice, source_indexer_match
        rows = [('text', ['string'], (True, True), (True, False)),
                ('number', ['long'], (True, True), (True, True))]
        self.assertEqual(source_indexer_choice(rows, ['string'], 1, False), 'text')
        results = [(*rows[0], ('N.Catalog', '#string')), (*rows[1], ('N.Catalog', '#int'))]
        self.assertEqual(source_indexer_match(results, ['long'], 1, False)[4], ('N.Catalog', '#int'))
        self.assertIsNone(source_indexer_choice(rows, ['string'], 2, False))
        self.assertEqual(source_indexer_choice(rows, ['string'], 2, True), 'text')
        self.assertEqual(source_indexer_choice(rows, ['long'], 3, False), 'number')
        self.assertIsNone(source_indexer_choice(rows, ['int'], 1, False))
        alias = [('long_alias', ['@external::System.Int64'], (True, False), (True, False))]
        self.assertEqual(source_indexer_choice(alias, ['long'], 1, False), 'long_alias')
        self.assertIsNone(source_indexer_choice(alias + [rows[1]], ['long'], 1, False))
        self.assertIsNone(source_indexer_choice(alias, ['@global::System.Int64'], 1, False))
        self.assertIsNone(source_indexer_choice(rows + [('unknown', None, (True, True), (True, True))],
                                                ['string'], 1, False))
        self.assertIsNone(source_indexer_choice(rows + [('slot', ['!T'], (True, True), (True, True))],
                                                ['string'], 1, False))

    def test_source_indexer_unknown_signature_only_excluded_by_proven_arity(self):
        from csharp_syntax_index import source_indexer_choice, source_indexer_declaration
        from csharp_syntax import parse_source
        from csharp_receiver_binding import ReceiverBindings

        readable = (True, False)
        exact = ('exact', ['int', 'int'], readable, readable, ('C', '#int'), (2, 2))
        unknown = ('tuple', None, readable, readable, None, (1, 1))
        self.assertEqual(source_indexer_choice([unknown, exact], ['int', 'int'], 1, False), 'exact')
        self.assertIsNone(source_indexer_choice([unknown[:5], exact], ['int', 'int'], 1, False))
        self.assertIsNone(source_indexer_choice([unknown[:5] + (None,), exact], ['int', 'int'], 1, False))
        self.assertIsNone(source_indexer_choice([unknown[:5] + ((2, 2),), exact], ['int', 'int'], 1, False))
        self.assertIsNone(source_indexer_choice([unknown[:5] + ((1, 2),), exact], ['int', 'int'], 1, False))

        raw = b"""class C {
            public int this[(Unknown, int) tuple] => 1;
            public int this[int i, int j] => 2;
            public int this[int i, string j = ""] => 3;
            public int this[params int[] data] => 4;
        }"""
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['C'])
        members = tree.root_node.named_children[0].child_by_field_name('body').named_children
        rows = [source_indexer_declaration(node, 'C', 'C.cs', raw, raw, codec, bindings, {}) for node in members]
        self.assertIsNone(rows[0][1])
        self.assertEqual(rows[0][5], (1, 1))
        self.assertEqual(list(rows[1][1]), ['int', 'int'])
        self.assertEqual(rows[1][5], (2, 2))
        self.assertIsNone(rows[2][1])
        self.assertEqual(rows[2][5], (1, 2))
        self.assertIsNone(rows[3][1])
        self.assertIsNone(rows[3][5])

    def test_source_multikey_indexer_requires_exact_order_and_unique_access(self):
        from csharp_syntax_index import source_indexer_choice
        from csharp_scalar_binding import ScalarArguments

        rows = [('text', ['int', 'string'], (True, True), (True, False)),
                ('number', ['int', 'int'], (True, True), (True, True)),
                ('wide', ['long', 'long'], (True, True), (True, True))]
        self.assertEqual(source_indexer_choice(rows, ['int', 'int'], 1, False), 'number')
        self.assertEqual(source_indexer_choice(rows, ['int', 'string'], 1, False), 'text')
        self.assertIsNone(source_indexer_choice(rows, ['string', 'int'], 1, False))
        self.assertIsNone(source_indexer_choice(rows, ['int', 'long'], 1, False))
        self.assertIsNone(source_indexer_choice(rows, ['int', 'null'], 1, False))
        self.assertIsNone(source_indexer_choice(rows, ScalarArguments(['int', 'int'], ['a', 'b']), 1, False))
        self.assertIsNone(source_indexer_choice(rows + [rows[1]], ['int', 'int'], 1, False))
        self.assertIsNone(source_indexer_choice(rows + [('unknown', None, (True, True), (True, True))],
                                                ['int', 'int'], 1, False))
        self.assertIsNone(source_indexer_choice(rows, ['int', 'string'], 2, False))

    def test_array_callbacks_python_only_conservative_cases(self):
        # These intentionally incomplete cases remain visible separately from
        # the positive fixture suite, which requires complete compiler parity.
        import runpy
        root = Path(__file__).resolve().parent
        runner = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        for name in ('extension_array_multi_callback', 'extension_external_array_getter_chain',
                     'extension_inline_array_keys'):
            with self.subTest(name=name):
                runner(root / 'tests' / 'python-binding' / (name + '.cs.fixture'))

    def test_declared_array_capture_does_not_guess_foreach_variable(self):
        from csharp_extension_binding import declared_array_element
        raw = b'class C { void M(int[][] groups) { foreach (var rows in groups) rows.Visit(x => Use(x)); } }'
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['C'])
        pending = [tree.root_node]
        while pending:
            node = pending.pop()
            pending.extend(node.named_children)
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if function.type != 'member_access_expression':
                    continue
                receiver = function.child_by_field_name('expression')
                method = node.parent
                while method.type != 'method_declaration':
                    method = method.parent
                self.assertIsNone(declared_array_element(receiver, method, 'C', raw, codec, bindings, {}))
                return
        self.fail('No foreach invocation')

    def test_array_callback_argument_uses_unique_source_method_not_shadows(self):
        from csharp_extension_binding import callback_requires_element
        raw = b"""class C {
            void Run(string[] a) { a.Visit(x => Consume(x)); }
            void Shadow(string[] a) {
                System.Action<string> Consume = x => {};
                a.Visit(x => Consume(x));
            }
            void Unknown(string[] a) { a.Visit(x => Overloaded(x)); }
        }"""
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['C'])
        bindings.kinds['C'] = 'class'
        bindings.classes.add('C')
        bindings.callback_parameters[('C', 'Consume')] = ('string', False)
        bindings.callback_parameters[('C', 'Overloaded')] = None
        pending, result = [tree.root_node], []
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type != 'invocation_expression':
                continue
            function = node.child_by_field_name('function')
            if function.type != 'identifier':
                continue
            method = node.parent
            while method.type != 'method_declaration':
                method = method.parent
            result.append(callback_requires_element(node, 'x', 'string', method, 'C', raw, codec, bindings))
        self.assertEqual(result, [True, False, False])

    def test_generic_array_action_object_overload_requires_context(self):
        from csharp_extension_binding import ExtensionBindings
        raw = b"""static class Ext {
            public static void Visit<T>(this T[] values, global::System.Action<T> action) {}
            public static void Visit(this global::System.Collections.IEnumerable values,
                                     global::System.Action<object> action) {}
        }"""
        codec, tree = parse_source(raw)
        types = ReceiverBindings(['Ext'])
        extensions = ExtensionBindings()
        pending = [tree.root_node]
        while pending:
            node = pending.pop()
            pending.extend(node.named_children)
            if node.type == 'method_declaration':
                extensions.add_method('Ext', 'Visit', node.start_byte, node, raw, codec, types, {})
        self.assertIsNone(extensions.resolve_array('Visit', 1, {''}))
        self.assertIsNotNone(extensions.resolve_array('Visit', 1, {''}, True))

    def test_external_class_extension_requires_complete_metadata_and_unique_overload(self):
        from csharp_extension_binding import ExtensionBindings
        from csharp_receiver_binding import ReceiverBindings
        raw = b'''namespace N {
            static class Ext {
                public static int Pick(this Lib.Row row, string key) => 1;
                public static int Pick(this Lib.Other value, string key) => 2;
                public static int Pick(this object value, string key) => 3;
                public static int Unknown(this Lib.Row row, string key) => 1;
                public static int Unknown(this Lib.Tag value, string key) => 2;
                public static int Ambiguous(this Lib.Row row, string key) => 1;
                public static int Ambiguous(this Lib.Row row, string key) => 2;
            }
        }'''
        codec, tree = parse_source(raw)
        external = {
            'Lib.Row': ('class', ('Lib.Base',), frozenset(), ''),
            'Lib.Base': ('class', ('System.Object',), frozenset(), ''),
            'Lib.Other': ('class', ('System.Object',), frozenset(), ''),
            'Lib.Tag': ('interface', (), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), ''),
        }
        types = ReceiverBindings(['N.Ext'], external_types=external)
        extensions = ExtensionBindings()
        pending = [tree.root_node]
        locations = []
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                name = node.child_by_field_name('name')
                extensions.add_method('N.Ext', raw[name.start_byte:name.end_byte].decode(codec),
                                      node.start_byte, node, raw, codec, types, {})
                locations.append(node.start_byte)
            pending.extend(reversed(node.named_children))
        def resolve(name, args):
            return extensions.resolve(name, 'boxed', len(args), {'N'}, args, bindings=types,
                                      external_reference=('N.C', 'external::Lib.Row'))
        self.assertEqual(resolve('Pick', ['string']), locations[0])
        self.assertIsNone(resolve('Pick', ['int']))
        self.assertIsNone(resolve('Unknown', ['string']))
        self.assertIsNone(resolve('Ambiguous', ['string']))
        base = external.pop('Lib.Base')
        self.assertIsNone(resolve('Pick', ['string']))
        external['Lib.Base'] = (base[0], base[1], frozenset({'Pick'}), '')
        self.assertIsNone(resolve('Pick', ['string']))

    def test_object_receiver_excludes_known_unrelated_extension_types(self):
        from csharp_extension_binding import ExtensionBindings
        from csharp_receiver_binding import ReceiverBindings
        raw = b'''namespace N;
        public class Other {}
        public static class Ext {
            public static void Flag(this object value) {}
            public static void Flag(this Other value) {}
            public static void Flag(this byte[] value) {}
        }'''
        codec, tree = parse_source(raw)
        types = ReceiverBindings(['N.Other', 'N.Ext'])
        extensions = ExtensionBindings()
        pending = [tree.root_node]
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type == 'method_declaration':
                extensions.add_method('N.Ext', 'Flag', node.start_byte, node, raw, codec, types)
        self.assertIsNotNone(extensions.resolve('Flag', 'object', 0, {'N'}, []))
        self.assertIsNone(extensions.resolve('Flag', 'boxed', 0, {'N'}, []))
        self.assertIsNone(extensions.resolve('Flag', 'string', 0, {'N'}, []))

    def test_inferred_local_from_unique_parameterless_method(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('''namespace N;
class Child { public void Hit() {} }
class Parent {
    Child Make() => new Child();
    static Child StaticMake() => new Child();
    Child Overloaded() => new Child();
    Child Overloaded(int x) => new Child();
    void Run() {
        var a = Make(); a.Hit();
        var b = this.Make(); b.Hit();
        var c = StaticMake(); c.Hit();
        var d = Overloaded(); d.Hit();
    }
    static void StaticRun() { var a = StaticMake(); a.Hit(); }
    void Shadow(System.Func<Child> Make) { var a = Make(); a.Hit(); }
}
class Derived : Parent {
    Child Make() => new Child();
    void RunDerived() { var a = Make(); a.Hit(); }
}
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            hits = index.query('refs', 'N.Child.Hit', detail=True, limit=0)[0]['items']
            self.assertEqual(len(hits), 4, hits)
            self.assertEqual({r['member'] for r in hits}, {'N.Parent.Run', 'N.Parent.StaticRun'})

    def test_top_level_local_functions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'Program.cs').write_text('''First(); GlobalUtil.Run();
{ var Hidden = new Instance(); Hidden.Run(); }
static void First() { Second(); GlobalUtil.Run(); void Nested() { Second(); } Nested(); }
static void Second() {}
class GlobalUtil { internal static void Run() {} }
class Hidden { internal static void Run() {} }
class Instance { public void Run() {} }
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'Program.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            first = index.query('calls', 'Program.First', detail=True, limit=0)[0]['items']
            nested = index.query('calls', 'Program.Nested', detail=True, limit=0)[0]['items']
            top = index.query('calls', 'Program.<top-level>', detail=True, limit=0)[0]['items']
            self.assertCountEqual([r['member'] for r in top], ['Program.First', 'GlobalUtil.Run'])
            self.assertCountEqual([r['member'] for r in first], ['Program.Second', 'Program.Nested', 'GlobalUtil.Run'])
            self.assertEqual([r['member'] for r in nested], ['Program.Second'])

    def test_collection_imports_and_shadowing(self):
        def reference(source, types=('N.Child',), implicit=False):
            raw = source.encode('utf-8')
            _, tree = parse_source(raw)
            bindings = ReceiverBindings(types, implicit)
            aliases = bindings.aliases(tree, raw, 'utf-8')
            pending = [tree.root_node]
            while pending:
                node = pending.pop()
                if node.type == 'variable_declaration':
                    return bindings.reference(node.child_by_field_name('type'), 'N.C', node,
                                              raw, 'utf-8', aliases)
                pending.extend(node.named_children)

        body = 'namespace N { class C { %s field; } }'
        self.assertIsNone(reference(body % 'List<Child>'))
        self.assertEqual(reference('using System.Collections.Generic; ' + body % 'List<Child>'), ('N.C', 'Child[]'))
        self.assertEqual(reference(body % 'List<Child>', implicit=True), ('N.C', 'Child[]'))
        self.assertEqual(reference('using System.Collections.Generic; ' + body % 'List<Child>',
                                   types=('N.Child', 'N.List`1')),
                         ('N.C', 'global::N.List`1<global::N.Child>'))
        self.assertIsNone(reference('using List = global::N.Child; using System.Collections.Generic; ' +
                                    body % 'List<Child>'))
        self.assertEqual(reference(body % 'global::System.Collections.Generic.List<Child>'), ('N.C', 'Child[]'))
        self.assertIsNone(reference(body % 'System.Collections.Generic.List<Child>'))

    def test_positional_record_properties(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('''using System.Linq;
namespace N;
public record Point(int X, string Name);
public record Custom(int X) { public int X { get; init; } = X; }
public record Derived(int X) : Point(X, "d");
class Container {
    public record Options(int Count);
    void Run(Options options) { int count = options.Count; }
}
class Caller {
    void Run(Point p, Custom c) { var x = p.X; var name = p.Name; var y = c.X; }
}
class Counter {
    int Value;
    int value;
    int Mirror { get { return Value; } set { Value = value; } }
    int Peek => this.Value;
    void Plain() { Value = 1; Value++; int x = Value; var label = nameof(Value); }
    void Shadow(int Value) { Value++; }
    void Local() { int Value = 0; Value++; }
    void Scoped(object obj, int[] values) {
        for (int i = 0; i < 1; i++) Value++;
        foreach (var item in values) Value++;
        if (obj is string text) Value++;
        try {} catch (System.Exception ex) { Value++; }
    }
    void ForeachShadow(int[] values) { foreach (var Value in values) { int x = Value; } }
    void PatternShadow(object obj) { if (obj is int Value) { int x = Value; } }
    void Complex(object obj) { if (obj is string { Length: > 0 } text) {} Value++; }
    void ComplexShadow(object obj) { if (obj is string { Length: > 0 } Value) { var x = Value; } }
    void LocalCalls() {
        Pick(1);
        void Pick(int x) { if (x > 0) Pick(x - 1); }
        { void Other() {} Other(); }
    }
    void OtherCalls() { void Pick() {} Pick(); }
    void LocalMembers(int Value) {
        void Nested() { this.Value++; Value++; Unique(); Counter.StaticOnly(); }
        Nested();
    }
    void Unique() {}
    static void StaticOnly() {}
}
class Parent { public int Value { get; set; } public int Count; }
class StaticMembers {
    public const int Limit = 1;
    public static int Value { get; set; }
    private static int Secret;
    static void Change() { Secret++; Value = Limit; StaticMembers.Secret++; }
    void Shadow(int Value) { int x = Value + Secret; }
}
class StaticCaller {
    void Change() { StaticMembers.Value++; int x = StaticMembers.Limit; }
}
enum Choice { First }
class ChoiceOwner {
    public Choice Choice { get; set; }
    public System.DayOfWeek DayOfWeek { get; set; }
    bool Read() => Choice == Choice.First;
    bool ReadDay() => DayOfWeek == DayOfWeek.Monday;
}
class DisposeChild : System.ComponentModel.Component {
    protected override void Dispose(bool disposing) {}
    void Run() { this.Dispose(); this.Dispose(true); }
}
class CollectionOwner {
    private record Item(int Value);
    void Read() {
        var items = new[] { new Item(1), new Item(2) };
        foreach (var item in items) { int x = item.Value; }
        var selected = items.Select(item => item.Value);
        var grouped = items.GroupBy(item => item.Value);
    }
    void Unsupported() {
        var items = new[] { new Item(1), null };
        foreach (var item in items) { int x = item.Value; }
    }
}
class Middle : Parent {}
class Link { public Child Child; }
class Child : Middle {
    Link link;
    void Inherited(Child other) { Value = 1; this.Count++; int x = base.Value; int y = other.Count; }
    void Chains(Link other) { int x = other.Child.Count; int y = this.link.Child.Count; int z = link.Child.Count; }
}
class Hidden : Parent {
    public new int Value { get; set; }
    void Own() { Value++; int x = base.Value; var item = new Parent { Value = this.Value }; }
}
class Arrays {
    public Link[] Links;
    public Child[] Items { get; set; }
    public System.Collections.Generic.List<Child> List;
    public global::System.Collections.Generic.List<Child> Qualified;
    public Child[][] Jagged;
    void Run(Child[] children, Link[] links, int i) {
        int a = children[i].Count + this.Items[i].Count + Items[i].Count;
        int b = links[i].Child.Count + this.Links[i].Child.Count;
        int skipped = List[i].Count + Jagged[i][0].Count;
    }
    void Collections(List<Child> items, Dictionary<int, Link> links, int i) {
        int a = items[i].Count + links[i].Child.Count + Qualified[i].Count;
    }
    void Inferred(object obj, Child[] children) {
        var a = new Child();
        var b = (Child)obj;
        var unknown = children[0];
        int count = a.Count + b.Count + unknown.Count;
    }
}
class Lambdas {
    int Value;
    Link[] Items;
    int Unique(int x) => x;
    void Run() {
        System.Func<int, int> f = x => Unique(x) + Value + this.Value;
        System.Func<int, int> anon = delegate(int x) { return Unique(x) + Value; };
    }
    void Shadow() {
        System.Func<System.Func<int>, int> f = Unique => Unique();
        System.Func<int, int> g = Value => Value;
    }
    void Captured(Child[] items) {
        System.Func<int, int> f = i => items[i].Count + Items[i].Child.Count;
        System.Func<Child, int> typed = (Child target) => target.Count;
        System.Func<Child, int> anon = delegate(Child target) { return target.Count; };
        System.Func<Child, int> unknown = target => target.Count;
    }
    void Loop(Child[] children) {
        foreach (var child in children) {
            int count = children[0].Count + Items[0].Child.Count + child.Count;
        }
        foreach (Child child in children) { int count = child.Count; }
    }
    void LoopShadow(Child[] children) {
        foreach (var Items in children) { int count = Items.Count; }
    }
    void Map(Dictionary<int, Child> map) {
        foreach (var pair in map) { int count = pair.Value.Count; }
    }
    void Scopes(Child[] children) {
        for (int i = 0; i < 1; i++) { int count = children[i].Count; }
        using (var stream = new System.IO.MemoryStream()) { int count = children[0].Count; }
        try {} catch (System.Exception ex) { int count = children[0].Count; }
    }
    void ScopeShadow(Child[] children) {
        for (Child[] Items = children; Items.Length > 0;) { int count = Items[0].Count; break; }
    }
}
struct CounterValue {
    int Count;
    int Read() => Count;
    void Increment() { Count++; }
    void Shadow(int Count) { Count++; }
}
record Pair(int Number) {
    int Read() => Number;
}
''', encoding='utf-8')
            (root / 'ZImports.cs').write_text('global using System.Collections.Generic;', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': f} for f in ('A.cs', 'ZImports.cs')]}}),
                              encoding='utf-8')
            index = Index(build_index(project, export))
            rows = index.query('calls', 'N.Caller.Run', detail=True, limit=0)[0]['items']
            self.assertCountEqual([r['member'] for r in rows if r['kind'] == 'SyntaxRead'],
                                  ['N.Point.X', 'N.Point.Name', 'N.Custom.X'])
            self.assertEqual(index.query('members', 'N.Point', limit=0)[0]['total'], 2)
            self.assertEqual(index.query('members', 'N.Custom', limit=0)[0]['total'], 1)
            nested = index.query('calls', 'N.Container.Run', detail=True, limit=0)[0]['items']
            self.assertEqual([r['member'] for r in nested if r['kind'] == 'SyntaxRead'],
                             ['N.Container+Options.Count'])
            plain = index.query('calls', 'N.Counter.Plain', detail=True, limit=0)[0]['items']
            self.assertCountEqual([(r['member'], r['kind']) for r in plain],
                                  [('N.Counter.Value', 'SyntaxWrite'), ('N.Counter.Value', 'SyntaxReadWrite'),
                                   ('N.Counter.Value', 'SyntaxRead'), ('N.Counter.Value', 'SyntaxRead')])
            for method in ('Shadow', 'Local'):
                self.assertEqual(index.query('calls', 'N.Counter.' + method, detail=True, limit=0)[0]['items'], [])
            scoped = index.query('calls', 'N.Counter.Scoped', detail=True, limit=0)[0]['items']
            self.assertEqual([(r['member'], r['kind']) for r in scoped],
                             [('N.Counter.Value', 'SyntaxReadWrite')] * 4)
            for method in ('ForeachShadow', 'PatternShadow'):
                self.assertEqual(index.query('calls', 'N.Counter.' + method, detail=True, limit=0)[0]['items'], [])
            complex_ = index.query('calls', 'N.Counter.Complex', detail=True, limit=0)[0]['items']
            self.assertEqual([(r['member'], r['kind']) for r in complex_], [('N.Counter.Value', 'SyntaxReadWrite')])
            self.assertEqual(index.query('calls', 'N.Counter.ComplexShadow', detail=True, limit=0)[0]['items'], [])
            locals_ = index.query('calls', 'N.Counter.LocalCalls', detail=True, limit=0)[0]['items']
            self.assertCountEqual([r['member'] for r in locals_], ['N.Counter.Pick', 'N.Counter.Other'])
            other = index.query('calls', 'N.Counter.OtherCalls', detail=True, limit=0)[0]['items']
            self.assertEqual([r['member'] for r in other], ['N.Counter.Pick'])
            nested = index.query('calls', 'N.Counter.Nested', detail=True, limit=0)[0]['items']
            self.assertCountEqual([(r['member'], r['kind']) for r in nested],
                                  [('N.Counter.Value', 'SyntaxReadWrite'), ('N.Counter.Unique', 'SyntaxInvocation'),
                                   ('N.Counter.StaticOnly', 'SyntaxInvocation')])
            mirror = index.query('calls', 'N.Counter.Mirror', detail=True, limit=0)[0]['items']
            self.assertCountEqual([(r['member'], r['kind']) for r in mirror],
                                  [('N.Counter.Value', 'SyntaxRead'), ('N.Counter.Value', 'SyntaxWrite')])
            peek = index.query('calls', 'N.Counter.Peek', detail=True, limit=0)[0]['items']
            self.assertEqual([(r['member'], r['kind']) for r in peek], [('N.Counter.Value', 'SyntaxRead')])
            static = index.query('calls', 'N.StaticMembers.Change', detail=True, limit=0)[0]['items']
            self.assertCountEqual([(r['member'], r['kind']) for r in static],
                                  [('N.StaticMembers.Secret', 'SyntaxReadWrite')] * 2 +
                                  [('N.StaticMembers.Value', 'SyntaxWrite'), ('N.StaticMembers.Limit', 'SyntaxRead')])
            shadow = index.query('calls', 'N.StaticMembers.Shadow', detail=True, limit=0)[0]['items']
            self.assertEqual([(r['member'], r['kind']) for r in shadow], [('N.StaticMembers.Secret', 'SyntaxRead')])
            caller = index.query('calls', 'N.StaticCaller.Change', detail=True, limit=0)[0]['items']
            self.assertCountEqual([(r['member'], r['kind']) for r in caller],
                                  [('N.StaticMembers.Value', 'SyntaxReadWrite'), ('N.StaticMembers.Limit', 'SyntaxRead')])
            choice = index.query('calls', 'N.ChoiceOwner.Read', detail=True, limit=0)[0]['items']
            self.assertCountEqual([(r['member'], r['kind']) for r in choice],
                                  [('N.ChoiceOwner.Choice', 'SyntaxRead'), ('N.Choice.First', 'SyntaxRead')])
            day = index.query('calls', 'N.ChoiceOwner.ReadDay', detail=True, limit=0)[0]['items']
            self.assertEqual([(r['member'], r['kind']) for r in day], [('N.ChoiceOwner.DayOfWeek', 'SyntaxRead')])
            dispose = index.query('calls', 'N.DisposeChild.Run', detail=True, limit=0)[0]['items']
            self.assertEqual([r['member'] for r in dispose], ['N.DisposeChild.Dispose'])
            collection = index.query('calls', 'N.CollectionOwner.Read', detail=True, limit=0)[0]['items']
            self.assertEqual([(r['member'], r['kind']) for r in collection],
                             [('N.CollectionOwner+Item.Value', 'SyntaxRead')] * 3)
            self.assertEqual(index.query('calls', 'N.CollectionOwner.Unsupported', detail=True, limit=0)[0]['items'], [])
            inherited = index.query('calls', 'N.Child.Inherited', detail=True, limit=0)[0]['items']
            self.assertCountEqual([(r['member'], r['kind']) for r in inherited],
                                  [('N.Parent.Value', 'SyntaxWrite'), ('N.Parent.Count', 'SyntaxReadWrite'),
                                   ('N.Parent.Value', 'SyntaxRead'), ('N.Parent.Count', 'SyntaxRead')])
            chains = index.query('calls', 'N.Child.Chains', detail=True, limit=0)[0]['items']
            self.assertEqual(sum(r['member'] == 'N.Parent.Count' for r in chains), 3)
            hidden = index.query('calls', 'N.Hidden.Own', detail=True, limit=0)[0]['items']
            self.assertCountEqual([(r['member'], r['kind']) for r in hidden],
                                  [('N.Hidden.Value', 'SyntaxReadWrite'), ('N.Parent.Value', 'SyntaxRead'),
                                   ('N.Hidden.Value', 'SyntaxRead'), ('N.Parent.Value', 'SyntaxWrite')])
            arrays = index.query('calls', 'N.Arrays.Run', detail=True, limit=0)[0]['items']
            self.assertEqual(sum(r['member'] == 'N.Parent.Count' for r in arrays), 5, arrays)
            self.assertEqual(sum(r['member'] == 'N.Link.Child' for r in arrays), 2, arrays)
            collections = index.query('calls', 'N.Arrays.Collections', detail=True, limit=0)[0]['items']
            self.assertEqual(sum(r['member'] == 'N.Parent.Count' for r in collections), 3, collections)
            self.assertEqual(sum(r['member'] == 'N.Link.Child' for r in collections), 1, collections)
            inferred = index.query('calls', 'N.Arrays.Inferred', detail=True, limit=0)[0]['items']
            self.assertEqual([r['member'] for r in inferred if r['kind'] == 'SyntaxRead'],
                             ['N.Parent.Count'] * 2, inferred)
            lambdas = index.query('calls', 'N.Lambdas.Run', detail=True, limit=0)[0]['items']
            self.assertEqual(sum(r['member'] == 'N.Lambdas.Unique' for r in lambdas), 2, lambdas)
            self.assertEqual(sum(r['member'] == 'N.Lambdas.Value' for r in lambdas), 3, lambdas)
            self.assertEqual(index.query('calls', 'N.Lambdas.Shadow', detail=True, limit=0)[0]['items'], [])
            captured = index.query('calls', 'N.Lambdas.Captured', detail=True, limit=0)[0]['items']
            self.assertEqual(sum(r['member'] == 'N.Parent.Count' for r in captured), 4, captured)
            loop = index.query('calls', 'N.Lambdas.Loop', detail=True, limit=0)[0]['items']
            self.assertEqual(sum(r['member'] == 'N.Parent.Count' for r in loop), 4, loop)
            shadow = index.query('calls', 'N.Lambdas.LoopShadow', detail=True, limit=0)[0]['items']
            self.assertEqual([r['member'] for r in shadow], ['N.Parent.Count'], shadow)
            self.assertEqual(index.query('calls', 'N.Lambdas.Map', detail=True, limit=0)[0]['items'], [])
            scopes = index.query('calls', 'N.Lambdas.Scopes', detail=True, limit=0)[0]['items']
            self.assertEqual(sum(r['member'] == 'N.Parent.Count' for r in scopes), 3, scopes)
            self.assertEqual([(r['member'], r['kind']) for r in index.query('calls', 'N.Lambdas.ScopeShadow', detail=True, limit=0)[0]['items']], [('N.Parent.Count', 'SyntaxRead')])
            for method, member, kind in (('CounterValue.Read', 'CounterValue.Count', 'SyntaxRead'),
                                         ('CounterValue.Increment', 'CounterValue.Count', 'SyntaxReadWrite'),
                                         ('Pair.Read', 'Pair.Number', 'SyntaxRead')):
                rows = index.query('calls', 'N.' + method, detail=True, limit=0)[0]['items']
                self.assertEqual([(r['member'], r['kind']) for r in rows], [('N.' + member, kind)])
            self.assertEqual(index.query('calls', 'N.CounterValue.Shadow', detail=True, limit=0)[0]['items'], [])

    def test_alias_scopes_and_namespace_aliases(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'Aliases.cs').write_text('global using NS = global::N;', encoding='utf-8')
            (root / 'A.cs').write_text('''using Root = N.B;
namespace N {
    public class B { public void F(int x) {} public static void S(int x) {} }
    public class C { public void G(int x) {} }
    public class Instance { public void S(int x) {} }
    public class Wrapper { public Instance B; }
}
namespace X {
    using Root = global::N.C;
    class A {
        void Run(Root x, NS::B y, NS.C z) { x.G(1); y.F(2); z.G(3); }
        void Static() { NS.B.S(1); NS::B.S(2); }
        void Shadow(global::N.Wrapper NS) { NS.B.S(1); }
    }
}
namespace Y {
    class A { void Run(Root x) { x.F(1); } }
}
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': f} for f in ('A.cs', 'Aliases.cs')]}}),
                              encoding='utf-8')
            index = Index(build_index(project, export))
            def calls(method):
                return [item['member'] for row in index.query('calls', method, detail=True, limit=0)
                        for item in row['items'] if item['kind'] == 'SyntaxInvocation']
            self.assertCountEqual(calls('X.A.Run'), ['N.C.G', 'N.B.F', 'N.C.G'])
            self.assertEqual(calls('Y.A.Run'), ['N.B.F'])
            self.assertEqual(calls('X.A.Static'), ['N.B.S', 'N.B.S'])
            self.assertEqual(calls('X.A.Shadow'), ['N.Instance.S'])

    def test_typed_member_chains_require_readable_accessible_members(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('''namespace N;
class Leaf { public void Run(int x) {} }
class Branch {
    public Leaf Child { get; }
    public Leaf Field;
    public Leaf Restricted { private get; set; }
    public Leaf WriteOnly { set {} }
    private Leaf Hidden;
    public static Leaf Shared;
    public int Count;
    public int ReadOnly { get; private set; }
    public int WriteOnlyCount { set {} }
}
class Caller {
    private Branch branch;
    public Branch Property { get; }
    void Test(Branch param) {
        this.branch.Child.Run(1);
        branch.Field.Run(2);
        param.Child.Run(3);
        this.Property.Child.Run(4);
        param.Restricted.Run(5);
        param.WriteOnly.Run(6);
        param.Hidden.Run(7);
        param.Shared.Run(8);
        this.branch = param;
        var label = nameof(this.branch);
        param.Count = 1;
        param.Count += 2;
        ++param.Count;
        param.ReadOnly = 3;
        param.WriteOnlyCount = 4;
    }
}
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            calls = index.query('calls', 'N.Caller.Test', detail=True, limit=0)[0]['items']
            self.assertEqual([c['member'] for c in calls if c['kind'] == 'SyntaxInvocation'], ['N.Leaf.Run'] * 4)
            self.assertCountEqual([c['member'] for c in calls if c['kind'] == 'SyntaxRead'],
                                  ['N.Branch.Child'] * 3 + ['N.Branch.Field', 'N.Caller.Property'] +
                                  ['N.Caller.branch'] * 2)
            self.assertCountEqual([c['member'] for c in calls if c['kind'] == 'SyntaxWrite'],
                                  ['N.Caller.branch', 'N.Branch.Count', 'N.Branch.WriteOnlyCount'])
            self.assertCountEqual([c['member'] for c in calls if c['kind'] == 'SyntaxReadWrite'],
                                  ['N.Branch.Count', 'N.Branch.Count'])

    def test_simple_and_inherited_method_groups(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('''using U = global::N.Util;
namespace N;
class Util {
    public static void S(int x) {}
    private static void Hidden() {}
}
class StaticCaller {
    void Run() { Util.S(1); global::N.Util.S(2); U.S(3); Util.Hidden(); }
    void Shadow() { var Util = new Base(); Util.S(1); }
}
class Base {
    protected void G(long x) {} protected void G(float x) {}
    public void H(int x) {}
    private void Hidden() {}
    protected void Split(int x) {}
}
class Mid : Base {}
class Alternative { public void H(int x) {} }
partial class Leaf : Mid {
    static void F(int x) {} static void F(string x) {}
    Mid field; Mid Property { get; set; }
    void Split(string x) {}
    void Run(System.Action F) {
        F(1); G(1); this.G(1.0f); base.G(1);
        Hidden(); Split(1); Local();
        void Local() {}
    }
    static void StaticRun() { F(1); F("x"); G(1); }
    void Other() { F(1); }
    void Fields() { field.H(1); Property.H(1); }
    void Typed(Mid target) { target.H(1); }
    void Shadow() { var field = new Alternative(); field.H(1); }
}
class Unknown : System.Exception {
    void Own() {} void Num(long x) {} void Num(float x) {}
    void Unsupported(object x) {}
    void Run() { Own(); Num(1); Num(1.0f); Unsupported(null); ToString(); }
    void Gen<T>(int x) {} void Gen<T>(long x) {}
    void Generic<T>(T x) {} void Constraint<T>(int x) where T : class {}
    void GenericRun() {
        Gen<string>(1); this.Gen<string>(1L); Gen<string>(1L);
        Generic<int>(1); Constraint<string>(1);
    }
}
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = Path(directory) / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}]}}), encoding='utf-8')
            index = Index(build_index(project, export))
            def calls(method):
                return [item['member'] for row in index.query('calls', method, detail=True, limit=0)
                        for item in row['items'] if item['kind'] == 'SyntaxInvocation']
            self.assertEqual(calls('N.Leaf.Run'), ['N.Base.G', 'N.Base.G', 'N.Base.G', 'N.Leaf.Local'])
            self.assertEqual(calls('N.Leaf.StaticRun'), ['N.Leaf.F', 'N.Leaf.F'])
            self.assertEqual(calls('N.Leaf.Other'), ['N.Leaf.F'])
            self.assertEqual(calls('N.Leaf.Fields'), ['N.Base.H', 'N.Base.H'])
            self.assertEqual(calls('N.Leaf.Typed'), ['N.Base.H'])
            self.assertEqual(calls('N.Leaf.Shadow'), ['N.Alternative.H'])
            self.assertEqual(calls('N.StaticCaller.Run'), ['N.Util.S', 'N.Util.S', 'N.Util.S'])
            self.assertEqual(calls('N.StaticCaller.Shadow'), [])
            self.assertEqual(calls('N.Unknown.Run'), ['N.Unknown.Num', 'N.Unknown.Num', 'N.Unknown.Own', 'N.Unknown.Unsupported'])
            self.assertEqual(calls('N.Unknown.GenericRun'), ['N.Unknown.Constraint'] + ['N.Unknown.Gen'] * 3 + ['N.Unknown.Generic'])

    def test_syntax_index_dependencies_are_packaged(self):
        root = Path(__file__).resolve().parent
        items = {item.get('Update'): item.attrib for item in ET.parse(root / 'Xanylizer.csproj').iter('None')}
        pending, seen = ['csharp_syntax_index'], set()
        while pending:
            name = pending.pop()
            path = root / (name + '.py')
            if name in seen or not path.is_file():
                continue
            seen.add(name)
            item = items.get(path.name, {})
            self.assertEqual(item.get('CopyToOutputDirectory'), 'PreserveNewest', path.name)
            self.assertEqual(item.get('CopyToPublishDirectory'), 'PreserveNewest', path.name)
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.ImportFrom) and node.module:
                    pending.append(node.module.split('.')[0])
                elif isinstance(node, ast.Import):
                    pending.extend(alias.name.split('.')[0] for alias in node.names)

    def test_explicit_instance_fields_across_partial_types(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('''global using Alias = global::N.B;
namespace N;
partial class A {
    private global::N.B field, other;
    private static global::N.B shared;
    private B unqualified;
    public B Property { get; set; }
    protected void G(long x) {} protected void G(float x) {}
    protected void Unsupported(object x) {}
}
class B { public void F(long x) {} public void F(float x) {} }
''', encoding='utf-8')
            (root / 'b.cs').write_text('''namespace N;
partial class A {
    void Run(B parameter) {
        this.field.F(1); this.other.F(-1.0f);
        this.shared.F(1); this.unqualified.F(1); this.Property.F(1); field.F(1);
        parameter.F(1);
        { B local = parameter; local.F(1); }
        var inferred = parameter; inferred.F(1);
    }
}
class Derived : A {
    void Test(B parameter, global::N.B absolute, Alias alias) {
        parameter.F(1); absolute.F(1);
        alias.F(1);
        base.G(1); base.G(-1.0f); base.ToString(); base.Unsupported(null);
    }
}
''', encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}, {'Identity': 'b.cs'}]}}),
                              encoding='utf-8')
            index = Index(build_index(project, export))
            calls = [c for c in index.query('calls', 'N.A.Run', detail=True, limit=0)[0]['items']
                     if c['kind'] == 'SyntaxInvocation']
            self.assertEqual(len(calls), 8, calls)
            derived = [c for c in index.query('calls', 'N.Derived.Test', detail=True, limit=0)[0]['items']
                       if c['kind'] == 'SyntaxInvocation']
            self.assertEqual(len(derived), 6, derived)
            self.assertEqual(index.query('stats')['references'], 19)

    def test_query_and_freshness_without_roslyn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'project'
            root.mkdir()
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = root / 'a.cs'
            code = '''namespace N;
partial class A {
    public int P { get; set; }
    void F(int x) {} void F(string x) {}
    class Nested { int field; }
    void Run() { this.Enabled(); this.F(1); System.Action a = () => this.Enabled(); }
#if FEATURE
    public void Enabled() {}
#else
    void Disabled() {}
#endif
}
'''
            source.write_bytes(codecs.BOM_UTF16_LE + code.encode('utf-16-le'))
            (root / 'b.cs').write_text('namespace N; partial class A { int other; } '
                                       'class B { void Run(global::N.A target) { target.Enabled(); } }',
                                       encoding='utf-8')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            export = Path(directory) / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                         'DefineConstants': 'FEATURE'},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}, {'Identity': 'b.cs'}]}}),
                              encoding='utf-8')
            path = build_index(project, export)
            index = Index(path)
            status = index.query('status')
            self.assertTrue(status['fresh'], status)
            self.assertFalse(status['complete'])
            self.assertEqual(status['analysis_level'], 'Syntax')
            members = index.query('members', 'N.A', limit=0, detail=True)[0]['items']
            self.assertEqual(sorted(m['name'] for m in members), ['Enabled', 'F', 'F', 'Nested', 'P', 'Run', 'other'])
            self.assertEqual(index.query('stats')['references'], 4)
            overloaded = index.query('refs', 'N.A.F', detail=True, limit=0)
            self.assertEqual(sum(len(row['items']) for row in overloaded), 1)
            refs = index.query('refs', 'N.A.Enabled', detail=True, limit=0)
            self.assertEqual(len(refs[0]['items']), 3)
            self.assertEqual(refs[0]['items'][0]['kind'], 'SyntaxInvocation')
            self.assertEqual(refs[0]['reference_confidence'], 'inferred')
            calls = index.query('calls', 'N.A.Run', detail=True, limit=0)
            self.assertEqual(calls[0]['items'][0]['member'], 'N.A.Enabled')
            calls = index.query('calls', 'N.B.Run', detail=True, limit=0)
            self.assertEqual(calls[0]['items'][0]['member'], 'N.A.Enabled')
            with self.assertRaisesRegex(ValueError, 'new directory'):
                build_index(project, export)
            self.assertEqual(build_index(project, export, replace=True), path)
            before = path.read_bytes()
            rename = Path.rename
            def fail_publish(source, destination):
                if source.name == 'index' and destination == path.parent:
                    raise OSError('publish failed')
                return rename(source, destination)
            with patch.object(Path, 'rename', fail_publish), self.assertRaisesRegex(OSError, 'publish failed'):
                build_index(project, export, replace=True)
            self.assertEqual(path.read_bytes(), before)
            extra = path.parent / 'notes.txt'
            extra.write_text('keep', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'unrecognized files'):
                build_index(project, export, replace=True)
            self.assertEqual(extra.read_text(encoding='utf-8'), 'keep')
            extra.unlink()
            index = Index(path)
            source.write_bytes(source.read_bytes().replace('Enabled'.encode('utf-16-le'), 'Changed'.encode('utf-16-le')))
            status = index.query('status')
            self.assertFalse(status['fresh'])
            self.assertIn('syntax_source_changed:a.cs', status['reasons'])

    def test_rejects_catalog_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            subprocess.run(['git', '-C', str(root), '-c', 'user.name=Test', '-c',
                            'user.email=test@example.invalid', 'commit', '--allow-empty', '-qm', 'initial'], check=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'missing.cs'}]}}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Catalog contains issues'):
                build_index(project, export)
            self.assertFalse((root / 'analysis-out' / 'python-syntax').exists())


if __name__ == '__main__':
    unittest.main()
