import unittest

from csharp_scalar_binding import (ScalarArguments, ScalarSignature, constraints_satisfied, incompatible_leading_argument,
                                   infer_external_arguments, scalar_arguments,
                                   scalar_signature, select_overload, substitute_external_parameter)
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class ScalarBindingTests(unittest.TestCase):
    def test_byte_pair_excludes_only_exact_open_dictionary_receiver(self):
        import copy, json, runpy, tempfile
        from pathlib import Path
        root = Path(__file__).parent
        fixture = root / 'tests/binding/external_byte_vector_pair_dictionary_competitor.cs.fixture'
        meta = json.loads(fixture.with_name('external_byte_vector_pair_dictionary_competitor.json').read_text())
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        dictionary = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / fixture.name
            data = path.with_name('external_byte_vector_pair_dictionary_competitor.json')
            source = fixture.read_text().replace('// call:vector','// skip')
            path.write_text(source)
            for index, value in ((0,'interface'), (1,[]), (14,None), (14,True)):
                changed = copy.deepcopy(meta)
                changed[dictionary][index] = value
                data.write_text(json.dumps(changed))
                self.assertEqual(run_case(path),1)
            changed = copy.deepcopy(meta)
            del changed[dictionary]
            data.write_text(json.dumps(changed))
            self.assertEqual(run_case(path),1)
            data.write_text(json.dumps(meta))
            for replacement in ('K[] first, K[] second', 'K first, V second',
                                'Dictionary<K,V> first, Dictionary<V,K> second',
                                'Dictionary<K,V> first, Dictionary<K,V> second = null'):
                path.write_text(source.replace('Dictionary<K,V> first, Dictionary<K,V> second',replacement))
                self.assertEqual(run_case(path),1)
            path.write_text(source.replace('namespace E {','namespace E { class Dictionary<K,V> {}'))
            self.assertEqual(run_case(path),1)
            path.write_text('using Dictionary = System.Collections.Generic.Dictionary<string,string>;\n'+source)
            self.assertEqual(run_case(path),1)
            path.write_text(source.replace('Dictionary<K,V> second) => false;',
                                           'Dictionary<K,V> second) where K : class => false;'))
            self.assertEqual(run_case(path),1)

    def test_nominal_callback_scope_collision_requires_complete_absence(self):
        import copy, json, runpy, tempfile
        from pathlib import Path
        root = Path(__file__).parent
        fixture = root / 'tests/binding/extension_scoped_external_nominal_callback_argument.cs.fixture'
        meta = json.loads(fixture.with_name('extension_scoped_external_nominal_callback_argument.json').read_text())
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / fixture.name
            data = path.with_name('extension_scoped_external_nominal_callback_argument.json')
            source = fixture.read_text().replace('// call:each','// skip')
            path.write_text(source)
            for scope_map in (None, {'WriteTo':None}, {}, {'WriteTo':['N']}, {'WriteTo':['']},
                              {'WriteTo':['Hidden.Tools','N']}):
                changed = copy.deepcopy(meta)
                changed['System.Object'][26] = scope_map
                data.write_text(json.dumps(changed))
                self.assertEqual(run_case(path),1)
            data.write_text(json.dumps(meta))
            path.write_text('using Hidden.Tools;\n'+source)
            self.assertEqual(run_case(path),1)
            path.write_text('using static Hidden.Tools.Extensions;\n'+source)
            self.assertEqual(run_case(path),1)
            path.write_text(source+'\nnamespace Other { static class E { public static void WriteTo(this object x, object y) {} } }')
            self.assertEqual(run_case(path),1)

    def test_external_list_array_argument_requires_exact_instance_vector_and_source_access(self):
        import copy
        import json
        import runpy
        import tempfile
        from pathlib import Path
        root = Path(__file__).parent
        fixture = root / 'tests/binding/external_list_instance_array_argument.cs.fixture'
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(fixture), 2)
        text = fixture.read_text().replace('// call:vector', '// skip')
        original = json.loads(fixture.with_name('external_list_instance_array_argument.json').read_text())
        definition = 'System.Collections.Generic.List' + chr(96) + '1'
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / fixture.name
            metadata = candidate.with_name('external_list_instance_array_argument.json')
            candidate.write_text(text)
            for mode in ('missing_instance', 'bad_slot', 'missing_element', 'base_collision'):
                values = copy.deepcopy(original)
                if mode == 'missing_instance':
                    values[definition] = values[definition][:49]
                elif mode == 'bad_slot':
                    values[definition][49]['ToArray'] = True
                elif mode == 'missing_element':
                    values.pop('System.IO.Stream')
                else:
                    values['System.Object'][2].append('ToArray')
                metadata.write_text(json.dumps(values))
                self.assertEqual(run_case(candidate), 2)
            metadata.write_text(json.dumps(original))
            candidate.write_text(text.replace('class Target {', 'class Target {\n'
                '    internal void Set(string where, int[] parameters) {}'))
            self.assertEqual(run_case(candidate), 2)
            candidate.write_text(text + '\nclass List<T> { public T[] ToArray() => new T[0]; }')
            self.assertEqual(run_case(candidate), 2)

    def test_rectangle_show_receiver_requires_complete_vector_and_getter_proofs(self):
        import copy
        import json
        import runpy
        import tempfile
        from pathlib import Path
        root = Path(__file__).parent
        fixture = root / 'tests/python-binding/rectangle_show_receiver.cs.fixture'
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(fixture), 1)
        text = fixture.read_text().replace('// read:tip', '// skip')
        original = json.loads(fixture.with_name('rectangle_show_receiver.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / fixture.name
            metadata = candidate.with_name('rectangle_show_receiver.json')
            candidate.write_text(text)
            for mode in ('missing_show', 'duplicate_show', 'missing_base', 'missing_getter',
                         'missing_control_method', 'missing_empty'):
                values = copy.deepcopy(original)
                if mode == 'missing_show':
                    values['ExternalDisplay.ToolTip'] = values['ExternalDisplay.ToolTip'][:48]
                elif mode == 'duplicate_show':
                    group = values['ExternalDisplay.ToolTip'][48]['Show']
                    group.append(next(row for row in group if len(row[1]) == 8 and
                                      row[1][0] == '@external::System.Drawing.Rectangle'))
                elif mode == 'missing_base':
                    values.pop('System.MarshalByRefObject')
                elif mode == 'missing_getter':
                    values['ExternalDisplay.Element'][24].pop('Rect')
                elif mode == 'missing_control_method':
                    values['System.Windows.Forms.Control'][48].pop('RectangleToScreen')
                else:
                    values['System.Drawing.Rectangle'][21].pop('Empty')
                metadata.write_text(json.dumps(values))
                self.assertEqual(run_case(candidate), 1)
            metadata.write_text(json.dumps(original))
            candidate.write_text(text.replace('void Run(ExternalDisplay.Args e) {',
                'void Run(ExternalDisplay.Args e) {\n'
                '        Rectangle RectangleToScreen(Rectangle value) => value;')
                .replace('); // skip', ');')
                .replace('ToolTip.Show(RectangleToScreen', 'ToolTip.Show( // skip\n            RectangleToScreen'))
            self.assertEqual(run_case(candidate), 1)
            candidate.write_text(text.replace('Rectangle.Empty,false,false', 'e.Element.Rect,false,false'))
            self.assertEqual(run_case(candidate), 1)
            candidate.write_text(text.replace('),0,true', '),0L,true'))
            self.assertEqual(run_case(candidate), 1)

    def test_selected_array_static_foreach_requires_exact_metadata(self):
        import copy, json, runpy, tempfile
        from pathlib import Path
        root = Path(__file__).parent
        fixture = root / 'tests/binding/extension_selected_source_static_array_foreach.cs.fixture'
        meta = json.loads(fixture.with_name('extension_selected_source_static_array_foreach.json').read_text())
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / fixture.name
            data = path.with_name('extension_selected_source_static_array_foreach.json')
            path.write_text(fixture.read_text().replace('// call:each', '// skip'))
            for key, slot, value in (('System.Array',52,{}), ('System.Array',52,{'ForEach':False}),
                                      ('System.Array',52,None), ('System.Array',15,['ForEach']),
                                      ('System.Object',2,['ForEach'])):
                changed = copy.deepcopy(meta)
                changed[key][slot] = value
                data.write_text(json.dumps(changed))
                self.assertEqual(run_case(path),5)

    def test_source_override_zero_callback_requires_complete_inherited_chain(self):
        import copy, json, runpy, tempfile
        from pathlib import Path
        root = Path(__file__).parent
        fixture = root / 'tests/binding/dictionary_source_override_zero_callback.cs.fixture'
        meta = json.loads(fixture.with_name('dictionary_source_override_zero_callback.json').read_text())
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / fixture.name
            data = path.with_name('dictionary_source_override_zero_callback.json')
            source = fixture.read_text().replace('// call:visit', '// skip')
            path.write_text(source)
            for name in ('System.IO.MemoryStream', 'System.IO.Stream'):
                modified = copy.deepcopy(meta)
                modified[name][41].pop('Dispose')
                data.write_text(json.dumps(modified))
                self.assertEqual(run_case(path), 2)
            modified = copy.deepcopy(meta)
            modified['System.IO.Stream'][41]['Dispose'] = [1]
            data.write_text(json.dumps(modified))
            self.assertEqual(run_case(path), 2)
            modified = copy.deepcopy(meta)
            modified['System.IO.MemoryStream'][41]['Dispose'] = [0, 1]
            data.write_text(json.dumps(modified))
            self.assertEqual(run_case(path), 2)
            data.write_text(json.dumps(meta))
            for declaration in ('protected override void Dispose(bool disposing = false)',
                                'protected new void Dispose(bool disposing)',
                                'protected override void Dispose(bool disposing)'):
                replaced = source.replace('protected override void Dispose(bool disposing)', declaration)
                if declaration == 'protected override void Dispose(bool disposing)':
                    replaced = replaced.replace('class Model : MemoryStream, IDisposable {',
                                                'class Model : MemoryStream, IDisposable { public void Dispose(int value) {}')
                path.write_text(replaced)
                self.assertEqual(run_case(path), 2)

    def test_overloaded_capture_callback_requires_complete_object_exclusion(self):
        import copy, json, runpy, tempfile
        from pathlib import Path
        root = Path(__file__).parent
        fixture = root / 'tests/binding/extension_array_overloaded_capture_callback.cs.fixture'
        meta = json.loads(fixture.with_name('extension_array_overloaded_capture_callback.json').read_text())
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / fixture.name
            data = path.with_name('extension_array_overloaded_capture_callback.json')
            path.write_text(fixture.read_text().replace('// call:array', '// skip'))
            for signature in (['object'], ['object', 'int'], [], ['string']):
                modified = copy.deepcopy(meta)
                modified['System.Data.DataRow'][11]['IsNull'][1].append(signature)
                data.write_text(json.dumps(modified))
                self.assertEqual(run_case(path), 1)
            modified = copy.deepcopy(meta)
            modified['System.Data.DataRow'][11].pop('IsNull')
            data.write_text(json.dumps(modified))
            self.assertEqual(run_case(path), 1)

    def test_named_tuple_parallel_receiver_requires_exact_result_and_index(self):
        import copy
        import json
        import runpy
        import tempfile
        from pathlib import Path
        root = Path(__file__).parent
        fixture = root / 'tests/binding/source_named_tuple_list_parallel.cs.fixture'
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        text = fixture.read_text()
        for marker in ('// read:id', '// read:path', '// read:kind', '// write:path'):
            text = text.replace(marker, '// skip')
        original = json.loads(fixture.with_name('source_named_tuple_list_parallel.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / fixture.name
            metadata = candidate.with_name('source_named_tuple_list_parallel.json')
            candidate.write_text(text)
            for mode in ('missing_parallel', 'ambiguous_parallel', 'missing_index', 'missing_count', 'missing_tuple'):
                values = copy.deepcopy(original)
                if mode == 'missing_parallel':
                    values['System.Threading.Tasks.Parallel'] = values['System.Threading.Tasks.Parallel'][:45]
                elif mode == 'ambiguous_parallel':
                    group = values['System.Threading.Tasks.Parallel'][45]['For']
                    group.append(group[0])
                elif mode == 'missing_index':
                    values['System.Collections.Generic.List' + chr(96) + '1'][17] = None
                elif mode == 'missing_count':
                    values['System.Collections.Generic.List' + chr(96) + '1'][4].pop('Count')
                else:
                    values.pop('System.ValueTuple' + chr(96) + '5')
                metadata.write_text(json.dumps(values))
                self.assertEqual(run_case(candidate), 4)
            metadata.write_text(json.dumps(original))
            candidate.write_text(text.replace('Parallel.For(0,list.Count', 'Parallel.For(0L,list.Count'))
            self.assertEqual(run_case(candidate), 4)
            candidate.write_text(text.replace('class Consumer {', 'class Consumer {\n'
                '    private object Load(int day, string folder, bool optional = false) => null;'))
            self.assertEqual(run_case(candidate), 4)

    def test_dictionary_struct_key_assignment_requires_exact_writable_slot_and_projection(self):
        import runpy, tempfile, json
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        fixture = root / 'tests/binding/dictionary_struct_key_assignment_callback.cs.fixture'
        meta = json.loads(fixture.with_name('dictionary_struct_key_assignment_callback.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / fixture.name
            data = path.with_name('dictionary_struct_key_assignment_callback.json')
            source = fixture.read_text().replace('// call:visit', '// skip').replace('// write:id','')
            data.write_text(json.dumps(meta))
            for replacement in ('public object Id {get;set;}','public Guid Id {get;private set;}',
                                'public Guid Id {get;}'):
                path.write_text(source.replace('public Guid Id {get;set;}',replacement))
                self.assertEqual(run_case(path),1)
            path.write_text(source)
            meta['System.Collections.Generic.Dictionary' + chr(96) + '2'][27].pop('DictionaryKeys')
            data.write_text(json.dumps(meta))
            self.assertEqual(run_case(path),1)

    def test_reflection_filter_requires_exact_extension_and_member_metadata(self):
        import runpy, tempfile, json
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        fixture = root / 'tests/binding/reflection_attribute_filtered_out_foreach.cs.fixture'
        meta = json.loads(fixture.with_name('reflection_attribute_filtered_out_foreach.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / fixture.name
            data = path.with_name('reflection_attribute_filtered_out_foreach.json')
            source = fixture.read_text()
            # Without exact materialization, the call is unresolved, but
            # the separately declared explicit out type remains visible.
            path.write_text(source.replace('// call:find','// skip'))
            for key, slot, method in (('System.Reflection.MemberInfo',5,'GetCustomAttributes'),
                                      ('System.Linq.Enumerable',31,'Any'),
                                      ('System.Linq.Enumerable',31,'Where'),
                                      ('System.Linq.Enumerable',31,'ToArray')):
                modified = json.loads(json.dumps(meta))
                modified[key][slot].pop(method)
                data.write_text(json.dumps(modified))
                self.assertEqual(run_case(path),3)
            data.write_text(json.dumps(meta))
            path.write_text(source.replace('// call:find','// skip').replace('!prop.GetCustomAttributes','prop.GetCustomAttributes'))
            self.assertEqual(run_case(path),3)
            # The narrower embedded foreach proof handles only &&, not
            # a disjunction or false/alternative branch.
            path.write_text(source.replace('&& record.OwnerId','|| record.OwnerId').replace('// read:owner','// skip').replace('// write:field','// skip'))
            self.assertEqual(run_case(path),3)

    def test_reflection_attribute_result_requires_complete_constraints_and_candidates(self):
        import copy
        import json
        import runpy
        import tempfile
        from pathlib import Path
        root = Path(__file__).parent
        fixture = root / 'tests/binding/reflection_attribute_callback_result.cs.fixture'
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        text = fixture.read_text().replace('// read:category', '// skip').replace('// read:title', '// skip')
        original = json.loads(fixture.with_name('reflection_attribute_callback_result.json').read_text())
        declaration = 'System.Reflection.CustomAttributeExtensions'
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / fixture.name
            metadata = candidate.with_name('reflection_attribute_callback_result.json')
            candidate.write_text(text)
            for mode in ('missing', 'constraint', 'extra', 'unknown_ancestry'):
                values = copy.deepcopy(original)
                if mode == 'missing':
                    values[declaration] = values[declaration][:42]
                elif mode == 'constraint':
                    group = values[declaration][42]['GetCustomAttribute']
                    row = next(row for row in group if row[:2] == [1, '$0:Attribute'])
                    row[1] = '$0'
                elif mode == 'extra':
                    values['System.Object'][29]['GetCustomAttribute'].append(
                        'System.Reflection|System.Reflection.CustomAttributeExtensions')
                else:
                    values.pop('System.Reflection.ParameterInfo')
                metadata.write_text(json.dumps(values))
                self.assertEqual(run_case(candidate), 3)
            metadata.write_text(json.dumps(original))
            # Generic result must really satisfy the source Attribute
            # constraint, not merely be a declared class.
            candidate.write_text(text.replace('class LabelAttribute : Attribute', 'class LabelAttribute'))
            self.assertEqual(run_case(candidate), 3)

    def test_explicit_typed_query_requires_identity_projection_and_complete_metadata(self):
        import runpy, tempfile, json
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        positive = root / 'tests/binding/typed_datarow_query_explicit_extension.cs.fixture'
        meta = json.loads(positive.with_name('typed_datarow_query_explicit_extension.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / positive.name
            data = path.with_name('typed_datarow_query_explicit_extension.json')
            source = positive.read_text().replace('// call:list', '// skip')
            path.write_text(source.replace('select row;', 'select row["Qty"];'))
            data.write_text(json.dumps(meta))
            self.assertEqual(run_case(path), 1)
            path.write_text(source)
            for key, slot, method in (('System.Convert',37,'ToInt32'),
                                      ('System.Linq.Enumerable',30,'Cast'),
                                      ('System.Linq.Enumerable',31,'Where')):
                modified = json.loads(json.dumps(meta))
                modified[key][slot].pop(method)
                data.write_text(json.dumps(modified))
                self.assertEqual(run_case(path), 1)

    def test_source_list_enum_selector_requires_unique_shape_and_cli_inventory(self):
        import json
        import runpy
        import tempfile
        from pathlib import Path
        root = Path(__file__).parent
        fixture = root / 'tests/binding/source_list_enum_selector.cs.fixture'
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        text = fixture.read_text().replace('// call:map', '// skip').replace('// read:id', '// skip')
        original = json.loads(fixture.with_name('source_list_enum_selector.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / fixture.name
            metadata = candidate.with_name('source_list_enum_selector.json')
            candidate.write_text(text)
            import copy
            for missing in ('System.Func' + chr(96) + '2', 'System.Collections.Generic.List' + chr(96) + '1'):
                values = copy.deepcopy(original)
                values.pop(missing)
                metadata.write_text(json.dumps(values))
                self.assertEqual(run_case(candidate), 4)
            values = copy.deepcopy(original)
            values['System.Object'][22] = ['Map']
            metadata.write_text(json.dumps(values))
            self.assertEqual(run_case(candidate), 4)
            metadata.write_text(json.dumps(original))
            # Unsupported optional competing overload cannot be excluded
            # by merely counting the supplied arguments.
            candidate.write_text(text.replace('static class Helpers {', 'static class Helpers {\n'
                '        public static int Map<T>(this List<T> source, Func<T,Status> key, int count = 0) => 0;'))
            self.assertEqual(run_case(candidate), 4)

    def test_explicit_dictionary_datatable_extension_rejects_unknown_cli_collision_and_wrong_slot(self):
        import runpy, tempfile, json
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        positive = root / 'tests/binding/explicit_generic_dictionary_datatable_getter.cs.fixture'
        metadata = json.loads(positive.with_name('explicit_generic_dictionary_datatable_getter.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / positive.name
            meta = path.with_name('explicit_generic_dictionary_datatable_getter.json')
            source = positive.read_text().replace('// call:list','// skip')
            path.write_text(source)
            changed = json.loads(json.dumps(metadata))
            changed['System.Object'][29]['ToList'].append('System.Linq|Unknown.Extensions|?')
            meta.write_text(json.dumps(changed))
            self.assertEqual(run_case(path),1)
            meta.write_text(json.dumps(metadata))
            path.write_text(source.replace('ToList<Record>()','ToList<int>()'))
            self.assertEqual(run_case(path),1)

    def test_keyed_property_selector_rejects_hidden_instance_method_and_unknown_cli_candidates(self):
        import runpy, tempfile, json
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/keyed_collection_property_selector_guards.cs.fixture'),1)
        positive = root / 'tests/binding/keyed_collection_property_selector.cs.fixture'
        metadata = json.loads(positive.with_name('keyed_collection_property_selector.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / positive.name
            path.write_text(positive.read_text().replace('// read:descriptor','// skip'))
            obj = metadata['System.Object']
            obj[29]['Select'].append(None)
            path.with_name('keyed_collection_property_selector.json').write_text(json.dumps(metadata))
            self.assertEqual(run_case(path),1)

    def test_foreach_source_string_vector_requires_exact_same_element_getters(self):
        import json
        import runpy
        import tempfile
        from pathlib import Path
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        fixture = root / 'tests/binding/foreach_source_string_vector_overload.cs.fixture'
        source = fixture.read_text(encoding='utf-8').replace(
            'public string Key { get; set; }', 'public string Key { get; set; } // target:key').replace(
            'public byte[] Data { get; set; }', 'public byte[] Data { get; set; } // target:data')
        metadata = json.loads(fixture.with_name('foreach_source_string_vector_overload.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'foreach_guard.cs.fixture'
            info = case.with_name('foreach_guard.json')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source, encoding='utf-8')
            self.assertEqual(run_case(case), 1)
            # Two independently known reads are not permission to infer
            # incompatible/reversed or cross-variable overload arguments.
            for bad in (
                source.replace('byte[] Data', 'int[] Data'),
                source.replace('row.Key, row.Data', 'row.Data, row.Key'),
                source.replace('if (row.Data != null)', 'foreach (var other in rows)').replace('row.Key, row.Data', 'row.Key, other.Data'),
            ):
                case.write_text(bad.replace('// call:array', '// read:key,data'), encoding='utf-8')
                self.assertEqual(run_case(case), 1)
            # No complete generic ancestry, no nominal element proof.
            metadata.pop('System.Collections.Generic.IEnumerable`1')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source.replace('// call:array', '// read:key,data'), encoding='utf-8')
            self.assertEqual(run_case(case), 1)

    def test_same_name_clr_type_calls_require_exact_instance_only_groups(self):
        import runpy, tempfile, json
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        positive = root / 'tests/binding/same_name_clr_type_value_calls.cs.fixture'
        metadata = json.loads(positive.with_name('same_name_clr_type_value_calls.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / positive.name
            path.write_text(positive.read_text().replace('// read:type','// skip'))
            for invalid in ('missing', 'ambiguous'):
                altered = json.loads(json.dumps(metadata))
                if invalid == 'missing':
                    altered['System.Type'][11] = {}
                    altered['System.Type'][5] = {}
                else:
                    altered['System.Type'][11]['IsInstanceOfType'][1].append(['string'])
                    altered['System.Type'][5]['GetProperties'][1].append(['object'])
                path.with_name('same_name_clr_type_value_calls.json').write_text(json.dumps(altered))
                self.assertEqual(run_case(path),4)

    def test_keyed_collection_inherited_numeric_result_requires_complete_metadata_and_inapplicable_direct_group(self):
        import runpy, tempfile, json
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/keyed_collection_numeric_indexer_guards.cs.fixture'), 2)
        positive = root / 'tests/binding/keyed_collection_numeric_indexer_local.cs.fixture'
        metadata = json.loads(positive.with_name('keyed_collection_numeric_indexer_local.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / positive.name
            path.write_text(positive.read_text().replace('// read:entryflags','// skip').replace('// read:tableflags','// skip'))
            for key, slot in (('System.Collections.ObjectModel.KeyedCollection' + chr(96) + '2',9),
                              ('System.Collections.ObjectModel.Collection' + chr(96) + '1',17)):
                altered = json.loads(json.dumps(metadata))
                altered[key][slot] = None
                path.with_name('keyed_collection_numeric_indexer_local.json').write_text(json.dumps(altered))
                self.assertEqual(run_case(path),2)

    def test_local_function_static_getter_abstains_on_captured_or_shadowed_receiver(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/local_function_static_getter_guards.cs.fixture'), 3)

    def test_array_length_requires_metadata_and_nonconstant_intrinsic_receiver(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/declared_array_length_guards.cs.fixture'), 4)

    def test_open_pair_slot_requires_exact_getter_and_complete_own_group(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/open_pair_class_slot_guards.cs.fixture'), 3)


    def test_class_slot_forwarding_requires_exact_class_constraint_and_group(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/class_slot_instance_forwarding_guards.cs.fixture'), 4)


    def test_using_resource_parameter_vector_rejects_body_unknown_and_local(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/using_resource_parameter_vector_guards.cs.fixture'), 3)


    def test_named_bool_identity_requires_unique_exact_slot(self):
        from csharp_scalar_binding import exact_named_bool_identity_winner
        args = ScalarArguments(['bool'], ['row'])
        exact = ScalarSignature(['@global::N.Count', 'bool'], ['count', 'row'], [True, True])
        nominal = ScalarSignature(['@external::System.Data.DataRow'], ['row'], [False])
        required = ScalarSignature(['string', 'bool'], ['text', 'row'], [False, True], modes=['ref', ''])
        duplicate = ScalarSignature(['bool', 'bool'], ['row', 'log'], [True, True])
        self.assertEqual(exact_named_bool_identity_winner(args, [1, 2, 3], {1: exact, 2: nominal, 3: required}), 1)
        self.assertIsNone(exact_named_bool_identity_winner(args, [1, 2], {1: exact, 2: duplicate}))
        self.assertIsNone(exact_named_bool_identity_winner(args, [1, 2], {1: exact, 2: None}))
        self.assertIsNone(exact_named_bool_identity_winner(args, [1, 2], {1: exact, 2: ScalarSignature(
            ['bool'], ['row'], [False], modes=['in'])}))
        self.assertIsNone(exact_named_bool_identity_winner(ScalarArguments(['bool'], [None]), [1], {1: exact}))

    def test_named_bool_callback_does_not_guess_captured_argument(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/named_bool_callback_guards.cs.fixture'), 2)


    def test_declared_params_forwarding_rejects_unproved_indexer_constraint_and_array(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/declared_params_normal_forwarding_guards.cs.fixture'), 3)


    def test_unconstrained_explicit_slot_rejects_stronger_constraint_and_unproved_group(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/unconstrained_explicit_lexical_slot_guards.cs.fixture'), 4)

    def test_source_external_identity_and_alias_capture_fail_closed(self):
        import json, runpy, tempfile
        from pathlib import Path
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        original = root / 'tests/binding/source_external_base_identity_argument.cs.fixture'
        source = original.read_text()
        metadata = json.loads(original.with_name('source_external_base_identity_argument.json').read_text())
        skipped = source.replace('// call:widget', '// skip')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'negative.cs.fixture'
            companion = case.with_name('negative.json')
            companion.write_text(json.dumps(metadata))
            case.write_text(source.replace('new Action(() =>', 'new Action(static () =>').replace('                    Expand(target); // call:widget', '                    Expand(target); // skip'))
            self.assertEqual(run_case(case), 2)
            case.write_text(skipped.replace('Widget field = new Widget();', 'dynamic field;'))
            self.assertEqual(run_case(case), 2)
            case.write_text(skipped)
            metadata.pop('System.Exception')
            companion.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case), 2)

    def test_open_constructor_caller_rejects_unknown_constraint_group_and_capture(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/open_constructor_caller_nominal_guards.cs.fixture'), 4)

    def test_foreach_collection_generic_argument_rejects_body_and_value_shadow(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/foreach_collection_scoped_generic_guards.cs.fixture'), 3)

    def test_qualified_nameof_does_not_bind_shadowed_or_ambiguous_source_type(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/qualified_nameof_source_property_guards.cs.fixture'), 4)

    def test_exact_source_ref_identity_requires_complete_ordinary_and_ref_slots(self):
        from csharp_scalar_binding import exact_source_ref_identity_winner
        definition = 'System.Collections.Generic.List' + chr(96) + '1'
        bindings = ReceiverBindings(['N.Result', 'N.Other'], external_types={
            definition: ('class', ('System.Object',), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), '')})
        bindings.classes.update(('N.Result', 'N.Other'))
        ref = '@global::N.Result'
        seq = '@external::' + definition + '<#string>'
        args = ScalarArguments(['string', ref], [None, None], [], ['', 'ref'])
        def sig(value, result=ref, modes=('', 'ref'), **kwargs):
            return ScalarSignature([value, result], ['value', 'result'], [False, False],
                                   modes=modes, **kwargs)
        def choose(rows, arguments=args):
            return exact_source_ref_identity_winner(arguments, list(rows), rows, bindings)
        self.assertEqual(choose({1: sig('string'), 2: sig(seq)}), 1)
        self.assertEqual(choose({1: sig('string'), 2: sig(seq)},
                                ScalarArguments([seq, ref], [None, None], [], ['', 'ref'])), 2)
        self.assertIsNone(choose({1: sig('string'), 2: None}))
        self.assertIsNone(choose({1: sig('string'), 2: sig('string')}))
        self.assertIsNone(choose({1: sig('string'), 2: sig(seq, '@global::N.Other')}))
        self.assertIsNone(choose({1: sig('string'), 2: sig(seq, modes=('', 'out'))}))
        self.assertIsNone(choose({1: sig('string'), 2: sig(seq, generic_arity=1)}))
        self.assertIsNone(choose({1: sig('string'), 2: sig('@external::Missing.Type')}))
        self.assertIsNone(choose({1: sig('string'), 2: sig(seq)},
                                 ScalarArguments(['string', ref], [None, None], [], ['', 'in'])))

    def test_named_generic_predicate_does_not_publish_ambiguous_or_unproved_context(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/named_generic_predicate_guards.cs.fixture'), 6)

    def test_inferred_source_alias_and_hidden_external_getter_guards(self):
        import runpy
        from pathlib import Path
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/inferred_source_local_nominal_argument_guards.cs.fixture'), 3)

    def test_open_caller_forwarding_requires_exact_unambiguous_target_signature(self):
        owner, target, data = 'N.Parent', 'N.Service', 'N.Filter'
        values = ['object', 'string',
                  '@external::System.Linq.Expressions.Expression`1<external::System.Func`2<#~0,#bool>>',
                  '@global::N.Filter']
        bindings = ReceiverBindings([owner, target, data])
        bindings.classes.update((owner, target, data))
        bindings.kinds.update({name: 'class' for name in bindings.classes})
        args = ScalarArguments(values, [None] * 4, ('!caller',))
        args.caller_generic_constraint = (0, 'class', False)
        args.caller_generic_forwarding = target

        def signature(types=values, constraint=(0, 'class', False)):
            return ScalarSignature(types, ['value', 'name', 'expression', 'filter'], [True] * 4,
                                   generic_arity=1, constraints=[constraint])
        self.assertEqual(select_overload(args, [1], {1: signature()}, bindings=bindings, declaring=target), 1)
        self.assertIsNone(select_overload(args, [1], {1: signature()}, bindings=bindings, declaring=owner))
        self.assertIsNone(select_overload(args, [1, 2], {1: signature(), 2: signature()},
                                          bindings=bindings, declaring=target))
        self.assertIsNone(select_overload(args, [1], {1: signature(constraint=(0, 'class', True))},
                                          bindings=bindings, declaring=target))
        self.assertIsNone(select_overload(args, [1], {1: signature([*values[:2], 'object', values[3]])},
                                          bindings=bindings, declaring=target))
        self.assertIsNone(select_overload(args, [1], {1: None}, bindings=bindings, declaring=target))
    def test_closed_generic_class_identity_requires_invariant_complete_group(self):
        from csharp_scalar_binding import exact_closed_generic_class_identity_winner
        definition = 'System.Collections.Generic.List' + chr(96) + '1'
        bindings = ReceiverBindings(['N.Consumer', 'N.Consumer+Item'], external_types={
            definition: ('class', ('System.Object',), frozenset(), ''),
            'System.Exception': ('class', ('System.Object',), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), '')})
        bindings.kinds['N.Consumer+Item'] = 'class'
        a = '@external::' + definition + '<external::System.Exception>'
        b = '@external::' + definition + '<global::N.Consumer.Item>'
        def sig(value, scalar='int', **kwargs):
            return ScalarSignature([value, scalar], ['values', 'status'], [False, False], **kwargs)
        def select(args, signatures):
            return exact_closed_generic_class_identity_winner(args, list(signatures), signatures, bindings)
        known = {1: sig(a), 2: sig(b)}
        self.assertEqual(select([a, 'int'], known), 1)
        self.assertEqual(select([b, 'int'], known), 2)
        self.assertIsNone(select([a, 'int'], {1: sig(a), 2: None}))
        self.assertIsNone(select([a, 'int'], {1: sig(a), 2: sig(a)}))
        self.assertIsNone(select([a, 'int'], {1: sig(a), 2: sig(b, 'long')}))
        self.assertIsNone(select([a, 'int'], {1: sig(a), 2: sig(b, generic_arity=1)}))
        self.assertIsNone(select([a, 'int'], {1: sig(a), 2: sig(b, params=True)}))
        self.assertIsNone(select(['dynamic', 'int'], known))
        self.assertIsNone(select([a, 'int'], {1: sig(a), 2: sig(b.replace('global::N.Consumer.Item', 'global::Unknown'))}))
        self.assertIsNone(select(ScalarArguments([a, 'int'], ['values', None], [], ['', '']), known))
        original = bindings.external_types[definition]
        bindings.external_types[definition] = ('interface', (), frozenset(), '')
        self.assertIsNone(select([a, 'int'], known))
        bindings.external_types[definition] = ('class', ('System.MulticastDelegate',), frozenset(), '')
        self.assertIsNone(select([a, 'int'], known))
        bindings.external_types[definition] = original
        bindings.types.add(definition)
        self.assertIsNone(select([a, 'int'], known))
    def test_clr_string_alias_requires_exact_framework_identity(self):
        from csharp_scalar_binding import value_type
        from types import SimpleNamespace
        node = SimpleNamespace(type='identifier')
        info = ('class', ('System.Object',), frozenset(), '')
        bindings = SimpleNamespace(value_type=lambda *args: '@external::System.String',
                                   external_types={'System.String': info}, types=set())
        call = lambda: value_type(node, b'', 'utf-8', bindings, 'N.Consumer', None, {})
        self.assertEqual(call(), 'string')
        bindings.external_types.clear()
        self.assertEqual(call(), '@external::System.String')
        bindings.external_types['System.String'] = ('class', ('Other.Base',), frozenset(), '')
        self.assertEqual(call(), '@external::System.String')
        bindings.external_types['System.String'] = info
        bindings.types.add('System.String')
        self.assertEqual(call(), '@external::System.String')
        bindings.value_type = lambda *args: '@global::N.String'
        self.assertEqual(call(), '@global::N.String')

    def test_scoped_named_explicit_generic_creation_argument_requires_closed_nominal_types(self):
        owner, model, filter_type = 'N.Caller', 'N.Model', 'N.Filter'
        for expression, expected in (
                ('new Model().Find<Model>(filter: new Filter())', ['@global::N.Filter']),
                ('new Model().Find<Model>(filter: new Filter { Name = outer.ToString() })', ['@global::N.Filter']),
                ('new Model().Find<Model>(filter: unknown)', None),
                ('new Model().Find<Unknown>(filter: new Filter())', None),
                ('new Unknown().Find<Model>(filter: new Filter())', None),
                ('new Model().Find<Model>(filter: new Unknown())', None),
                ('receiver.Find<Model>(filter: new Filter())', None)):
            with self.subTest(expression=expression):
                raw = ('namespace N { class Caller { void Read() { for(int outer=0;outer<1;outer++) { ' +
                       expression + '; } } } }').encode()
                codec, tree = parse_source(raw)
                method = invocation = None
                pending = [tree.root_node]
                while pending:
                    node = pending.pop()
                    if node.type == 'method_declaration':
                        method = node
                    if node.type == 'invocation_expression' and raw[node.start_byte:node.end_byte].startswith(expression.encode()):
                        invocation = node
                    pending.extend(node.named_children)
                bindings = ReceiverBindings([owner, model, filter_type])
                bindings.classes.update((owner, model, filter_type))
                bindings.kinds.update({name: 'class' for name in bindings.classes})
                args = scalar_arguments(invocation, method, raw, codec, bindings, owner, bindings.aliases(tree, raw, codec))
                self.assertEqual(args, expected)
                if expected:
                    self.assertEqual(args.names, ['filter'])
                    self.assertEqual(list(args.type_arguments), ['@global::N.Model'])

    def test_source_external_getter_rejects_hidden_source_method(self):
        data = ('class', ('System.Object',), frozenset({'Value'}), '', {'Value': 'int'})
        bindings = ReceiverBindings(['N.Widget'], external_types={
            'Lib.Base': data, 'System.Object': ('class', (), frozenset(), '')})
        bindings.classes.add('N.Widget')
        bindings.base_types.add('N.Widget')
        bindings.bases['N.Widget'] = ('N.Widget', 'external::Lib.Base')
        self.assertEqual(bindings.source_class_external_getter('N.Widget', 'Value', 'N.Widget'), ('N.Widget', '#int'))
        bindings.method_returns['N.Widget', 'Value'] = None
        self.assertIsNone(bindings.source_class_external_getter('N.Widget', 'Value', 'N.Widget'))

    def test_same_external_value_requires_exact_instance_member_evidence(self):
        data = ('class', ('System.Object',), frozenset({'Start', 'Changed', 'Static', 'Unknown'}), '')
        data = data + ({}, {}, (), (None, ()), {}, None, None, {}, frozenset({'Start'}), None, False, frozenset(), None, None, {'Changed': 'Lib.Handler'})
        bindings = ReceiverBindings(['N.C'], external_types={
            'Lib.Timer': data, 'System.Object': ('class', (), frozenset(), '')})
        value = ('N.C', 'global::Lib.Timer')
        qualifier = ('N.C', 'external::Lib.Timer')
        self.assertTrue(bindings.same_external_value_member(value, qualifier, 'Start', True, 0))
        self.assertTrue(bindings.same_external_value_member(value, qualifier, 'Changed'))
        self.assertFalse(bindings.same_external_value_member(value, qualifier, 'Start', True, 1))
        self.assertFalse(bindings.same_external_value_member(value, qualifier, 'Start', True, None))
        self.assertFalse(bindings.same_external_value_member(value, qualifier, 'Static', True, 0))
        self.assertFalse(bindings.same_external_value_member(value, qualifier, 'Unknown'))
        self.assertFalse(bindings.same_external_value_member(value, ('N.C', 'global::Lib.Other'), 'Start', True, 0))
        self.assertFalse(bindings.same_external_value_member(value, qualifier, 'Changed', True, 0))

    def test_static_cast_list_member_requires_compatible_operand_and_no_instance_hiding(self):
        import json
        from pathlib import Path
        raw = b"""namespace Demo { class Caller {
            void Run() { _ = ((Host)Registry.Current).Entries; }
        } }"""
        codec, tree = parse_source(raw)
        pending, method, cast, chain = [tree.root_node], None, None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'cast_expression':
                cast = node
            if node.type == 'member_access_expression' and raw[node.start_byte:node.end_byte].endswith(b'.Entries'):
                chain = node
            pending.extend(node.named_children)
        external = json.loads((Path(__file__).parent / 'tests/binding/linq_static_cast_collection_member.json').read_text())
        external = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                    for name, (kind, bases, members, indexer, *rest) in external.items()}
        caller, host, registry, item, other = 'Demo.Caller', 'Demo.Host', 'Demo.Registry', 'Demo.Item', 'Demo.Other'
        b = ReceiverBindings([caller, host, registry, item, other], external_types=external)
        b.classes.update((caller, host, registry, item, other))
        b.kinds.update({name:'class' for name in b.classes})
        aliases = b.aliases(tree, raw, codec)
        current = registry, 'Current'
        b.scalar_members[current] = ('@global::Demo.Other', True, True, True, True, False)
        self.assertIsNone(b.explicit_source_cast_reference(cast, method, caller, raw, codec, aliases))
        b.scalar_members[current] = ('object', True, True, True, True, False)
        self.assertEqual(b.resolve(b.explicit_source_cast_reference(cast, method, caller, raw, codec, aliases)), host)
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        b.scalar_members[host, 'Entries'] = ('@external::' + list_name + '<global::Demo.Item>', False, True, True, True, False)
        def collection():
            return b.source_collection_member_root(chain, method, caller, raw, codec, aliases, 'OrderBy')
        self.assertEqual(collection(), ('type', (caller, 'global::Demo.Item[]')))
        info = external[list_name]
        external[list_name] = info[:2] + (frozenset({'OrderBy'}),) + info[3:]
        self.assertIsNone(collection())

    def test_ienumerable_source_group_key_requires_exact_string_key_and_no_instance_collision(self):
        import json
        from pathlib import Path
        raw = b"""namespace Demo { class Caller { void Run() {
            _ = Registry.Current.AllItems;
            G(x => x.Name.Substring(0, x.Name.IndexOf('.')));
            G(x => x.Name.Substring(0, x.Rank));
            G(x => x.Name.Substring(0, x.Name.IndexOf(1)));
        } } }"""
        codec, tree = parse_source(raw)
        pending, method, collection, selectors = [tree.root_node], None, None, []
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'member_access_expression' and raw[node.start_byte:node.end_byte] == b'Registry.Current.AllItems':
                collection = node
            if node.type == 'lambda_expression':
                selectors.append(node)
            pending.extend(reversed(node.named_children))
        external = json.loads((Path(__file__).parent / 'tests/binding/linq_ienumerable_source_groupby.json').read_text())
        external = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                    for name, (kind, bases, members, indexer, *rest) in external.items()}
        caller, registry, item = 'Demo.Caller', 'Demo.Registry', 'Demo.Item'
        b = ReceiverBindings([caller, registry, item], external_types=external)
        b.classes.update((caller, registry, item))
        b.kinds.update({name:'class' for name in b.classes})
        b.scalar_members[item, 'Name'] = ('string', False, True, True, True, False)
        b.scalar_members[item, 'Rank'] = ('int', False, True, True, True, False)
        b.scalar_members[registry, 'Current'] = ('@global::Demo.Registry', True, True, True, True, False)
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        b.scalar_members[registry, 'AllItems'] = ('@external::' + enumerable + '<global::Demo.Item>', False, True, True, True, False)
        aliases = b.aliases(tree, raw, codec)
        reference = caller, 'global::Demo.Item'
        self.assertEqual([b.linq_group_string_key((selector, True), reference, caller, raw, codec) for selector in selectors],
                         [True, False, False])
        self.assertEqual(b.source_collection_member_root(collection, method, caller, raw, codec, aliases, 'GroupBy'),
                         ('type', (caller, 'global::Demo.Item[]')))
        info = external[enumerable]
        external[enumerable] = info[:2] + (frozenset({'GroupBy'}),) + info[3:]
        self.assertIsNone(b.source_collection_member_root(collection, method, caller, raw, codec, aliases, 'GroupBy'))

    def test_class_slot_property_constraint_rejects_ambiguous_noninterface_and_inherited_interfaces(self):
        raw = b"""namespace N {
            interface I { }
            interface Other { }
            class Base { }
            class Holder<T, U, V> where T : I where U : I, Other where V : Base { }
        }"""
        codec, tree = parse_source(raw)
        owner, interface, other, base = 'N.Holder`3', 'N.I', 'N.Other', 'N.Base'
        b = ReceiverBindings([owner, interface, other, base])
        b.classes.update((owner, base))
        b.kinds.update({owner:'class', base:'class', interface:'interface', other:'interface'})
        b.type_parameters[owner] = ('T', 'U', 'V')
        pending, declaration = [tree.root_node], None
        while pending:
            node = pending.pop()
            if node.type == 'class_declaration' and b'Holder' in raw[node.start_byte:node.end_byte]:
                declaration = node
            pending.extend(node.named_children)
        b.add_class_interface_constraints(owner, declaration, raw, codec, {})
        def actual(slot, caller=owner):
            return b.constrained_interface_member_receiver(('type', (owner, '!' + slot)), caller)
        self.assertEqual(actual('T'), interface)
        self.assertIsNone(actual('U'))
        self.assertIsNone(actual('V'))
        self.assertIsNone(actual('T', base))
        b.base_types.add(interface)
        self.assertIsNone(actual('T'))

    def test_noarg_linq_bag_result_requires_exact_ancestry_and_no_competing_members(self):
        import json
        from pathlib import Path
        raw = b"""using System.Linq; using System.Collections.Concurrent; namespace Demo {
            class Caller { void Run(ConcurrentBag<Item> values) {
                _ = values.FirstOrDefault();
                _ = values.FirstOrDefault(null);
            } }
        }"""
        codec, tree = parse_source(raw)
        external = json.loads((Path(__file__).parent / 'tests/binding/linq_noarg_conditional_bag_getter.json').read_text())
        external = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                    for name, (kind, bases, members, indexer, *rest) in external.items()}
        caller, item = 'Demo.Caller', 'Demo.Item'
        b = ReceiverBindings([caller, item], external_types=external)
        b.classes.update((caller, item))
        b.kinds.update({caller: 'class', item: 'class'})
        aliases = b.aliases(tree, raw, codec)
        pending, calls, method = [tree.root_node], [], None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        def actual(call):
            return b.linq_element_result(call, method, caller, raw, codec, aliases)
        self.assertEqual(actual(calls[0]), (caller, 'global::Demo.Item'))
        self.assertIsNone(actual(calls[1]))
        b.linq_methods.add('FirstOrDefault')
        self.assertIsNone(actual(calls[0]))
        b.linq_methods.clear()
        name = 'System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1'
        info = external[name]
        external[name] = info[:2] + (frozenset({'FirstOrDefault'}),) + info[3:]
        self.assertIsNone(actual(calls[0]))
        external[name] = info[:7]
        self.assertIsNone(actual(calls[0]))

    def test_secondary_ordering_requires_exact_string_comparer_and_ordered_interface(self):
        import json
        from pathlib import Path
        raw = b"""using System; namespace Demo { class C {
            void M(Item[] items, object custom) {
                _ = items.OrderBy(x => x.Name, StringComparer.Ordinal);
                _ = items.OrderBy(x => x.Name, custom);
                _ = items.OrderBy(x => x.Rank, StringComparer.Ordinal);
            }
        } }"""
        codec, tree = parse_source(raw)
        external = json.loads((Path(__file__).parent / 'tests/binding/linq_secondary_ordering_string_comparer.json').read_text())
        external = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                    for name, (kind, bases, members, indexer, *rest) in external.items()}
        caller, item = 'Demo.C', 'Demo.Item'
        b = ReceiverBindings([caller, item], external_types=external)
        b.classes.update((caller, item))
        b.kinds.update({caller: 'class', item: 'class'})
        b.scalar_members[item, 'Name'] = ('string', False, True, True, True, False)
        b.scalar_members[item, 'Rank'] = ('int', False, True, True, True, False)
        aliases = b.aliases(tree, raw, codec)
        pending, calls, method = [tree.root_node], [], None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        def selector(call):
            return b.linq_ordering_selector(call, method, caller, raw, codec, aliases)
        positive, unknown, wrong_key = map(selector, calls)
        self.assertIsNotNone(positive)
        self.assertIsNone(unknown)
        reference = caller, 'global::Demo.Item'
        self.assertTrue(b.linq_string_ordering_key(positive, reference, caller, raw, codec))
        self.assertFalse(b.linq_string_ordering_key(wrong_key, reference, caller, raw, codec))
        self.assertTrue(b.linq_ordered_interface_safe(caller, 'ThenBy'))
        ordered = 'System.Linq.IOrderedEnumerable' + chr(96) + '1'
        info = external[ordered]
        external[ordered] = info[:2] + (frozenset({'ThenBy'}),) + info[3:]
        self.assertFalse(b.linq_ordered_interface_safe(caller, 'ThenBy'))
        comparer = external['System.StringComparer']
        external['System.StringComparer'] = comparer[:21]
        self.assertIsNone(selector(calls[0]))

    def test_final_type_cache_uses_fixed_catalog_and_file_alias_scope(self):
        # Negative type resolution before the declaration prepass is complete
        # must not become permanent. Per-file references cannot retain aliases.
        bindings = ReceiverBindings(['N.C', 'N.First', 'N.Second'])
        self.assertIsNone(bindings.resolve(('N.C', 'Later')))
        bindings.types.add('N.Later')
        self.assertEqual(bindings.resolve(('N.C', 'Later')), 'N.Later')
        bindings.enable_final_type_cache()
        self.assertEqual(bindings.resolve(('N.C', 'Later')), 'N.Later')
        self.assertEqual(bindings.resolve(('N.C', 'Later')), 'N.Later')
        self.assertEqual(len(bindings.final_type_resolutions), 1)
        for target in ('First', 'Second'):
            raw = f'using Alias = global::N.{target}; namespace N {{ class C {{ Alias value; }} }}'.encode()
            codec, tree = parse_source(raw)
            aliases = bindings.aliases(tree, raw, codec)
            self.assertFalse(bindings.file_type_references)
            pending, field = [tree.root_node], None
            while pending:
                node = pending.pop()
                if node.type == 'variable_declaration':
                    field = node
                    break
                pending.extend(node.named_children)
            kind = field.child_by_field_name('type')
            for _ in range(2):
                self.assertEqual(bindings.reference(kind, 'N.C', field, raw, codec, aliases),
                                 ('N.C', 'global::N.' + target))
            self.assertEqual(len(bindings.file_type_references), 1)

    def test_inherited_open_list_member_substitutes_only_closed_accessible_slot(self):
        base, left, right = 'N.Container`1', 'N.Left', 'N.Right'
        list_name = 'System.Collections.Generic.List`1'
        b = ReceiverBindings([base, left, right], external_types={list_name: ('class', (), frozenset(), '')})
        b.classes.update((base, left, right))
        b.type_parameters[base] = ('T',)
        b.base_types.update((left, right))
        for child in (left, right):
            reference = child, 'global::' + base + '<global::' + child + '>'
            b.bases[child] = reference
            b.type_bases[child] = [reference]
        key = base, 'Items'
        value = '@external::' + list_name + '<!T>'
        b.scalar_members[key] = (value, False, True, True, True, False)
        self.assertEqual(b.scalar_member(left, 'Items', left, False), '@external::' + list_name + '<global::N.Left>')
        self.assertEqual(b.scalar_member(right, 'Items', right, False), '@external::' + list_name + '<global::N.Right>')
        self.assertIsNone(b.scalar_member(base, 'Items', base, False))
        b.scalar_members[key] = (value, False, True, False, False, False)
        self.assertIsNone(b.scalar_member(left, 'Items', left, False))
        b.scalar_members[key] = (value, False, True, True, True, False)
        b.scalar_members[left, 'Items'] = None
        self.assertIsNone(b.scalar_member(left, 'Items', left, False))

    def test_qualified_delegate_read_requires_exact_receiver_and_readable_delegate(self):
        raw = b"""class C {
            void Run(Holder holder, Other other, Number number, object unknown) {
                holder.Apply(1, 2);
                other.Apply(1, 2);
                number.Apply(1, 2);
                unknown.Apply(1, 2);
                this.Apply(1, 2);
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        action = 'System.Action' + chr(96) + '2'
        metadata = {action: ('class', ('System.MulticastDelegate',), frozenset(), '')}
        bindings = ReceiverBindings(['C','Holder','Other','Number'], external_types=metadata)
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name:'class' for name in bindings.types})
        aliases = bindings.aliases(tree, raw, codec)
        value = '@external::' + action + '<#object,#object>'
        def row(kind=value, static=False, readable=True, public=True):
            return kind, static, readable, public, False, False
        bindings.scalar_members['C','Apply'] = row(public=False)
        bindings.scalar_members['Holder','Apply'] = row()
        bindings.scalar_members['Other','Apply'] = None  # ordinary method
        bindings.scalar_members['Number','Apply'] = row(kind='int')
        nodes = [statement.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for statement in method.child_by_field_name('body').named_children]
        def targets():
            return [bindings.resolve_receiver(bindings.qualified_source_delegate_value_receiver(
                            node, 'Apply', method, 'C', raw, codec, aliases)) for node in nodes]
        self.assertEqual(targets(), ['Holder', None, None, None, 'C'])
        for unavailable in (row(static=True), row(readable=False), row(public=False), None):
            bindings.scalar_members['Holder','Apply'] = unavailable
            self.assertEqual(targets(), [None, None, None, None, 'C'])
        bindings.scalar_members['Holder','Apply'] = row()
        del metadata[action]
        self.assertEqual(targets(), [None] * 5)

    def test_unqualified_delegate_read_requires_exact_visible_delegate_value(self):
        owner = 'N.Owner'
        action, other = 'System.Action`1', 'System.Other'
        b = ReceiverBindings([owner], external_types={
            action: ('class', ('System.MulticastDelegate',), frozenset(), ''),
            other: ('class', ('System.Object',), frozenset(), ''),
        })
        b.classes.add(owner)
        key = owner, 'invoke'
        b.scalar_members[key] = ('@external::' + action + '<#string>', False, True, True, True, False)
        self.assertTrue(b.source_delegate_value_read(owner, 'invoke', False))
        self.assertFalse(b.source_delegate_value_read(owner, 'invoke', True))
        b.scalar_members[key] = ('@external::' + action + '<#string>', True, True, True, True, False)
        self.assertTrue(b.source_delegate_value_read(owner, 'invoke', True))
        b.scalar_members[key] = ('@external::' + other, False, True, True, True, False)
        self.assertFalse(b.source_delegate_value_read(owner, 'invoke', False))
        b.scalar_members[key] = None
        self.assertFalse(b.source_delegate_value_read(owner, 'invoke', False))

    def test_private_access_domain_includes_only_lexical_descendants(self):
        outer, child, nested, sibling = 'N.Outer', 'N.Outer+Child', 'N.Outer+Child+Nested', 'N.Outer+Sibling'
        bindings = ReceiverBindings([outer, child, nested, sibling, 'N.Other', 'N.Outer2+Child'])
        for caller in (outer, child, nested, sibling):
            self.assertTrue(bindings.instance_visibility(outer, caller, outer, False, False, False))
        self.assertTrue(bindings.instance_visibility(child, nested, child, False, False, False))
        for caller in (outer, sibling, 'N.Other', 'N.Outer2+Child'):
            self.assertFalse(bindings.instance_visibility(child, caller, child, False, False, False))

    def test_primitive_local_function_does_not_reinterpret_outer_capture(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'class C { int outer; void M(string outer) { void Local(int own) { own.F(); outer.F(); } } }'
        codec, tree = parse_source(raw)
        pending, local, receivers = [tree.root_node], None, []
        while pending:
            node = pending.pop()
            if node.type == 'local_function_statement':
                local = node
            if node.type == 'member_access_expression':
                receivers.append(node.child_by_field_name('expression'))
            pending.extend(node.named_children)
        bindings = ReceiverBindings(['C'])
        bindings.scalar_members['C', 'outer'] = ('int', False, True, False, False, False)
        values = {raw[node.start_byte:node.end_byte].decode():
                  primitive_receiver(node, local, 'C', raw, codec, bindings) for node in receivers}
        self.assertEqual(values, {'own': 'int', 'outer': None})

    def test_source_indexer_member_receiver_respects_local_shadow(self):
        raw = b'class C { void Read() { _ = record["a"]; } void Shadow(object record) { _ = record["b"]; } static void Static() { _ = record["c"]; } }'
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['C', 'Data'])
        bindings.classes.update(('C', 'Data'))
        bindings.kinds.update({'C': 'class', 'Data': 'class'})
        bindings.scalar_members['C', 'record'] = ('@global::Data', False, True, False, False, False)
        pending, result = [tree.root_node], {}
        while pending:
            node = pending.pop()
            if node.type == 'element_access_expression':
                method = node.parent
                while method.type != 'method_declaration':
                    method = method.parent
                name = method.child_by_field_name('name')
                result[raw[name.start_byte:name.end_byte].decode()] = bindings.source_indexer_instance_type(
                    node.child_by_field_name('expression'), method, 'C', raw, codec, {})
            pending.extend(node.named_children)
        self.assertEqual(result, {'Read': 'Data', 'Shadow': None, 'Static': None})

    def test_class_static_qualifier_does_not_inherit_verified_external_interface_members(self):
        bindings = ReceiverBindings(['N.C', 'N.Log', 'N.I'],
            external_types={'Lib.I`1': ('interface', (), frozenset({'Log'}), ''),
                            'Lib.C`1': ('class', (), frozenset({'Log'}), '')})
        bindings.classes.update(('N.C', 'N.Log'))
        bindings.kinds.update({'N.C': 'class', 'N.Log': 'class', 'N.I': 'interface'})
        interface = ('N.C', 'external::Lib.I`1<#int>')
        bindings.base_types.add('N.C')
        bindings.bases['N.C'] = interface
        bindings.type_bases['N.C'] = [interface]
        self.assertTrue(bindings.unshadowed_qualifier('N.C', 'Log'))
        bindings.finalize_class_bases()
        self.assertNotIn('N.C', bindings.base_types)
        self.assertNotIn('N.C', bindings.bases)
        bindings.scalar_members['N.C', 'Log'] = None
        self.assertFalse(bindings.unshadowed_qualifier('N.C', 'Log'))
        del bindings.scalar_members['N.C', 'Log']
        bindings.type_bases['N.C'] = [('N.C', 'external::Lib.C`1<#int>')]
        self.assertFalse(bindings.unshadowed_qualifier('N.C', 'Log'))
        bindings.type_bases['N.C'] = [('N.C', 'external::Lib.Unknown`1<#int>')]
        self.assertFalse(bindings.unshadowed_qualifier('N.C', 'Log'))
        bindings.type_bases['N.C'] = [('N.C', 'external::Lib.I`1<#int,#long>')]
        self.assertFalse(bindings.unshadowed_qualifier('N.C', 'Log'))
        bindings.type_bases['N.I'] = [('N.I', 'external::Lib.I`1<#int>')]
        self.assertFalse(bindings.unshadowed_qualifier('N.I', 'Log'))

    def test_exact_own_indexer_base_requires_known_direct_class(self):
        bindings = ReceiverBindings(['C', 'Base'], external_types={'Lib.Base': ('class', (), frozenset(), '')})
        bindings.kinds.update({'C': 'class', 'Base': 'class'})
        bindings.classes.update(('C', 'Base'))
        bindings.base_types.add('C')
        self.assertFalse(bindings.own_indexer_type('C'))
        bindings.bases['C'] = ('C', 'Base')
        self.assertTrue(bindings.own_indexer_type('C'))
        bindings.bases['C'] = ('C', 'external::Lib.Base')
        self.assertTrue(bindings.own_indexer_type('C'))
        bindings.incomplete_type_bases.add('C')
        self.assertFalse(bindings.own_indexer_type('C'))
        self.assertFalse(bindings.own_indexer_type('Missing'))

    def test_exact_external_identity_winner_ordinary_optional_only(self):
        from csharp_scalar_binding import exact_external_identity_winner
        row, table = '@external::System.Data.DataRow', '@external::System.Data.DataTable'
        sigs = {0: ScalarSignature([row, 'bool'], ['row', 'child'], [False, True]),
                1: ScalarSignature([table, 'bool'], ['table', 'child'], [False, True]),
                2: ScalarSignature(['object'], ['value'], [False])}
        self.assertEqual(exact_external_identity_winner([row], list(sigs), sigs), 0)
        self.assertEqual(exact_external_identity_winner([row, 'bool'], list(sigs), sigs), 0)
        self.assertIsNone(exact_external_identity_winner(ScalarArguments([row], ['row']), list(sigs), sigs))
        sigs[3] = ScalarSignature([row, 'int'], ['value', 'other'], [False, True])
        self.assertIsNone(exact_external_identity_winner([row], list(sigs), sigs))
        sigs[4] = ScalarSignature([row], ['value'], [False])
        self.assertEqual(exact_external_identity_winner([row], list(sigs), sigs), 4)
        sigs[5] = ScalarSignature(['~0'], ['value'], [False], generic_arity=1)
        self.assertIsNone(exact_external_identity_winner([row], list(sigs), sigs))
        del sigs[5]
        sigs[5] = None
        self.assertIsNone(exact_external_identity_winner([row], list(sigs), sigs))

    def test_type_indexer_operand_requires_exact_type_and_unhidden_object_method(self):
        from csharp_scalar_binding import type_indexer_operand
        raw = b'class Model {} class Other {} class C { void Run(Model item, Other other, System.Type key, string text) { _ = item.GetType(); _ = other.GetType(); _ = key; _ = text; _ = typeof(Model); _ = true ? key : text; } }'
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        operands = [statement.named_children[0].child_by_field_name('right')
                    for statement in method.child_by_field_name('body').named_children]
        obj = ('class', (), frozenset({'GetType'}), '', {}, {}, (), (None, ()), {}, None, None,
               {'GetType': ('@external::System.Type', ((),))})
        binding = ReceiverBindings(['Model', 'Other', 'C'], external_types={
            'System.Object': obj, 'System.Type': ('class', ('System.Object',), frozenset(), '')})
        binding.classes.update(('Model', 'Other', 'C'))
        binding.kinds.update({name: 'class' for name in ('Model', 'Other', 'C')})
        binding.scalar_members['Other', 'GetType'] = None
        aliases = binding.aliases(tree, raw, codec)
        def result():
            return [type_indexer_operand(node, method, 'C', raw, codec, binding, aliases) for node in operands]
        value = '@external::System.Type'
        self.assertEqual(result(), [value, None, value, None, value, None])
        binding.base_types.add('Model')
        self.assertEqual(result()[0], None)
        binding.base_types.clear()
        binding.external_types['System.Object'] = obj[:11]
        self.assertIsNone(result()[0])
        del binding.external_types['System.Type']
        self.assertEqual(result(), [None] * 6)

    def test_infer_external_generic_class_rejects_only_complete_source_class_ancestry(self):
        bindings = ReceiverBindings(['N.Filter', 'N.Base'],
            external_types={'Lib.Expression`1': ('class', (), frozenset(), ''),
                            'Lib.Sequence`1': ('interface', (), frozenset(), '')})
        bindings.classes.update(('N.Filter', 'N.Base'))
        bindings.kinds.update({'N.Filter': 'class', 'N.Base': 'class'})
        actual, formal = '@global::N.Filter', '@external::Lib.Expression`1<#~0>'
        self.assertFalse(infer_external_arguments(formal, actual, {}, bindings))
        self.assertIsNone(infer_external_arguments('@external::Lib.Sequence`1<#~0>', actual, {}, bindings))
        bindings.base_types.add('N.Filter')
        self.assertIsNone(infer_external_arguments(formal, actual, {}, bindings))
        bindings.bases['N.Filter'] = ('N.Filter', 'N.Base')
        self.assertFalse(infer_external_arguments(formal, actual, {}, bindings))
        bindings.incomplete_type_bases.add('N.Base')
        self.assertIsNone(infer_external_arguments(formal, actual, {}, bindings))
        bindings.incomplete_type_bases.clear()
        bindings.bases['N.Filter'] = ('N.Filter', 'external::Lib.Expression`1<#int>')
        self.assertIsNone(infer_external_arguments(formal, actual, {}, bindings))

    def test_return_only_generic_parameter_is_not_implicitly_inferable(self):
        from csharp_scalar_binding import method_has_return_only_type_parameter
        raw = b'class C { T Read<T>(string q, params object[] args) => default; T Infer<T>(T value) => default; U Mixed<T,U>(T value) => default; T Array<T>(params T[] values) => default; }'
        codec, tree = parse_source(raw)
        methods = tree.root_node.named_children[0].child_by_field_name('body').named_children
        self.assertEqual([method_has_return_only_type_parameter(node, raw, codec) for node in methods],
                         [True, False, True, False])

    def test_source_identity_rejects_unknown_or_potential_exact_generic_competitor(self):
        from csharp_scalar_binding import exact_source_identity_winner
        binding = ReceiverBindings(['N.Filters'], external_types={
            'Lib.Expression`1': ('class', (), frozenset(), ''),
            'Lib.List`1': ('class', (), frozenset(), '')})
        binding.classes.add('N.Filters')
        binding.kinds['N.Filters'] = 'class'
        args = ['@global::N.Filters', 'bool']
        exact = ScalarSignature(args, ['value', 'flag'], [False, True])
        external = ScalarSignature(['@external::Lib.List`1<#object>', '@external::Lib.List`1<#object>'],
                                   ['one', 'two'], [True, True])
        generic = ScalarSignature(['@external::Lib.Expression`1<#~0>', 'bool'], ['value', 'flag'],
                                  [False, True], generic_arity=1)
        rows = {0: exact, 1: external, 2: generic}
        self.assertEqual(exact_source_identity_winner(args, [0, 1, 2], rows, binding), 0)
        rows[2] = ScalarSignature(['~0', 'bool'], ['value', 'flag'], [False, True], generic_arity=1)
        self.assertIsNone(exact_source_identity_winner(args, [0, 1, 2], rows, binding))
        rows[2] = None
        self.assertIsNone(exact_source_identity_winner(args, [0, 1, 2], rows, binding))
        binding.incomplete_type_bases.add('N.Filters')
        self.assertIsNone(exact_source_identity_winner(args, [0, 1], rows, binding))

    def test_source_nominal_call_result_requires_exact_accessible_group(self):
        raw = b'class C { void Run(Table table) { table.CreateRecord(); } }'
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        call = method.child_by_field_name('body').named_children[0].named_children[0]
        binding = ReceiverBindings(['C', 'Table', 'Record', 'Base'])
        binding.classes.update(('C', 'Table', 'Record', 'Base'))
        binding.kinds.update({name: 'class' for name in binding.classes})
        binding.nominal_result_names.add('CreateRecord')
        signature = ScalarSignature(['object'], ['key'], [True])
        row = (signature, '@global::Record', True)
        key = ('Table', 'CreateRecord')
        aliases = binding.aliases(tree, raw, codec)
        def actual():
            return binding.source_instance_nominal_result(call, method, 'C', raw, codec, aliases)
        binding.nominal_result_methods[key] = [row]
        self.assertEqual(actual(), '@global::Record')
        binding.nominal_result_methods[key] = [row, None]
        self.assertIsNone(actual())
        binding.nominal_result_methods[key] = [(signature, '@global::Record', False)]
        self.assertIsNone(actual())
        binding.nominal_result_methods[key] = [row]
        binding.base_types.add('Table')
        binding.bases['Table'] = ('Table', 'Base')
        binding.method_returns[('Base', 'CreateRecord')] = None
        self.assertIsNone(actual())

    def test_using_declaration_resource_only_exact_new_or_declared_type(self):
        raw = b'class C { void Run() { using var x = new Dialog(); using var y = Factory(); using Dialog z = Factory(); x.Open(); y.Open(); z.Open(); } }'
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        binding = ReceiverBindings(['C', 'Dialog'])
        binding.classes.update(('C', 'Dialog'))
        binding.kinds.update({'C': 'class', 'Dialog': 'class'})
        aliases = binding.aliases(tree, raw, codec)
        calls = [n.named_children[0] for n in method.child_by_field_name('body').named_children if n.type == 'expression_statement']
        receivers = [call.child_by_field_name('function').child_by_field_name('expression') for call in calls]
        values = [binding.receiver(n, method, 'C', raw, codec, aliases) for n in receivers]
        self.assertEqual(binding.resolve_receiver(values[0]), 'Dialog')
        self.assertIsNone(values[1])
        self.assertEqual(binding.resolve_receiver(values[2]), 'Dialog')

    def test_typeof_scalar_requires_external_type_metadata(self):
        raw = b'class A { void Run<T>() { F(typeof(T)); F(typeof(int)); } }'
        codec, tree = parse_source(raw)
        pending, methods, calls = [tree.root_node], [], []
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(node.named_children)
        binding = ReceiverBindings(['A'])
        for call in calls:
            self.assertIsNone(scalar_arguments(call, methods[0], raw, codec, binding, 'A', {}))
        binding.external_types['System.Type'] = ('class', (), frozenset(), '')
        for call in calls:
            self.assertEqual(scalar_arguments(call, methods[0], raw, codec, binding, 'A', {}),
                             ['@external::System.Type'])

    def test_simple_nameof_requires_unshadowed_context(self):
        def operand(source, shadow=False, incomplete=False):
            raw = source.encode()
            codec, tree = parse_source(raw)
            bindings = ReceiverBindings(['C'])
            bindings.kinds['C'] = 'class'
            bindings.aliases(tree, raw, codec)
            if shadow:
                bindings.scalar_members['C', 'nameof'] = None
            if incomplete:
                bindings.incomplete_type_bases.add('C')
            klass = next(node for node in tree.root_node.named_children if node.type == 'class_declaration')
            body = klass.child_by_field_name('body')
            method = next(node for node in body.named_children if node.type == 'method_declaration')
            pending = [method]
            while pending:
                node = pending.pop()
                if node.type == 'invocation_expression':
                    return bindings.simple_nameof_operand(node, method, 'C', raw, codec)
                pending.extend(node.named_children)
            self.fail('No invocation')

        normal = 'class C { int Value; string M() => nameof(Value); }'
        self.assertIsNotNone(operand(normal))
        self.assertIsNone(operand(normal, shadow=True))
        self.assertIsNone(operand(normal, incomplete=True))
        self.assertIsNone(operand('using static Other; ' + normal))
        self.assertIsNone(operand('class C { int Value; string M(System.Func<int,string> nameof) => nameof(Value); }'))
        self.assertIsNone(operand('class C { int Value; string M() => @nameof(Value); }'))
        self.assertIsNone(operand('class C { int Value; string M() => nameof(Value: Value); }'))

    def test_inherited_call_result_proof_rejects_hiding_visibility_and_unknown_base(self):
        bindings = ReceiverBindings(['Parent', 'Child', 'Result'])
        bindings.classes.update(('Parent', 'Child', 'Result'))
        bindings.kinds.update({'Parent': 'class', 'Child': 'class', 'Result': 'class'})
        bindings.base_types.add('Child')
        bindings.bases['Child'] = ('Child', 'Parent')
        ref = ('Parent', 'Result')
        bindings.add_method_return('Parent', 'Visible', ref, False, True, (0, 1), inherited=True)
        bindings.add_method_return('Parent', 'Private', ref, False, True, (0, 1))
        self.assertEqual(bindings.inherited_call_return('Child', 'Visible'), (ref, False, (0, 1)))
        self.assertIsNone(bindings.inherited_call_return('Child', 'Private'))
        bindings.scalar_members['Child', 'Visible'] = None
        self.assertIsNone(bindings.inherited_call_return('Child', 'Visible'))
        del bindings.scalar_members['Child', 'Visible']
        bindings.add_method_return('Child', 'Visible', ref, False, True, (0, 1), inherited=True)
        self.assertIsNone(bindings.inherited_call_return('Child', 'Visible'))
        bindings.incomplete_type_bases.add('Child')
        self.assertIsNone(bindings.inherited_call_return('Child', 'Visible'))

    def test_inherited_method_requires_external_base_name_evidence(self):
        external = {'Lib.Base': ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['N.Parent', 'N.Child'], external_types=external)
        bindings.kinds.update({'N.Parent': 'class', 'N.Child': 'class'})
        bindings.classes.update(bindings.kinds)
        bindings.base_types.update(bindings.kinds)
        bindings.bases.update({'N.Parent': ('N.Parent', 'external::Lib.Base'),
                               'N.Child': ('N.Child', 'Parent')})
        methods = {('N.Parent', '.ShowForm'): [0]}
        self.assertEqual(bindings.method_owner('N.Child', '.ShowForm', methods, set(), 'unqualified'), 'N.Parent')
        bindings.external_types['Lib.Base'] = ('class', (), frozenset({'ShowForm'}), '')
        self.assertEqual(bindings.method_owner('N.Child', '.ShowForm', methods, set(), 'unqualified'), 'N.Parent')
        self.assertIn(('N.Parent', '.ShowForm'), bindings.require_source_overload)
        del bindings.external_types['Lib.Base']
        self.assertIsNone(bindings.method_owner('N.Child', '.ShowForm', methods, set(), 'unqualified'))

    def test_protected_instance_receiver_requires_accessing_class(self):
        names = ['Base', 'Child', 'Grandchild', 'Sibling', 'Unrelated']
        bindings = ReceiverBindings(names)
        bindings.classes.update(names)
        bindings.bases.update({
            'Base': ('Base', 'external::Framework.Parent'),
            'Child': ('Child', 'Base'), 'Grandchild': ('Grandchild', 'Child'),
            'Sibling': ('Sibling', 'Base'),
        })
        bindings.add_member('Base', 'Value', ('Base', 'Base'), readable_instance=True,
                            writable_instance=True, protected_readable=True, protected_writable=True)
        bindings.add_member('Base', 'Restricted', ('Base', 'Base'), readable_instance=True,
                            writable_instance=True, public=True, protected_writable=True)
        bindings.add_member('Base', 'Shared', ('Base', 'Base'), readable_instance=True,
                            assembly_readable=True)
        key = ('Base', 'Value')
        for receiver in ('Child', 'Grandchild'):
            self.assertTrue(bindings.instance_accessible(key, 'Child', receiver))
        for receiver in ('Base', 'Sibling', 'Unrelated'):
            self.assertFalse(bindings.instance_accessible(key, 'Child', receiver))
            self.assertFalse(bindings.instance_accessible(key, 'Child', receiver, write=True))
        self.assertTrue(bindings.instance_accessible(key, 'Child', 'Base', base_access=True))
        self.assertFalse(bindings.instance_accessible(key, 'Unrelated', 'Base', base_access=True))
        self.assertTrue(bindings.instance_accessible(('Base', 'Restricted'), 'Unrelated', 'Base'))
        self.assertFalse(bindings.instance_accessible(('Base', 'Restricted'), 'Unrelated', 'Base', write=True))
        self.assertTrue(bindings.instance_accessible(('Base', 'Restricted'), 'Child', 'Child', write=True))
        self.assertTrue(bindings.instance_accessible(('Base', 'Shared'), 'Unrelated', 'Base'))

    def test_scalar_visibility_preserves_protected_qualifier_and_getter_rules(self):
        names = ['Base', 'Child', 'Grandchild', 'Sibling', 'Unrelated']
        bindings = ReceiverBindings(names)
        bindings.classes.update(names)
        bindings.bases.update({
            'Base': ('Base', 'external::Framework.Parent'),
            'Child': ('Child', 'Base'), 'Grandchild': ('Grandchild', 'Child'),
            'Sibling': ('Sibling', 'Base'),
        })
        bindings.scalar_members.update({
            ('Base', 'Value'): ('int', False, True, False, False, True),
            ('Base', 'Shared'): ('int', False, True, False, True, True),
            ('Base', 'PrivateGetter'): ('int', False, True, False, False, False),
            ('Base', 'WriteOnly'): ('int', False, False, True, True, False),
            ('Base', 'StaticProtected'): ('int', True, True, False, False, True),
        })
        for receiver in ('Child', 'Grandchild'):
            self.assertEqual(bindings.scalar_member(receiver, 'Value', 'Child', False), 'int')
        for receiver in ('Base', 'Sibling', 'Unrelated'):
            self.assertIsNone(bindings.scalar_member(receiver, 'Value', 'Child', False))
        self.assertEqual(bindings.scalar_member('Base', 'Value', 'Child', False, base_access=True), 'int')
        self.assertIsNone(bindings.scalar_member('Base', 'Value', 'Unrelated', False, base_access=True))
        self.assertEqual(bindings.scalar_member('Base', 'Shared', 'Unrelated', False), 'int')
        self.assertIsNone(bindings.scalar_member('Child', 'PrivateGetter', 'Child', False))
        self.assertIsNone(bindings.scalar_member('Child', 'WriteOnly', 'Child', False))
        self.assertIsNone(bindings.scalar_member('Child', 'StaticProtected', 'Child', True))
        self.assertIsNone(bindings.scalar_member('Child', 'Value', 'Child', True))

    def test_scoped_index_key_proof_excludes_unknown_and_unproved_shadow(self):
        from csharp_extension_binding import array_lambda_indexer
        raw = b'''class C {
            string key;
            void Run(string captured, int index, object unknown) {
                Call(row => { row[captured].Use(); });
                Call(row => { row[index].Use(); });
                Call(row => { row[unknown].Use(); });
                Call(row => { int key = 1; row[key].Use(); });
                Call(row => { string local = captured; { row[local].Use(); } });
                Call(row => { object key = unknown; row[key].Use(); });
                Call(row => { var key = captured; row[key].Use(); });
                Call(row => { row[key].Use(); int key = 1; });
                Call(key => { row[key].Use(); });
                Call(row => { { int key = 1; } row[key].Use(); });
                Call(row => { for (int key = 0; key < 1; ++key) { row[key].Use(); } });
                Call(row => { string key = captured; Call(key => row[key].Use()); });
            }
        }'''
        codec, tree = parse_source(raw)
        method = next(c for c in tree.root_node.named_children[0].child_by_field_name('body').named_children
                      if c.type == 'method_declaration')
        pending, indexes = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'element_access_expression':
                indexes.append(node)
            pending.extend(node.named_children)
        indexes.sort(key=lambda node: node.start_byte)
        external = {'Example.Row': ('class', (), frozenset(), 'object', {}, {}, (('int',), ('string',)))}
        bindings = ReceiverBindings(['C'], external_types=external)
        values = [array_lambda_indexer(node, 'row', '@external::Example.Row', method, 'C',
                                       raw, codec, bindings, {}) for node in indexes]
        self.assertEqual(values, ['object', 'object', None, 'object', 'object',
                                  None, None, None, None, None, None, None])
        external['Example.Row'] = ('class', (), frozenset(), 'object', {}, {}, (('int',),))
        self.assertIsNone(array_lambda_indexer(indexes[0], 'row', '@external::Example.Row', method, 'C',
                                                raw, codec, bindings, {}))

    def test_static_index_key_requires_readable_member_and_unshadowed_qualifier(self):
        from csharp_extension_binding import array_lambda_indexer
        raw = b'''class Keys {}
        class C {
            static void Run(object unknown) {
                Call(row => { row[Keys.Name].Use(); });
                Call(row => { row[Keys.Index].Use(); });
                Call(row => { row[Keys.Private].Use(); });
                Call(row => { row[Keys.WriteOnly].Use(); });
                Call(row => { row[Keys.Instance].Use(); });
                Call(row => { row[Keys.Wrong].Use(); });
                Call(row => { object Keys = unknown; row[Keys.Name].Use(); });
                Call(Keys => { row[Keys.Name].Use(); });
            }
        }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[1].child_by_field_name('body').named_children[0]
        pending, indexes = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'element_access_expression':
                indexes.append(node)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['Keys', 'C', 'Base'], external_types={
            'Lib.Row': ('class', (), frozenset(), 'object', {}, {}, (('int',), ('string',))),
        })
        bindings.classes.update(('Keys', 'C', 'Base'))
        bindings.kinds.update({key: 'class' for key in bindings.classes})
        bindings.scalar_members.update({
            ('Keys', 'Name'): ('string', True, True, True, True, False),
            ('Keys', 'Index'): ('int', True, True, True, True, False),
            ('Keys', 'Private'): ('int', True, True, False, False, False),
            ('Keys', 'WriteOnly'): ('int', True, False, True, True, False),
            ('Keys', 'Instance'): ('int', False, True, True, True, False),
            ('Keys', 'Wrong'): ('long', True, True, True, True, False),
        })
        def results():
            return [array_lambda_indexer(node, 'row', '@external::Lib.Row', method, 'C',
                                        raw, codec, bindings, {}) for node in indexes]
        self.assertEqual(results(), ['object', 'object', None, None, None, None, None, None])
        bindings.scalar_members['C', 'Keys'] = None
        self.assertEqual(results(), [None] * 8)
        del bindings.scalar_members['C', 'Keys']
        bindings.base_types.add('C')
        bindings.bases['C'] = ('C', 'Base')
        bindings.type_bases['C'] = [('C', 'Base')]
        bindings.scalar_members['Base', 'Keys'] = None
        self.assertEqual(results(), [None] * 8)
        del bindings.scalar_members['Base', 'Keys']
        bindings.type_bases['C'] = [('C', 'external::Lib.Unknown')]
        self.assertEqual(results(), [None] * 8)

    def test_nested_lambda_indexer_requires_parameter_root_and_exact_chain(self):
        from csharp_extension_binding import array_lambda_indexer
        raw = b'''class C {
            void Run(Lib.Table other, int index, string key, object unknown) {
                Call(table => { table.Rows[index][key].Use(); });
                Call(table => { table.Rows[0]["key"].Use(); });
                Call(table => { other.Rows[index][key].Use(); });
                Call(table => { table.Rows[key][key].Use(); });
                Call(table => { table.Rows[index][unknown].Use(); });
                Call(table => { table.Rows[1L][key].Use(); });
                Call(table => { table.Rows[index][key, index].Use(); });
                Call(table => { table.Unknown[index][key].Use(); });
            }
        }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if function.type == 'member_access_expression':
                    values.append(function.child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        external = {
            'Lib.Table': ('class', (), frozenset({'Rows'}), '', {'Rows': '@external::Lib.Rows'}),
            'Lib.Rows': ('class', (), frozenset(), '@external::Lib.Row', {}, {}, (('int',),)),
            'Lib.Row': ('class', (), frozenset(), 'object', {}, {}, (('string',),)),
        }
        bindings = ReceiverBindings(['C'], external_types=external)
        def results():
            return [array_lambda_indexer(node, 'table', '@external::Lib.Table', method, 'C',
                                        raw, codec, bindings, {}) for node in values]
        self.assertEqual(results(), ['object', 'object', None, None, None, None, None, None])
        rows = external['Lib.Rows']
        external['Lib.Rows'] = rows[:4]   # Common return alone is insufficient.
        self.assertEqual(results(), [None] * 8)
        external['Lib.Rows'] = rows
        external['Lib.Table'] = ('class', (), frozenset({'Rows'}), '')
        self.assertEqual(results(), [None] * 8)

    def test_external_indexer_local_requires_exact_metadata(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class C {
            void Run(Lib.Rows rows, int index, string key, object unknown) {
                var row = rows[index];
                row.Use();
                var item = row[key];
                item.Use();
                var bad = rows[unknown];
                bad.Use();
                var wrong = rows[1L];
                wrong.Use();
                var invalid = row[unknown];
                invalid.Use();
            }
        }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                values.append(node.child_by_field_name('function').child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        external = {
            'Lib.Rows': ('class', (), frozenset(), '@external::Lib.Row', {}, {}, (('int',),)),
            'Lib.Row': ('class', (), frozenset(), 'object', {}, {}, (('string',),)),
        }
        bindings = ReceiverBindings(['C'], external_types=external)
        def refs():
            return [bindings.receiver(node, method, 'C', raw, codec, {}) for node in values]
        self.assertEqual(refs(), [('type', ('C', 'external::Lib.Row')),
                                  ('type', ('C', '#object')), None, None, None])
        self.assertEqual(primitive_receiver(values[1], method, 'C', raw, codec, bindings), 'object')
        self.assertIsNone(primitive_receiver(values[4], method, 'C', raw, codec, bindings))
        bindings.global_var_alias = True
        self.assertEqual(refs(), [None] * 5)
        bindings.global_var_alias = False
        for result in (('class', (), frozenset(), '@external::Lib.Row'),
                       ('class', (), frozenset(), None, {}, {}, (('int',),)),
                       ('class', (), frozenset(), '@external::Lib.Row', {}, {}, (('int',), ('int',)))):
            external['Lib.Rows'] = result
            self.assertEqual(refs(), [None] * 5)

    def test_external_indexed_scalar_method_requires_exact_nominal_member_and_key(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class C {
            void Run(Lib.Derived row, Lib.Settings settings, string key, int index, object unknown) {
                row.GetCellValue(settings.SourceColumn.Band.Columns[key]).Use();
                row.GetCellValue(settings.SourceColumn.Band.Columns[index]).Use();
                row.GetCellValue(settings.SourceColumn.Band.Columns[unknown]).Use();
                row.GetCellValue(settings.SourceColumn.Band.Columns[1L]).Use();
                row.GetCellValue(column: settings.SourceColumn.Band.Columns[index]).Use();
                row.GetCellValue(ref settings.SourceColumn.Band.Columns[index]).Use();
                row.GetCellValue(settings.SourceColumn.Band.Columns[index], 0).Use();
            }
        }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        nodes = [s.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for s in method.child_by_field_name('body').named_children]
        row = ('class', (), frozenset({'GetCellValue'}), '', {}, {}, (), (None, ()), {}, None, None,
               {'GetCellValue': ('object', (('@external::Lib.Column',), ('int',), ('string',)))})
        collection = ('class', (), frozenset(), '@external::Lib.Column', {}, {}, (('int',), ('string',)))
        external = {
            'Lib.Derived': ('class', ('Lib.Row',), frozenset(), ''),
            'Lib.Row': row,
            'Lib.Settings': ('class', (), frozenset({'SourceColumn'}), '', {'SourceColumn': '@external::Lib.Column'}),
            'Lib.Column': ('class', (), frozenset({'Band'}), '', {'Band': '@external::Lib.Band'}),
            'Lib.Band': ('class', (), frozenset({'Columns'}), '', {'Columns': '@external::Lib.Columns'}),
            'Lib.Columns': collection,
        }
        bindings = ReceiverBindings(['C'], external_types=external)

        def values():
            return [primitive_receiver(n, method, 'C', raw, codec, bindings) for n in nodes]

        self.assertEqual(values(), ['object', 'object', None, None, None, None, None])
        external['Lib.Columns'] = collection[:4]
        self.assertEqual(values(), [None] * len(nodes))
        external['Lib.Columns'] = collection
        external['Lib.Row'] = row[:11]  # Exact method metadata required.
        self.assertEqual(values(), [None] * len(nodes))
        external['Lib.Row'] = row[:11] + ({'GetCellValue': ('object', (('@external::Lib.Column',),) * 2)},)
        self.assertEqual(values(), [None] * len(nodes))
        external['Lib.Row'] = row
        external['Lib.Derived'] = ('class', ('Lib.Row',), frozenset({'GetCellValue'}), '')
        self.assertEqual(values(), [None] * len(nodes))

    def test_source_enumerator_current_requires_exact_closed_interface_getter(self):
        raw = b'''using System.Collections.Generic;
        class Item {}
        class C {
            void Run(IEnumerator<Item> iterator, IEnumerator<object> boxed,
                     System.Collections.IEnumerator nonGeneric, Fake.Iterator<Item> fake) {
                var first = iterator.Current;
                var second = boxed.Current;
                var third = nonGeneric.Current;
                var fourth = fake.Current;
            }
        }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        pending, nodes = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'member_access_expression':
                nodes.append(node)
            pending.extend(reversed(node.named_children))
        name = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        info = ('interface', (), frozenset({'Current'}), '', {}, {}, (), (None, ()), {'Current': 0})
        external = {name: info,
                    'System.Collections.IEnumerator': ('interface', (), frozenset({'Current'}), '', {'Current': 'object'}),
                    'Fake.Iterator' + chr(96) + '1': info}
        bindings = ReceiverBindings(['C', 'Item'], external_types=external)
        bindings.classes.update(('C', 'Item'))
        bindings.kinds.update({'C': 'class', 'Item': 'class'})
        aliases = bindings.aliases(tree, raw, codec)

        def refs():
            return [bindings.source_enumerator_current_reference(node, method, 'C', raw, codec, aliases)
                    for node in nodes]

        self.assertEqual(refs(), [('C', 'global::Item'), None, None, None])
        for bad in (info[:8], info[:8] + ({'Current': 1},), ('class',) + info[1:]):
            external[name] = bad
            self.assertEqual(refs(), [None] * 4)
        del external[name]
        self.assertEqual(refs(), [None] * 4)

    def test_static_external_nominal_method_requires_exact_zero_call_and_type_qualifier(self):
        raw = b'''using System;
        using Alias = System.Guid;
        class C {
            void Run() {
                Guid.NewGuid();
                Alias.NewGuid();
                Guid.NewGuid(1);
                Fake.NewGuid();
            }
            void Shadow(object Guid) { Guid.NewGuid(); }
        }'''
        codec, tree = parse_source(raw)
        methods = tree.root_node.named_children[-1].child_by_field_name('body').named_children
        guid = ('struct', ('System.ValueType',), frozenset({'NewGuid'}), '', {},
                {}, (), (None, ()), {}, None, None, {}, frozenset(), None, None, frozenset(),
                None, None, {}, None, {}, {}, None, {'NewGuid': '@external::System.Guid'})
        external = {'System.Guid': guid, 'Fake': guid}
        bindings = ReceiverBindings(['C'], external_types=external)
        bindings.classes.add('C')
        aliases = bindings.aliases(tree, raw, codec)

        def refs():
            return [bindings.static_external_nominal_method_result(statement.named_children[0], method,
                       'C', raw, codec, aliases)
                    for method in methods for statement in method.child_by_field_name('body').named_children]

        result = 'C', 'external::System.Guid'
        self.assertEqual(refs(), [result, result, None, None, None])
        external['System.Guid'] = guid[:23]
        self.assertEqual(refs(), [None] * 5)
        external['System.Guid'] = guid[:23] + ({'NewGuid': '@external::Other'},)
        self.assertEqual(refs(), [None] * 5)
        external['System.Guid'] = guid
        bindings.scalar_members['C', 'Guid'] = ('object', False, True, False, False, False)
        self.assertEqual(refs(), [None, result, None, None, None])

    def test_boolean_negation_receiver_requires_exact_primitive_operand(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class C {
            void Run(bool flag, bool? lifted, object unknown, int number, dynamic late, Flag custom) {
                (!flag).Use();
                (!lifted).Use();
                (!unknown).Use();
                (!number).Use();
                (!late).Use();
                (!custom).Use();
            }
        }
        struct Flag { public static bool operator !(Flag value) => true; }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['C', 'Flag'])
        nodes = [s.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for s in method.child_by_field_name('body').named_children]
        self.assertEqual([primitive_receiver(n, method, 'C', raw, codec, bindings) for n in nodes],
                         ['bool', None, None, None, None, None])

    def test_exact_byte_vector_extension_requires_vector_identity_and_complete_collision_inventory(self):
        from csharp_extension_binding import ExtensionBindings
        raw = b'''using System.Collections.Generic;
        class C {
            void Run(byte[] vector, List<byte> list, object value, int number, string text, dynamic late) {
                vector.Render();
                list.Render();
                ((byte[])value).Render();
                ((byte[])number).Render();
                ((byte[])text).Render();
                ((byte[])late).Render();
            }
        }
        static class Ext {
            public static int Render(this byte[] value) => 1;
            public static int Render(this object value) => 0;
        }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-2].child_by_field_name('body').named_children[0]
        extension = tree.root_node.named_children[-1]
        obj = ('class', (), frozenset(), '', {}, {}, (), (None, ()), {}, None, None, {},
               frozenset(), None, None, frozenset(), None, None, {}, None, {}, {}, frozenset())
        external = {'System.Object': obj, 'System.Array': ('class', ('System.Object',), frozenset(), '')}
        bindings = ReceiverBindings(['C', 'Ext'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        for i, declaration in enumerate(extension.child_by_field_name('body').named_children):
            extensions.add_method('Ext', 'Render', ('Ext', 'fixture', i, 1), declaration,
                                  raw, codec, bindings, aliases)
        calls = [s.named_children[0] for s in method.child_by_field_name('body').named_children]

        def actual():
            return [extensions.exact_byte_vector_zero_call(call, call.child_by_field_name('function').child_by_field_name('expression'),
                                method, 'C', raw, codec, bindings, aliases, {''}) for call in calls]

        vector = ('Ext', 'fixture', 0, 1)
        self.assertEqual(actual(), [vector, None, vector, None, None, None])
        external['System.Object'] = obj[:22]
        self.assertEqual(actual(), [None] * 6)
        external['System.Object'] = obj[:22] + (frozenset({'Render'}),)
        self.assertEqual(actual(), [None] * 6)
        external['System.Object'] = obj
        extensions.methods['Render'].append(extensions.methods['Render'][0])
        self.assertEqual(actual(), [None] * 6)

    def test_relative_namespace_static_member_requires_complete_unshadowed_type_path(self):
        raw = b'''namespace N.Properties { static class Resources { public static int Icon => 1; } }
        namespace N { class C : Lib.Base { void Run() { _ = Properties.Resources.Icon; } } }'''
        codec, tree = parse_source(raw)
        caller = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        method = caller.child_by_field_name('body').named_children[0]
        node = method.child_by_field_name('body').named_children[0].named_children[0].child_by_field_name('right')
        base = ('class', ('System.Object',), frozenset(), '', {}, {}, (), (None, ()), {}, None,
                None, {}, frozenset(), None, False, frozenset())
        obj = ('class', (), frozenset(), '', {}, {}, (), (None, ()), {}, None,
               None, {}, frozenset(), None, False, frozenset())
        external = {'Lib.Base': base, 'System.Object': obj}
        bindings = ReceiverBindings(['N.C', 'N.Properties.Resources'], external_types=external)
        bindings.classes.update(('N.C', 'N.Properties.Resources'))
        bindings.kinds.update({'N.C': 'class', 'N.Properties.Resources': 'class'})
        bindings.base_types.add('N.C')
        reference = ('N.C', 'external::Lib.Base')
        bindings.bases['N.C'] = reference
        bindings.type_bases['N.C'] = (reference,)
        bindings.scalar_members['N.Properties.Resources', 'Icon'] = ('int', True, True, True, True, False)
        aliases = bindings.aliases(tree, raw, codec)

        def result():
            return bindings.relative_static_member_owner(node, method, 'N.C', raw, codec, aliases)

        self.assertEqual(result(), ('N.Properties.Resources', 'Properties'))
        for hidden in (base[:15], base[:15] + (frozenset({'Properties'}),),
                       base[:2] + (frozenset({'Properties'}),) + base[3:]):
            external['Lib.Base'] = hidden
            self.assertIsNone(result())
        external['Lib.Base'] = base
        bindings.nested_names.add(('N.C', 'Properties'))
        self.assertIsNone(result())
        bindings.nested_names.clear()
        bindings.scalar_members['N.C', 'Properties'] = ('object', False, True, False, False, False)
        self.assertIsNone(result())

    def test_closed_source_indexer_substitutes_every_competing_class_slot(self):
        name = 'N.Lookup' + chr(96) + '2'
        bindings = ReceiverBindings([name, 'N.Entry', 'N.C'])
        bindings.classes.update((name, 'N.Entry', 'N.C'))
        bindings.type_parameters[name] = ('TKey', 'TValue')
        reference = ('N.C', 'global::' + name + '<#string,global::N.Entry>')
        location = (name, 'fixture', 1, 1)
        row = (location, ['!TKey'], (True, True), (True, True), (name, '!TValue'), (1, 1))

        def match(key, rows=(row,), ref=reference, access=2):
            return bindings.closed_source_indexer_match(ref, rows, [key], access, 'N.C')

        self.assertEqual(match('string')[0], location)
        self.assertIsNone(match('int'))
        self.assertIsNone(match('string', (row, (location, ['string'], *row[2:]))))
        self.assertIsNone(match('string', (row, (location, ['!Missing'], *row[2:]))))
        self.assertIsNone(match('string', (row[:3] + ((True, False), *row[4:]),)))
        self.assertIsNone(match('string', ref=('N.C', 'global::' + name + '<!T,#int>')))
        tuple_ref = ('N.C', 'global::' + name + '<tuple::<#string,#string>,#int>')
        self.assertEqual(match('@tuple::<#string,#string>', ref=tuple_ref)[0], location)
        self.assertIsNone(match('@tuple::<#string,#int>', ref=tuple_ref))

    def test_nested_open_generic_receiver_preserves_declaration_only_identity(self):
        from csharp_scalar_binding import ScalarSignature
        raw = b'''namespace N {
            static class Json {
                class Result<T> {}
                static void Run<T>(string json) {
                    var first = new Result<T>();
                    var second = Make<T>(json);
                    first.Success = true;
                    second.Success = true;
                }
            }
        }'''
        codec, tree = parse_source(raw)
        outer = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        method = outer.child_by_field_name('body').named_children[-1]
        target = 'N.Json+Result' + chr(96) + '1'
        bindings = ReceiverBindings(['N.Json', target])
        bindings.classes.update(('N.Json', target))
        bindings.unconstrained_nested_types.add(target)
        signature = ScalarSignature(['string'], ['json'], [False], generic_arity=1)
        row = (1, (1, 1), signature, 'declaration::' + target, True, True)
        bindings.generic_source_methods['N.Json', 'Make'] = [row]
        aliases = bindings.aliases(tree, raw, codec)
        statements = method.child_by_field_name('body').named_children
        nodes = [s.named_children[0].child_by_field_name('left').child_by_field_name('expression')
                 for s in statements[-2:]]

        def refs():
            return [bindings.receiver(node, method, 'N.Json', raw, codec, aliases) for node in nodes]

        self.assertEqual(refs(), [('nested_open_member', target)] * 2)
        self.assertIsNone(bindings.receiver_reference(refs()[0], 'N.Json'))
        self.assertIsNone(bindings.resolve_receiver(refs()[0]))
        bindings.generic_source_methods['N.Json', 'Make'].append(row)
        self.assertNotEqual(refs()[1], ('nested_open_member', target))
        bindings.generic_source_methods['N.Json', 'Make'] = [row]
        bindings.unconstrained_nested_types.clear()
        self.assertTrue(all(ref != ('nested_open_member', target) for ref in refs()))

    def test_primitive_tostring_zero_result_requires_exact_cli_metadata(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class C {
            void Run(object value, int number, dynamic unknown, Lib.Row row) {
                value.ToString().Use();
                number.ToString().Use();
                unknown.ToString().Use();
                row["key"].ToString().Use();
                row[value].ToString().Use();
                row[unknown].ToString().Use();
            }
        }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        nodes = [s.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for s in method.child_by_field_name('body').named_children]
        metadata = lambda kind: (kind, (), frozenset({'ToString'}), '', {}, {}, (), (None, ()),
                                 {}, None, None, {'ToString': ('string', ((),))})
        external = {'System.Object': metadata('class'), 'System.Int32': metadata('struct'),
                    'Lib.Row': ('class', (), frozenset(), 'object', {}, {}, (('string',),))}
        bindings = ReceiverBindings(['C'], external_types=external)

        def results():
            return [primitive_receiver(n, method, 'C', raw, codec, bindings) for n in nodes]

        self.assertEqual(results(), ['string', 'string', None, 'string', None, None])
        external['Lib.Row'] = external['Lib.Row'][:4]
        self.assertEqual(results(), ['string', 'string', None, None, None, None])
        external['System.Object'] = external['System.Object'][:11]
        self.assertEqual(results(), [None, 'string', None, None, None, None])
        external['System.Int32'] = external['System.Int32'][:11] + ({'ToString': ('object', ((),))},)
        self.assertEqual(results(), [None] * len(nodes))

    def test_external_indexer_cast_requires_object_operand_and_exact_key(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class C {
            void Run(object value, int number, string text, dynamic unknown, object key) {
                ((Lib.Row)value)["amount"].Use();
                ((Lib.Row)value)[number].Use();
                ((Lib.Row)value)[key].Use();
                ((Lib.Row)value)[1L].Use();
                ((Lib.Row)number)["amount"].Use();
                ((Lib.Row)text)["amount"].Use();
                ((Lib.Row)unknown)["amount"].Use();
                ((Lib.Missing)value)["amount"].Use();
            }
        }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        nodes = [s.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for s in method.child_by_field_name('body').named_children]
        row = ('class', (), frozenset(), 'object', {}, {}, (('int',), ('string',)))
        external = {'Lib.Row': row}
        bindings = ReceiverBindings(['C'], external_types=external)

        def values():
            return [primitive_receiver(n, method, 'C', raw, codec, bindings) for n in nodes]

        self.assertEqual(values(), ['object', 'object', None, None, None, None, None, None])
        external['Lib.Row'] = row[:4]  # Common return without CLI signatures is insufficient.
        self.assertEqual(values(), [None] * len(nodes))
        external['Lib.Row'] = row
        bindings.types.add('Lib.Row')  # A source shadow cannot be treated as external.
        self.assertEqual(values(), [None] * len(nodes))

    def test_source_receiver_only_crosses_switch_without_possible_shadow(self):
        raw = b"""class C {
            void Run(int kind, Item parameter) {
                Item item = new Item();
                switch (kind) {
                    case 0:
                        item.Name.Use();
                        parameter.Name.Use();
                        model.Name.Use();
                        break;
                }
            }
            void Shadow(object kind) {
                switch (kind) {
                    case Item model:
                        model.Name.Use();
                        break;
                }
            }
        }"""
        codec, tree = parse_source(raw)
        methods = tree.root_node.named_children[0].child_by_field_name('body').named_children
        bindings = ReceiverBindings(['C', 'Item'])
        bindings.classes.update(bindings.types)
        bindings.kinds.update({'C':'class','Item':'class'})
        bindings.scalar_members[('C','model')] = ('@global::Item', False, True, True, True, False)
        aliases = bindings.aliases(tree, raw, codec)

        def receivers(method):
            pending, result = [method], []
            while pending:
                node = pending.pop()
                if node.type == 'member_access_expression':
                    name = node.child_by_field_name('name')
                    if name and raw[name.start_byte:name.end_byte] == b'Name':
                        result.append(node.child_by_field_name('expression'))
                pending.extend(reversed(node.named_children))
            return result

        item, parameter, model = receivers(methods[0])
        self.assertEqual(bindings.resolve_receiver(bindings.receiver(item, methods[0], 'C', raw, codec, aliases)), 'Item')
        self.assertEqual(bindings.resolve_receiver(bindings.receiver(parameter, methods[0], 'C', raw, codec, aliases)), 'Item')
        self.assertEqual(bindings.implicit_member(model, methods[0], 'C', raw, codec, set()), ('member', ('C','model')))
        shadow = receivers(methods[1])[0]
        self.assertIsNone(bindings.receiver(shadow, methods[1], 'C', raw, codec, aliases))
        self.assertIsNone(bindings.implicit_member(shadow, methods[1], 'C', raw, codec, set()))

    def test_switch_arguments_do_not_bind_shadowed_members(self):
        raw = b'''class A {
            bool Add;
            void Run(object key) {
                switch (key) {
                    case "a": { Check(0, ref Add); break; }
                }
                switch (key) {
                    case "a": { Check(1, ref Add); break; }
                    case bool Add: Check(2, ref Add); break;
                }
            }
        }'''
        codec, tree = parse_source(raw)
        methods, calls, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['A'])
        bindings.scalar_members['A', 'Add'] = ('bool', False, True, False, False, False)
        arguments = [scalar_arguments(call, methods[0], raw, codec, bindings, 'A') for call in calls]
        self.assertEqual(arguments[0], ['int', 'bool'])
        self.assertIsNone(arguments[1])
        self.assertIsNone(arguments[2])

    def test_switch_extension_receivers_exclude_shadowed_members(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class A {
            string text;
            void Run(object key, string parameter) {
                switch (key) {
                    case 0: text.Extract(); parameter.Extract(); break;
                }
                switch (key) {
                    case int text: text.Extract(); break;
                }
                switch (key) {
                    case 1: { object text = new object(); text.Extract(); break; }
                }
                switch (key) {
                    case 2: { object text = new object(); break; }
                    case 3: text.Extract(); break;
                }
            }
        }'''
        codec, tree = parse_source(raw)
        methods, calls, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['A'])
        bindings.scalar_members['A', 'text'] = ('string', False, True, False, False, False)
        receivers = [call.child_by_field_name('function').child_by_field_name('expression') for call in calls]
        kinds = [primitive_receiver(receiver, methods[0], 'A', raw, codec, bindings) for receiver in receivers]
        self.assertEqual(kinds, [None, 'string', None, 'object', None])

    def test_substring_requires_scoped_instance_conversion_and_overload_proof(self):
        import json
        from pathlib import Path
        from csharp_extension_binding import ExtensionBindings
        from csharp_receiver_binding import ReceiverBindings
        from csharp_scalar_binding import ScalarSignature, InterpolatedStringValue
        metadata = Path(__file__).with_name('tests') / 'binding' / 'string_substring_extension_instance_exclusion.json'
        types = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                 for name, (kind, bases, members, indexer, *rest) in json.loads(metadata.read_text()).items()}
        bindings = ReceiverBindings([], external_types=types)
        extensions = bindings.extension_bindings = ExtensionBindings()
        enum = '@external::System.StringComparison'
        pair = ('N.Text', 'Case.cs', 1, 1)
        left = ('N.Text', 'Case.cs', 2, 1)
        comparison = ('N.Text', 'Case.cs', 3, 1)
        def row(location, formals, required):
            signature = ScalarSignature(['string', *formals], ['s', *[str(i) for i in range(len(formals))]],
                                        [False, *[i >= required for i in range(len(formals))]])
            return ('N', location, 'string', len(formals), True, formals, False, None, True, required, signature)
        extensions.methods['Substring'] = [row(pair, ['string', 'string', enum], 2),
                                           row(left, ['string', 'int', enum], 2),
                                           row(comparison, ['string', enum], 1)]
        scope = {'', 'N'}
        def resolve(values, verified=True):
            return extensions.resolve('Substring', 'string', len(values), scope, values,
                                      bindings=bindings, scoped_verified=verified)
        self.assertEqual(resolve(['string', 'string']), pair)
        self.assertIsNone(resolve(['int', 'int']))
        self.assertIsNone(resolve(['string', 'string'], False))
        self.assertIsNone(resolve([InterpolatedStringValue('string'), 'string']))
        self.assertIsNone(resolve(['string', 'int']))  # possible zero-to-enum competitor
        string = types['System.String']
        types['System.String'] = string[:23]  # known implicit operator without sole exact proof
        self.assertIsNone(resolve(['string', 'string']))
        self.assertEqual(resolve(['string', 'int', enum]), left)  # native max arity already excluded
        types['System.String'] = string
        integer = types['System.Int32']
        types['System.Int32'] = integer[:14] + (True,) + integer[15:]
        self.assertIsNone(resolve(['string', 'string']))
        types['System.Int32'] = integer
        types['System.String'] = string[:11] + ({'Substring': ('string', (('int',), ('int', 'int'), ('string',)))},) + string[12:]
        self.assertIsNone(resolve(['string', 'string']))
        types['System.String'] = string
        obj = list(types['System.Object'])
        obj[22], obj[26] = frozenset({'Substring'}), {'Substring': ('N',)}
        types['System.Object'] = tuple(obj)
        self.assertIsNone(resolve(['string', 'string']))
        obj[26] = {'Substring': ('Other',)}
        types['System.Object'] = tuple(obj)
        self.assertEqual(resolve(['string', 'string']), pair)
        extensions.methods['Substring'].append(('N', ('N.Unknown', 'Case.cs', 4, 1), 'string', 2, False,
                                                  None, False, None, False, 0, None))
        self.assertIsNone(resolve(['string', 'string']))

    def test_extension_string_results_require_applicable_framework_signature(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class Reader {
            void Run(string text, int index) {
                text.Substring(index).Flag();
                text.Substring(true).Flag();
                text.Replace("a", "b").Flag();
                text.Replace(1, 2).Flag();
            }
        }'''
        codec, tree = parse_source(raw)
        methods, receivers, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if raw[function.start_byte:function.end_byte].endswith(b'.Flag'):
                    receivers.append(function.child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['Reader'])
        kinds = [primitive_receiver(receiver, methods[0], 'Reader', raw, codec, bindings) for receiver in receivers]
        self.assertEqual(kinds, ['string', None, 'string', None])

    def test_declared_array_for_body_requires_nonshadowing_header(self):
        from csharp_extension_binding import declared_array_element
        cases = [
            ('for (int i = 0; i < 2; i++) foreach (int n in nums) groups.Visit(g => {});', 'string'),
            ('for (int groups = 0; groups < 2; groups++) groups.Visit(g => {});', None),
            ('for (; value is string pattern; ) groups.Visit(g => {});', None),
            ('for (groups.Visit(g => {}); ; ) {}', None),
        ]
        for statement, expected in cases:
            with self.subTest(statement=statement):
                raw = ('class C { void Run(int[] nums, object value) { string[] groups = new string[0]; ' +
                       statement + ' } }').encode()
                codec, tree = parse_source(raw)
                method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
                pending, call = [method], None
                while pending:
                    node = pending.pop()
                    if node.type == 'invocation_expression':
                        call = node
                        break
                    pending.extend(node.named_children)
                receiver = call.child_by_field_name('function').child_by_field_name('expression')
                self.assertEqual(declared_array_element(receiver, method, 'C', raw, codec, ReceiverBindings(['C']), {}), expected)

    def test_array_string_setter_requires_exact_string_indexer_and_public_setter(self):
        from csharp_extension_binding import array_lambda_string_setter
        raw = b"""using Lib; class C { void Run(Band band, string prefix, string[] groups) {
            groups.Visit(g => band.Columns[prefix+g].Header.Caption = g);
        }}"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        call = method.child_by_field_name('body').named_children[0].named_children[0]
        expression = call.child_by_field_name('arguments').named_children[0].named_children[0]
        assignment = expression.child_by_field_name('body')
        obj = ('class', (), frozenset(), '')
        external = {'System.Object': obj,
                    'Lib.Band': ('class', ('System.Object',), frozenset({'Columns'}), '', {'Columns': '@external::Lib.Columns'}),
                    'Lib.Columns': ('class', ('System.Object',), frozenset({'Item'}), '@external::Lib.Column', {}, {}, (('string',),)),
                    'Lib.Column': ('class', ('System.Object',), frozenset({'Header'}), '', {'Header': '@external::Lib.Header'}),
                    'Lib.Header': ('class', ('System.Object',), frozenset({'Caption'}), '') + (None,)*31 + ({'Caption':'string'},)}
        bindings = ReceiverBindings(['C'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        def check():
            return array_lambda_string_setter(assignment, 'g', 'string', method, 'C', raw, codec, bindings, aliases)
        self.assertTrue(check())
        header = external['Lib.Header']
        external['Lib.Header'] = header[:35] + ({'Caption':'object'},)
        self.assertFalse(check())
        external['Lib.Header'] = header[:35]
        self.assertFalse(check())
        external['Lib.Header'] = header
        external['Lib.Columns'] = external['Lib.Columns'][:6] + ((('int',),),)
        self.assertFalse(check())

    def test_array_member_lambda_requires_object_absence_and_declared_array(self):
        from csharp_extension_binding import array_lambda_member, declared_array_element
        raw = b'class C { void Run() { fields.Visit(x => x.Name); } }'
        codec, tree = parse_source(raw)
        pending, method, access, receiver = [tree.root_node], None, None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'member_access_expression':
                if raw[node.start_byte:node.end_byte] == b'x.Name':
                    access = node
                else:
                    receiver = node.child_by_field_name('expression')
            pending.extend(node.named_children)
        external = {'System.Object': ('class', (), frozenset(), ''),
                    'Lib.Item': ('class', ('System.Object',), frozenset({'Name'}), '', {'Name': 'string'})}
        bindings = ReceiverBindings(['C'], external_types=external)
        bindings.classes.add('C')
        bindings.scalar_members['C', 'fields'] = ('@external::Lib.Item[]', False, True, False, False, False)
        self.assertEqual(declared_array_element(receiver, method, 'C', raw, codec, bindings, {}), '@external::Lib.Item')
        self.assertEqual(array_lambda_member(access, 'x', '@external::Lib.Item', 'C', raw, codec, bindings), 'string')
        self.assertIsNone(array_lambda_member(access, 'other', '@external::Lib.Item', 'C', raw, codec, bindings))
        external['System.Object'] = ('class', (), frozenset({'Name'}), '')
        self.assertIsNone(array_lambda_member(access, 'x', '@external::Lib.Item', 'C', raw, codec, bindings))
        bindings.scalar_members['C', 'fields'] = ('@external::System.Collections.Generic.List`1<external::Lib.Item>', False, True, False, False, False)
        self.assertIsNone(declared_array_element(receiver, method, 'C', raw, codec, bindings, {}))

    def test_source_instance_action_signature_rejects_duplicate_overloads(self):
        raw = b"""using System; class Vec<T> {
            public void Visit(Action<T> action) {}
            public void Visit(Action<object> action) {}
        }"""
        codec, tree = parse_source(raw)
        owner = 'Vec' + chr(96) + '1'
        action = 'System.Action' + chr(96) + '1'
        bindings = ReceiverBindings([owner], external_types={
            action: ('class', ('System.MulticastDelegate',), frozenset(), '')})
        bindings.classes.add(owner)
        bindings.kinds[owner] = 'class'
        bindings.type_parameters[owner] = ('T',)
        declaration = tree.root_node.named_children[-1]
        aliases = bindings.aliases(tree, raw, codec)
        first, second = declaration.child_by_field_name('body').named_children
        bindings.add_source_action_method(owner, 'Visit', first, raw, codec, aliases, (1,1), True)
        self.assertEqual(bindings.source_action_methods[(owner,'Visit')], ('!T', True))
        bindings.add_source_action_method(owner, 'Visit', second, raw, codec, aliases, (1,1), True)
        self.assertIsNone(bindings.source_action_methods[(owner,'Visit')])

    def test_typeof_array_result_requires_exact_cli_type_and_signature(self):
        from csharp_extension_binding import external_array_invocation
        raw = b"class C<T> { void Run() { var items = typeof(T).GetProperties(); } }"
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        statement = method.child_by_field_name('body').named_children[0]
        variable = statement.named_children[0].named_children[-1]
        call = variable.named_children[-1]
        value = '@external::System.Reflection.PropertyInfo'
        external = {'System.Type': ('class', ('System.Object',), frozenset({'GetProperties'}), '',
                                     {}, {'GetProperties':(value,((),))}),
                    'System.Reflection.PropertyInfo': ('class', ('System.Object',), frozenset(), '')}
        bindings = ReceiverBindings(['C'], external_types=external)
        self.assertEqual(external_array_invocation(call, method, 'C', raw, codec, bindings, {}), value)
        external['System.Type'] = external['System.Type'][:5]
        self.assertIsNone(external_array_invocation(call, method, 'C', raw, codec, bindings, {}))
        del external['System.Type']
        self.assertIsNone(external_array_invocation(call, method, 'C', raw, codec, bindings, {}))

    def test_indexer_deconstruction_arithmetic_requires_dominating_typed_locals(self):
        from csharp_scalar_binding import indexer_scalar_arguments
        raw = b"""class C { void Run(dynamic unknown, int[] items) {
            foreach (int item in items) {
                Grid[row, col + 1].Touch();
                (int row, int col) = (1, 2);
                Grid[row, col + 1].Touch();
                Grid[row - 1, col * 2].Touch();
                Grid[row, unknown + 1].Touch();
                Grid[a: row, b: col + 1].Touch();
                { (int inner, int other) = (1, 2); Grid[inner, other + 1].Touch(); }
                Grid[inner, col + 1].Touch();
            }
        }}"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        pending, nodes = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'element_access_expression':
                nodes.append(node)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['C'])
        values = [indexer_scalar_arguments(node, method, 'C', raw, codec, bindings, {}) for node in nodes]
        self.assertEqual(values, [None, ['int', 'int'], ['int', 'int'], None, None,
                                  ['int', 'int'], None])

    def test_lambda_typed_local_extension_excludes_unknown_parameter_and_capture(self):
        from csharp_extension_binding import ExtensionBindings

        raw = b"""class C { void Run(object unknown) {
            string captured = "";
            System.Action<object> action = item => {
                string known = "";
                known.Valid(); item.Valid();
                var inferred = unknown;
                inferred.Valid(); captured.Valid();
                known.Valid(unknown);
            };
        }}"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        pending, calls = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['C'])
        extensions = ExtensionBindings()
        location = ('E.Ext', 'A.cs', 1, 1)
        signature = ScalarSignature(['object'], ['value'], [False])
        row = ('E', location, 'object', 0, True, [], False, None, True, 0, signature)
        extensions.methods['Valid'] = [row]
        def actual(call):
            result = extensions.typed_lambda_local_call(call, method, 'C', raw, codec, bindings, {}, {'E'})
            return result[0][2] if result else None
        self.assertEqual([actual(call) for call in calls], [location, None, None, None, None])
        extensions.methods['Valid'].append(row)
        self.assertIsNone(actual(calls[0]))

    def test_anonymous_object_extension_uses_names_not_guessed_property_types(self):
        from csharp_extension_binding import ExtensionBindings

        raw = b"""class C { void Run(object unknown) {
            var value = new { Item = Mystery() }; value.Render();
            var collision = new { Render = unknown }; collision.Render();
            var projected = new { Render }; projected.Render();
            object declared = new { Item = unknown }; declared.Render();
            new { Item = Mystery() }.Render();
        }}"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        invocations = [c.named_children[0] for c in method.child_by_field_name('body').named_children
                       if c.type == 'expression_statement']
        bindings = ReceiverBindings(['C'])
        extensions = ExtensionBindings()
        location = ('E.Ext', 'A.cs', 1, 1)
        signature = ScalarSignature(['object'], ['value'], [False])
        row = ('E', location, 'object', 0, True, [], False, None, True, 0, signature)
        extensions.methods['Render'] = [row]
        def actual(call):
            result = extensions.anonymous_object_call(call, method, 'C', raw, codec, bindings, {}, {'E'})
            return result[0][2] if result else None
        self.assertEqual([actual(call) for call in invocations], [location, None, None, None, location])
        bindings.global_var_alias = True
        self.assertIsNone(actual(invocations[0]))
        self.assertEqual(actual(invocations[-1]), location)
        bindings.global_var_alias = False
        generic = ScalarSignature(['~0'], ['value'], [False], generic_arity=1)
        extensions.methods['Render'].append(('E', ('E.Ext', 'A.cs', 2, 1), 'generic', 0,
                                             False, None, False, None, True, 0, generic))
        self.assertIsNone(actual(invocations[0]))

    def test_captured_named_tuple_argument_requires_exact_identity_and_scope(self):
        from csharp_scalar_binding import captured_tuple_argument_type, exact_tuple_identity_winner

        raw = b"""class C { void Run() {
            (int x, int y) size = (1, 2);
            void Good() { Target(size); }
            static void NoCapture() { Target(size); }
            void Shadow(int size) { Target(size); }
            void Before() { Target(later); }
            (int x, int y) later = (1, 2);
            var inferred = (1, 2);
            void Unknown() { Target(inferred); }
        }}"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        functions = [node for node in method.child_by_field_name('body').named_children
                     if node.type == 'local_function_statement']
        bindings = ReceiverBindings(['C'])
        tuple_value = '@tuple::<#int,#int>'
        def actual(spelling, method):
            return captured_tuple_argument_type(spelling, method, 'C', raw, codec, bindings, {})
        self.assertEqual(actual('size', functions[0]), tuple_value)
        self.assertIsNone(actual('size', functions[1]))
        self.assertIsNone(actual('size', functions[2]))
        self.assertIsNone(actual('later', functions[3]))
        self.assertIsNone(actual('inferred', functions[4]))
        other = '@tuple::<#long,#long>'
        signatures = {
            1: ScalarSignature(['string', tuple_value, 'byte[]'], ['key', 'size', 'data'], [False, False, True]),
            2: ScalarSignature(['string', other], ['key', 'wide'], [False, False]),
            3: ScalarSignature(['string', 'object'], ['key', 'value'], [False, False]),
        }
        self.assertEqual(exact_tuple_identity_winner(['string', tuple_value], [1, 2, 3], signatures, bindings), 1)
        self.assertIsNone(exact_tuple_identity_winner(['string', tuple_value], [2, 3], signatures, bindings))
        from csharp_scalar_binding import select_overload
        self.assertEqual(select_overload(['string', tuple_value], [3], {3: signatures[3]}, require_scalar=True, bindings=bindings), 3)
        self.assertIsNone(exact_tuple_identity_winner(ScalarArguments(['string', tuple_value], ['key', 'size']),
                                                      [1, 2, 3], signatures, bindings))
        self.assertIsNone(exact_tuple_identity_winner(['string', tuple_value], [1, 4],
                                                      {**signatures, 4: None}, bindings))
        self.assertIsNone(exact_tuple_identity_winner(['string', tuple_value], [1, 4],
                                                      {**signatures, 4: signatures[1]}, bindings))

    def test_source_this_action_block_rejects_unknown_func_and_value_returns(self):
        from csharp_extension_binding import ExtensionBindings

        raw = b"""using System;
        class C {
            void Run() {
                this.Apply(() => { Work(); });
                this.Apply(() => { return 1; });
                this.Apply(() => 1);
                this.Apply(async () => { Work(); });
                this.Apply(x => { Work(); });
                this.Apply(() => { Action x = () => { return; }; Work(); });
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        calls = [statement.named_children[0] for statement in method.child_by_field_name('body').named_children]
        action = ('class', ('System.MulticastDelegate',), frozenset({'Invoke'}), '',
                  {}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                  None, frozenset(), None, None, {}, ())
        stream = ('class', ('System.Object',), frozenset(), '')
        types = {'System.Object': ('class', (), frozenset(), ''), 'System.IO.Stream': stream,
                 'System.Action': action}
        bindings = ReceiverBindings(['C'], external_types=types)
        bindings.classes.add('C')
        bindings.kinds['C'] = 'class'
        bindings.base_types.add('C')
        bindings.bases['C'] = ('C', 'external::System.IO.Stream')
        bindings.type_bases['C'] = [bindings.bases['C']]
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        formal = '@external::System.IO.Stream'
        signature = ScalarSignature([formal, '@external::System.Action', 'bool'],
                                    ['value', 'action', 'sync'], [False, False, True])
        location = ('E.Ext', 'A.cs', 1, 1)
        func_location = ('E.Ext', 'A.cs', 2, 1)
        row = ('E', location, None, 2, False, None, True, formal, True, 1, signature)
        func = ('E', func_location, None, 1, False, None, True, formal, False, 1, None)
        extensions.methods['Apply'] = [row, func]
        def actual(call=calls[0]):
            result = extensions.source_this_action_block_call(call, method, 'C', raw, codec, bindings, aliases, {'E'})
            return result[0][2] if result else None
        self.assertIsNone(actual())
        extensions.zero_input_func_shapes[func_location] = formal
        self.assertEqual([actual(call) for call in calls], [location, None, None, None, None, location])
        types['System.IO.Stream'] = ('class', ('System.Object',), frozenset({'Apply'}), '')
        self.assertIsNone(actual())
        types['System.IO.Stream'] = stream
        bindings.type_bases['C'] = []
        self.assertIsNone(actual())
        bindings.type_bases['C'] = [bindings.bases['C']]
        extensions.methods['Apply'].append(row)
        self.assertIsNone(actual())

    def test_source_this_func_getter_requires_exact_return_and_known_competitors(self):
        from csharp_extension_binding import ExtensionBindings, zero_input_func_returns_type_parameter
        raw = b"""using System;
        class C {
            int Own { get => this.Apply(() => Value); }
            long Base { get => this.Apply(() => base.Position); }
            byte[] Vector { get => this.Apply(() => { if (Bytes.Length == 0) Bytes = null; return Bytes; }); }
            int Unknown { get => this.Apply(() => Missing); }
            int MethodGroup { get => this.Apply(() => Work); }
            int WrongType { get => this.Apply(() => Name); }
            int Multiple { get => this.Apply(() => { if (Value == 0) return Value; return Value; }); }
            int VoidBlock { get => this.Apply(() => { Work(); }); }
            int InvalidLambda { get => this.Apply(x => Value); }
            int Setter { set => this.Apply(() => Value); }
            static int StaticGetter { get => this.Apply(() => Value); }
        }"""
        codec, tree = parse_source(raw)
        members = tree.root_node.named_children[-1].child_by_field_name('body').named_children
        calls = [member.child_by_field_name('accessors').named_children[0].child_by_field_name('body').named_children[0]
                 for member in members]
        action = ('class', ('System.MulticastDelegate',), frozenset({'Invoke'}), '',
                  {}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                  None, frozenset(), None, None, {}, ())
        stream = ('class', ('System.Object',), frozenset({'Position'}), '', {'Position': 'long'})
        types = {'System.Object': ('class', (), frozenset(), ''), 'System.IO.Stream': stream,
                 'System.Action': action}
        bindings = ReceiverBindings(['C'], external_types=types)
        bindings.classes.add('C')
        bindings.kinds['C'] = 'class'
        bindings.base_types.add('C')
        bindings.bases['C'] = ('C', 'external::System.IO.Stream')
        bindings.type_bases['C'] = [bindings.bases['C']]
        for name, kind in [('Value','int'),('Bytes','byte[]'),('Name','string')]:
            bindings.scalar_members['C',name] = (kind, False, True, True, True, False)
        bindings.scalar_members['C','Work'] = None
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        formal = '@external::System.IO.Stream'
        signature = ScalarSignature([formal, '@external::System.Action', 'bool'],
                                    ['value','action','sync'], [False,False,True])
        action_location = ('E.Ext','A.cs',1,1)
        func_location = ('E.Ext','A.cs',2,1)
        row = ('E', action_location, None, 2, False, None, True, formal, True, 1, signature)
        func = ('E', func_location, None, 1, False, None, True, formal, False, 1, None)
        extensions.methods['Apply'] = [row,func]
        extensions.zero_input_func_shapes[func_location] = formal
        def selected(call, member, namespaces={'E'}):
            result = extensions.source_this_func_getter_call(call, member, 'C', raw, codec, bindings, aliases, namespaces)
            return result[0][2] if result else None
        def results():
            return [selected(call, member) for call, member in zip(calls,members)]
        self.assertEqual(results(), [None]*len(calls))  # input shape alone does not prove T return
        extensions.zero_input_func_result_shapes[func_location] = formal
        self.assertEqual(results(), [func_location]*3 + [None]*8)
        self.assertIsNone(selected(calls[0], members[0], {'Unrelated'}))
        bindings.scalar_members['C','Value'] = ('int',False,False,True,True,False)
        self.assertIsNone(selected(calls[0],members[0]))
        bindings.scalar_members['C','Value'] = ('int',False,True,True,True,False)
        types['System.IO.Stream'] = ('class', ('System.Object',), frozenset({'Apply','Position'}), '', {'Position':'long'})
        self.assertIsNone(selected(calls[0],members[0]))
        types['System.IO.Stream'] = stream
        bindings.type_bases['C'] = []
        self.assertIsNone(selected(calls[0],members[0]))
        bindings.type_bases['C'] = [bindings.bases['C']]
        extensions.methods['Apply'].append(('E', ('E.Other','B.cs',1,1), None, 1, False, None,
                                           True, formal, False, 1, None))
        self.assertIsNone(selected(calls[0],members[0]))
        extensions.methods['Apply'].pop()
        # Source generic return slot must be exactly T and unconstrained.
        declarations = b"""static class E {
            static T Good<T>(System.Func<T> call) => call();
            static int Wrong<T>(System.Func<T> call) => 0;
            static T Constrained<T>(System.Func<T> call) where T : class => call();
        }"""
        code, shape_tree = parse_source(declarations)
        rows = shape_tree.root_node.named_children[0].child_by_field_name('body').named_children
        self.assertEqual([zero_input_func_returns_type_parameter(n,declarations,code) for n in rows],
                         [True,False,False])

    def test_external_zero_action_this_requires_exact_signature_and_void_block(self):
        from csharp_extension_binding import ExtensionBindings

        raw = b"""using System;
        using System.IO;
        class C : MemoryStream {
            void Run(EventArgs args) {
                args.Apply(() => { Work(); }, this);
                args.Apply(() => { return 1; }, this);
                args.Apply(async () => { Work(); }, this);
                args.Apply(() => { Work(); }, new MemoryStream());
                args.Apply(value => { Work(); }, this);
                args.Apply(() => { System.Action x = () => {}; Work(); }, this);
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        calls = [statement.named_children[0] for statement in method.child_by_field_name('body').named_children]
        action = ('class', ('System.MulticastDelegate',), frozenset({'Invoke'}), '',
                  {}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                  None, frozenset(), None, None, {}, ())
        event = ('class', ('System.Object',), frozenset(), '')
        types = {'System.EventArgs': event, 'System.Object': ('class', (), frozenset(), ''),
                 'System.IO.Stream': ('class', ('System.Object',), frozenset(), ''),
                 'System.IO.MemoryStream': ('class', ('System.IO.Stream',), frozenset(), ''),
                 'System.Action': action}
        bindings = ReceiverBindings(['C'], external_types=types)
        bindings.classes.add('C')
        bindings.kinds['C'] = 'class'
        bindings.type_bases['C'] = [('C', 'external::System.IO.MemoryStream')]
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        formal = '@external::System.EventArgs'
        signature = ScalarSignature([formal, '@external::System.Action', '@external::System.IO.Stream'],
                                    ['args', 'callback', 'owner'], [False] * 3)
        location = ('E.Ext', 'A.cs', 1, 1)
        row = ('E', location, None, 2, True, None, True, formal, True, 2, signature)
        extensions.methods['Apply'] = [row]
        def actual(call=calls[0]):
            result = extensions.zero_action_this_call(call, method, 'C', raw, codec, bindings, aliases, {'E'})
            return result[0][2] if result else None

        self.assertEqual(actual(), location)
        self.assertEqual([actual(call) for call in calls[1:]], [None] * 5)
        types['System.Action'] = action[:19]
        self.assertIsNone(actual())
        types['System.Action'] = action
        types['System.EventArgs'] = ('class', ('System.Object',), frozenset({'Apply'}), '')
        self.assertIsNone(actual())
        types['System.EventArgs'] = event
        extensions.methods['Apply'].append(row)
        self.assertIsNone(actual())
        extensions.methods['Apply'].pop()
        bindings.type_bases['C'] = []
        self.assertIsNone(actual())

    def test_external_class_extension_keeps_unproved_interface_candidate(self):
        from csharp_extension_binding import ExtensionBindings
        actual = '@external::Lib.Row'
        iface = '@external::Lib.Interface'
        bindings = ReceiverBindings([], external_types={
            'Lib.Row': ('class', ('System.Object',), frozenset(), ''),
            'Lib.Interface': ('interface', (), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), '')})
        extensions = ExtensionBindings()
        def row(formal, line):
            signature = ScalarSignature([formal, 'string'], ['row', 'key'], [False, False])
            return ('E', ('E.Ext', 'A.cs', line, 1), None, 1, True, ['string'], True, formal, True, 1, signature)
        extensions.methods['Pick'] = [row(actual, 1)]
        self.assertEqual(extensions.resolve_external_class('Pick', actual, 1, {'E'}, ['string'], bindings),
                         ('E.Ext', 'A.cs', 1, 1))
        extensions.methods['Pick'].append(row(iface, 2))
        self.assertIsNone(extensions.resolve_external_class('Pick', actual, 1, {'E'}, ['string'], bindings))

    def test_external_class_excludes_only_verified_enum_receiver_constraint(self):
        from csharp_extension_binding import ExtensionBindings
        actual = '@external::Lib.Row'
        bindings = ReceiverBindings([], external_types={
            'Lib.Row': ('class', ('System.Object',), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), '')})
        extensions = ExtensionBindings()
        direct = ('E.Ext', 'A.cs', 1, 1)
        other = ('Other.Ext', 'B.cs', 1, 1)
        signature = ScalarSignature([actual, 'string'], ['row', 'key'], [False, False])
        extensions.methods['Pick'] = [
            ('E', direct, None, 1, True, ['string'], True, actual, True, 1, signature),
            ('Other', other, 'generic', 1, False, None, False, None, False, 1, None)]
        self.assertIsNone(extensions.resolve_external_class('Pick', actual, 1, {'E', 'Other'}, ['string'], bindings))
        extensions.enum_receiver_signatures[other] = ScalarSignature(['~0', '~0'], ['row', 'key'],
            [False, False], generic_arity=1, constraints=[(0, '@external::System.Enum', False)])
        self.assertEqual(extensions.resolve_external_class('Pick', actual, 1, {'E', 'Other'}, ['string'], bindings), direct)

    def test_nearest_source_method_group_stops_on_hiding_or_unknown_base(self):
        bindings = ReceiverBindings(['Root','Middle','Child'])
        bindings.classes.update(('Root','Middle','Child'))
        bindings.kinds.update({name:'class' for name in ('Root','Middle','Child')})
        bindings.base_types.update(('Child','Middle'))
        bindings.bases.update({'Child':('Child','Middle'),'Middle':('Middle','Root')})
        methods = {('Root','.Change'):[0],('Middle','.Change'):[0]}
        self.assertEqual(bindings.nearest_source_method_group('Child','.Change',methods,set()),'Middle')
        self.assertIsNone(bindings.nearest_source_method_group('Child','.Change',methods,{('Child','.Change')}))
        self.assertIsNone(bindings.nearest_source_method_group('Child','.Change',methods,{('Middle','.Change')}))
        bindings.bases['Child'] = ('Child','Unknown')
        self.assertIsNone(bindings.nearest_source_method_group('Child','.Change',methods,set()))

    def test_concurrent_bag_foreach_requires_exact_enumerator_and_current_slot(self):
        bag = 'System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1'
        enumerator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        info = ('class', ('System.Object',), frozenset({'GetEnumerator'}), '', {}, {}, (), (None, ()),
                {}, None, None, {}, frozenset(), (enumerator, (0,)))
        current = ('interface', (), frozenset({'Current'}), '', {}, {}, (), (None, ()), {'Current': 0})
        external = {bag: info, enumerator: current}
        bindings = ReceiverBindings(['N.Item'], external_types=external)
        value = '@external::' + bag + '<global::N.Item>'
        self.assertEqual(bindings.concurrent_bag_foreach_element(value), 'global::N.Item')
        external[bag] = info[:13]
        self.assertIsNone(bindings.concurrent_bag_foreach_element(value))
        external[bag] = info[:13] + ((enumerator, (1,)),)
        self.assertIsNone(bindings.concurrent_bag_foreach_element(value))
        external[bag] = info
        external[enumerator] = current[:8] + ({'Current': 1},)
        self.assertIsNone(bindings.concurrent_bag_foreach_element(value))

    def test_explicit_out_scope_excludes_before_declaration_var_and_capture(self):
        raw = b"""class C { void M() {
            F(before); Get(out int before); F(before);
            Get(out var unknown); F(unknown);
            { Get(out int local); F(local); }
            F(local);
            Get(out int captured); System.Action a = () => F(captured);
        } }"""
        codec, tree = parse_source(raw)
        pending, calls, method = [tree.root_node], [], None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if raw[function.start_byte:function.end_byte] == b'F':
                    argument = node.child_by_field_name('arguments').named_children[0].named_children[0]
                    calls.append(argument)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['C'])
        def kind(node):
            typ = bindings.explicit_out_kind(node, method, raw, codec)
            return raw[typ.start_byte:typ.end_byte].decode() if typ else None
        self.assertEqual([kind(node) for node in calls], [None, 'int', None, 'int', None, None])

    def test_positive_pattern_receiver_rejects_or_negation_and_outside_path(self):
        raw = b"""class C { void M(object o, bool b) {
            if (o is int a) F(a);
            if (o is int x && x > 0) F(x);
            if (o is int y || b) F(y);
            if (o is not int z) F(z);
            if (o is int w) {} else F(w);
            if (o is int q) {} F(q);
        } }"""
        codec, tree = parse_source(raw)
        pending, calls, method = [tree.root_node], [], None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['C'])
        self.assertEqual([scalar_arguments(c, method, raw, codec, bindings, 'C', {}) for c in calls],
                         [['int'], ['int'], None, None, None, None])

    def test_negative_pattern_guard_requires_dominating_exit_and_correct_truth(self):
        raw = b"""class C { void M(object o, bool b) {
            if (o is not int a) return; F(a);
            if (!(o is int x)) throw null; F(x);
            if (o is not int y || y < 0) return; F(y);
            if (o is not int z && b) return; F(z);
            if (o is not int w) {} F(w);
            if (o is int q) return; F(q);
            if (o is not int r) return; Label: F(r);
            if (o is not int s || b) F(s);
        } }"""
        codec, tree = parse_source(raw)
        pending, calls, method = [tree.root_node], [], None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['C'])
        self.assertEqual([scalar_arguments(c, method, raw, codec, bindings, 'C', {}) for c in calls],
                         [['int'], ['int'], ['int'], None, None, None, None, None])

    def test_coalesced_source_reference_requires_identical_nominal_operands(self):
        raw = b"""class Item {} class Other {} class C {
            void Run(Item a, Item b, Other c, dynamic d) {
                (a ?? b).Touch(); (a ?? c).Touch(); (a ?? d).Touch();
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['Item', 'Other', 'C'])
        bindings.kinds.update({'Item':'class', 'Other':'class', 'C':'class'})
        calls = [s.named_children[0] for s in method.child_by_field_name('body').named_children]
        values = [bindings.receiver(c.child_by_field_name('function').child_by_field_name('expression'),
                                    method, 'C', raw, codec, {}) for c in calls]
        self.assertEqual(values, [('type', ('C', 'global::Item')), None, None])

    def test_same_name_set_only_enum_constant_requires_exact_declaration_visibility(self):
        raw = b"""namespace N {
            enum Mode { Ready }
            class Other { public int Ready {get;set;} }
            class B { protected Mode Mode { set { var x = Mode.Ready; } } }
            class C : B {
                Mode Good() => Mode.Ready;
                int Shadow(Other Mode) => Mode.Ready;
                static Mode Static() => Mode.Ready;
                Mode Missing() => Mode.Absent;
                object Context() => new System.Func<Mode>(() => Mode.Ready);
            }
        }"""
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['N.Mode', 'N.Other', 'N.B', 'N.C'])
        bindings.enum_members['N.Mode'] = {'Ready'}
        bindings.classes.update(('N.B', 'N.C'))
        bindings.base_types.add('N.C')
        bindings.bases['N.C'] = ('N.C', 'global::N.B')
        bindings.scalar_members['N.B', 'Mode'] = ('@global::N.Mode', False, False, False, False, False)
        bindings.set_only_enum_properties['N.B', 'Mode'] = ('@global::N.Mode', False, False, True)
        aliases = bindings.aliases(tree, raw, codec)
        namespace = tree.root_node.named_children[0]
        base, cls = [node for node in namespace.child_by_field_name('body').named_children
                     if node.type == 'class_declaration'][-2:]
        property_node = base.child_by_field_name('body').named_children[0]
        methods = cls.child_by_field_name('body').named_children
        def actual(method, owner='N.C'):
            pending = [method]
            while pending:
                node = pending.pop()
                if node.type == 'member_access_expression':
                    qualifier = node.child_by_field_name('expression')
                    if qualifier and raw[qualifier.start_byte:qualifier.end_byte] == b'Mode':
                        return bindings.same_name_set_only_enum_constant(node, method, owner, raw, codec, aliases)
                pending.extend(reversed(node.named_children))
            return None
        self.assertEqual(actual(property_node, 'N.B'), 'N.Mode')
        self.assertEqual([actual(method) for method in methods], ['N.Mode', None, None, None, None])
        self.assertIsNone(bindings.scalar_member('N.B', 'Mode', 'N.B'))
        self.assertIsNone(bindings.scalar_member('N.C', 'Mode', 'N.C'))
        # A private declaration can prove its own constant but not a
        # hidden/inaccessible inherited value.
        bindings.set_only_enum_properties['N.B', 'Mode'] = ('@global::N.Mode', False, False, False)
        self.assertEqual(actual(property_node, 'N.B'), 'N.Mode')
        self.assertIsNone(actual(methods[0]))
        bindings.set_only_enum_properties['N.B', 'Mode'] = ('@global::N.Mode', False, False, True)
        bindings.scalar_members['N.C', 'Mode'] = ('@global::N.Other', False, True, False, False, False)
        self.assertIsNone(actual(methods[0]))
        del bindings.scalar_members['N.C', 'Mode']
        bindings.scalar_members['N.B', 'Mode'] = ('@global::N.Mode', False, True, True, True, True)
        self.assertIsNone(actual(methods[0]))

    def test_same_name_enum_parameter_constant_requires_exact_unshadowed_declaration(self):
        raw = b"""namespace N {
            enum Mode { Ready }
            class Other { public int Ready {get;set;} }
            class C {
                static Mode Good(Mode Mode) => Mode.Ready;
                int OtherType(Other Mode) => Mode.Ready;
                object Unknown(dynamic Mode) => Mode.Ready;
                object Nullable(Mode? Mode) => Mode.Ready;
                object ByRef(ref Mode Mode) => Mode.Ready;
                object NotNamed(Mode other) => Mode.Ready;
                object Qualified(N.Mode Mode) => Mode.Ready;
                object Scoped(Mode Mode) => new System.Func<Mode>(() => Mode.Ready);
                object WrongMember(Mode Mode) => Mode.Absent;
                void GoodLoop(Mode Mode, int[] arr) { foreach (var item in arr) { var a = Mode.Ready; } }
                void BadLoop(Mode Mode, Other[] arr) { foreach (var Mode in arr) { var a = Mode.Ready; } }
                void BadTuple(Mode Mode, (int, int)[] arr) { foreach (var (x,y) in arr) { var a = Mode.Ready; } }
            }
        }"""
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['N.Mode', 'N.Other', 'N.C'])
        bindings.enum_members['N.Mode'] = {'Ready'}
        aliases = bindings.aliases(tree, raw, codec)
        namespace = tree.root_node.named_children[0]
        cls = [node for node in namespace.child_by_field_name('body').named_children if node.type == 'class_declaration'][-1]
        methods = cls.child_by_field_name('body').named_children
        def actual(method):
            pending = [method]
            while pending:
                node = pending.pop()
                if node.type == 'member_access_expression':
                    qualifier = node.child_by_field_name('expression')
                    if qualifier and raw[qualifier.start_byte:qualifier.end_byte] == b'Mode':
                        return bindings.same_name_enum_parameter_constant(node, method, 'N.C', raw, codec, aliases)
                pending.extend(reversed(node.named_children))
            return None
        self.assertEqual([actual(method) for method in methods], ['N.Mode'] + [None] * 8 + ['N.Mode', None, None])
        bindings.external_types['N.Mode'] = ('struct', (), frozenset(), '')
        self.assertIsNone(actual(methods[0]))

    def test_static_field_enum_constant_requires_identity_not_same_name_value(self):
        raw = b'namespace N { class Caller { static object value = new[] { Mode.Ready }; } }'
        codec, tree = parse_source(raw)
        pending, field, access = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'variable_declarator':
                field = node
            if node.type == 'member_access_expression':
                access = node
            pending.extend(node.named_children)
        caller, enum = 'N.Caller', 'N.Mode'
        b = ReceiverBindings([caller, enum])
        b.classes.add(caller)
        b.enum_members[enum] = frozenset({'Ready'})
        def actual():
            return b.static_field_enum_constant(access, field, caller, raw, codec, {})
        self.assertEqual(actual(), enum)
        key = caller, 'Mode'
        b.scalar_members[key] = ('@global::N.Mode', False, True, True, True, False)
        self.assertEqual(actual(), enum)
        b.scalar_members[key] = ('@global::N.Other', False, True, True, True, False)
        self.assertIsNone(actual())
        b.scalar_members[key] = ('@global::N.Mode', True, True, True, True, False)
        self.assertIsNone(actual())

    def test_imported_static_field_constants_require_lexical_type_and_shadow_evidence(self):
        raw = b'using Metadata; using Other; using Third; namespace N { class C : Lib.Base { static object value = new[] { (Mode.Ready, Labels.Text) }; } }'
        codec, tree = parse_source(raw)
        field, accesses, pending = None, {}, [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'variable_declarator':
                field = node
            if node.type == 'member_access_expression':
                accesses[raw[node.start_byte:node.end_byte]] = node
            pending.extend(node.named_children)
        owner, enum, labels = 'N.C', 'Metadata.Mode', 'Metadata.Labels'
        base = ('class', ('System.Object',), frozenset(), '', {}, {}, (), (None, ()),
                {}, None, None, {}, frozenset(), None, False, frozenset())
        obj = base[:1] + ((),) + base[2:]
        def binding(extra=None, external_base=base):
            external = {'Lib.Base': external_base, 'System.Object': obj}
            external.update(extra or {})
            b = ReceiverBindings([owner, enum, labels], external_types=external)
            b.classes.update({owner, labels})
            b.base_types.add(owner)
            b.bases[owner] = (owner, 'external::Lib.Base')
            b.type_bases[owner] = [b.bases[owner]]
            b.enum_members[enum] = frozenset({'Ready'})
            b.scalar_members[(labels, 'Text')] = ('string', True, True, True, True, False)
            return b, b.aliases(tree, raw, codec)
        def actual(b, aliases):
            return (b.static_field_enum_constant(accesses[b'Mode.Ready'], field, owner, raw, codec, aliases),
                    b.static_field_source_member_owner(accesses[b'Labels.Text'], field, owner, raw, codec, aliases))
        b, aliases = binding()
        self.assertEqual(actual(b, aliases), (enum, labels))
        b.scalar_members[(owner, 'Mode')] = ('@global::Metadata.Mode', False, True, True, True, False)
        self.assertEqual(actual(b, aliases), (enum, labels))
        b.scalar_members[(owner, 'Mode')] = ('@global::Metadata.Mode', True, True, True, True, False)
        self.assertEqual(actual(b, aliases), (None, labels))
        b.scalar_members[(owner, 'Labels')] = ('string', True, True, True, True, False)
        self.assertEqual(actual(b, aliases), (None, None))
        self.assertEqual(actual(*binding(external_base=base[:15])), (None, None))
        self.assertEqual(actual(*binding(external_base=base[:-1] + (frozenset({'Mode'}),))), (None, labels))
        self.assertEqual(actual(*binding(extra={'Other.Mode': base})), (None, labels))
        self.assertEqual(actual(*binding(extra={'Other.Mode': base, 'Third.Mode': base})), (None, labels))
        b, aliases = binding()
        b.scalar_members[(labels, 'Text')] = ('string', False, True, True, True, False)
        self.assertEqual(actual(b, aliases), (enum, None))
        b.scalar_members[(labels, 'Text')] = ('string', True, True, False, False, False)
        self.assertEqual(actual(b, aliases), (enum, None))

    def test_qualified_enum_namespace_rejects_opaque_or_shadowing_base(self):
        raw = b'namespace N { class Caller : Lib.Base { void Read() { _ = Metadata.Mode.Ready; } } }'
        codec, tree = parse_source(raw)
        pending, method, access = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'member_access_expression' and raw[node.start_byte:node.end_byte] == b'Metadata.Mode.Ready':
                access = node
            pending.extend(node.named_children)
        caller, enum = 'N.Caller', 'Metadata.Mode'
        external = {
            'Lib.Base': ('class', ('System.Object',), frozenset(), '', {}, {}, (), (None,()),
                         {}, None, None, {}, frozenset(), None, False, frozenset()),
            'System.Object': ('class', (), frozenset(), '', {}, {}, (), (None,()),
                              {}, None, None, {}, frozenset(), None, False, frozenset()),
        }
        def binding(types):
            b = ReceiverBindings(types, external_types=external)
            b.classes.add(caller)
            b.base_types.add(caller)
            b.bases[caller] = (caller, 'external::Lib.Base')
            b.type_bases[caller] = [b.bases[caller]]
            b.enum_members[enum] = frozenset({'Ready'})
            return b
        b = binding([caller, enum])
        def actual(b):
            return b.qualified_source_enum_constant(access, method, caller, raw, codec, {})
        self.assertEqual(actual(b), enum)
        self.assertIsNone(actual(binding([caller, enum, 'N.Metadata.Other'])))
        metadata = external['Lib.Base']
        external['Lib.Base'] = metadata[:-1] + (frozenset({'Metadata'}),)
        self.assertIsNone(actual(b))
        external['Lib.Base'] = metadata[:3] + metadata[3:-1]
        self.assertIsNone(actual(b))
        external['Lib.Base'] = metadata[:2] + (frozenset({'Metadata'}),) + metadata[3:]
        self.assertIsNone(actual(b))

    def test_inherited_visible_nested_type_requires_known_class_path_and_nearest_visibility(self):
        base, middle, child, unrelated = 'N.Base', 'N.Middle', 'N.Child', 'N.Other'
        nested, hidden = base + '+target', middle + '+target'
        def binding(hiding=None, opaque=False, visibility="protected"):
            types = [base, middle, child, unrelated, nested]
            if hiding is not None:
                types.append(hidden)
            b = ReceiverBindings(types)
            b.add_type(base, 'class', None, None)
            b.add_type(nested, 'struct', None, None, {visibility})
            b.add_type(middle, 'class', True, (middle, 'external::Lib.Unknown') if opaque else (middle, 'global::N.Base'))
            b.add_type(child, 'class', True, (child, 'global::N.Middle'))
            b.add_type(unrelated, 'class', None, None)
            if hiding is not None:
                b.add_type(hidden, 'struct', None, None, {hiding})
            return b
        b = binding()
        self.assertEqual(b.resolve((child, 'target')), nested)
        self.assertEqual(b.resolve((child, 'global::N.Base.target')), nested)
        self.assertIsNone(b.resolve((unrelated, 'target')))
        self.assertIsNone(b.resolve((unrelated, 'global::N.Base.target')))
        self.assertIsNone(binding('private').resolve((child, 'target')))
        self.assertEqual(binding('protected').resolve((child, 'target')), hidden)
        self.assertIsNone(binding(opaque=True).resolve((child, 'target')))
        self.assertIsNone(binding(opaque=True).resolve((child, 'global::N.Base.target')))
        for visibility in ("public", "internal"):
            b = binding(visibility=visibility)
            self.assertEqual(b.resolve((child, 'target')), nested)
            self.assertEqual(b.resolve((child, 'global::N.Base.target')), nested)
            self.assertIsNone(b.resolve((unrelated, 'target')))
            self.assertIsNone(binding('private', visibility=visibility).resolve((child, 'target')))
            self.assertIsNone(binding(opaque=True, visibility=visibility).resolve((child, 'target')))
            self.assertEqual(binding('public', visibility=visibility).resolve((child, 'target')), hidden)
            self.assertEqual(binding('internal', visibility=visibility).resolve((child, 'target')), hidden)
        self.assertIsNone(binding(visibility='private').resolve((child, 'target')))

    def test_private_sibling_nested_lookup_requires_external_base_absence(self):
        outer = 'N.Outer'
        sibling, caller = outer + '+Replacement', outer + '+Visitor'
        external = {
            'Lib.Base': ('class', ('System.Object',), frozenset(), '', {}, {}, (), (None,()),
                         {}, None, None, {}, frozenset(), None, False, frozenset()),
            'System.Object': ('class', (), frozenset(), '', {}, {}, (), (None,()),
                              {}, None, None, {}, frozenset(), None, False, frozenset()),
        }
        bindings = ReceiverBindings([outer, sibling, caller, 'N.Other'], external_types=external)
        bindings.classes.update((outer, sibling, caller))
        bindings.base_types.add(caller)
        bindings.bases[caller] = (caller, 'external::Lib.Base')
        bindings.nested_names.add((outer, 'Replacement'))
        self.assertEqual(bindings.resolve((caller,'Replacement')), sibling)
        self.assertEqual(bindings.resolve((caller,'global::N.Outer.Replacement')), sibling)
        self.assertIsNone(bindings.resolve(('N.Other','global::N.Outer.Replacement')))
        external['Lib.Base'] = external['Lib.Base'][:-1] + (frozenset({'Replacement'}),)
        self.assertIsNone(bindings.resolve((caller,'Replacement')))
        external['Lib.Base'] = external['Lib.Base'][:-1]
        self.assertIsNone(bindings.resolve((caller,'Replacement')))

    def test_switch_nested_block_receiver_obeys_local_lifetime(self):
        raw = b"""class Item {} class C { void Run(int flag, object[] values) {
            switch (flag) { case 0:
                foreach (object value in values) {
                    item.Touch();
                    Item item = new Item();
                    item.Touch();
                }
                item.Touch();
                break;
            case 1: item.Touch(); break;
            }
        }}"""
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['Item','C'])
        pending, result = [tree.root_node], []
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type != 'invocation_expression':
                continue
            function = node.child_by_field_name('function')
            if function.type != 'member_access_expression':
                continue
            method = node.parent
            while method.type != 'method_declaration':
                method = method.parent
            result.append(bindings.receiver(function.child_by_field_name('expression'), method, 'C', raw, codec, {}))
        self.assertEqual(result, [None, ('type', ('C', 'Item')), None, None])

    def test_for_header_explicit_local_receiver_has_only_loop_lifetime(self):
        raw = b"""class C { void Run(dynamic unknown) {
            F(i);
            for (int i = 0; i < 2; i++) { F(i); }
            F(i);
            for (var j = 0; j < 2; j++) { F(j); }
            F(j);
            for (var k = unknown; k < 2; k++) { F(k); }
        }}"""
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['C'])
        pending, result = [tree.root_node], []
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type != 'invocation_expression':
                continue
            argument = node.child_by_field_name('arguments').named_children[0].named_children[0]
            method = node.parent
            while method.type != 'method_declaration':
                method = method.parent
            result.append(bindings.receiver(argument, method, 'C', raw, codec, {}))
        self.assertEqual(result, [None, ('type', ('C', '#int')), None, ('type', ('C', '#int')), None, None])

    def test_switch_section_local_receiver_never_leaks_to_other_cases(self):
        raw = b"""class Item {} class C { void Run(int flag) {
            switch (flag) { case 0:
                item.Touch();
                Item item = new Item();
                item.Touch();
                break;
            case 1: item.Touch(); break;
            }
        }}"""
        for source in (raw, raw.replace(b'Item item =', b'var item =')):
            codec, tree = parse_source(source)
            bindings = ReceiverBindings(['Item', 'C'])
            pending, result = [tree.root_node], []
            while pending:
                node = pending.pop()
                pending.extend(reversed(node.named_children))
                if node.type != 'invocation_expression':
                    continue
                function = node.child_by_field_name('function')
                if function.type != 'member_access_expression':
                    continue
                method = node.parent
                while method.type != 'method_declaration':
                    method = method.parent
                result.append(bindings.receiver(function.child_by_field_name('expression'), method, 'C', source, codec, {}))
            self.assertEqual(result, [None, ('type', ('C', 'Item')), None])

    def test_nominal_dictionary_local_proof_stays_in_declaring_switch_section(self):
        raw = b"""using System.Collections.Generic;
        class C {
            void Run(int mode) {
                switch (mode) {
                    case 0:
                        entries.Touch();
                        Dictionary<string,string> entries = new Dictionary<string,string>();
                        entries.Touch();
                        var inferred = new Dictionary<string,string>();
                        inferred.Touch();
                        break;
                    case 1:
                        entries = new Dictionary<string,string>();
                        entries.Touch();
                        break;
                    case 2: {
                        Dictionary<string,string> nested = new Dictionary<string,string>();
                        nested.Touch();
                        break;
                    }
                    case 3: nested.Touch(); break;
                }
            }
        }"""
        codec, tree = parse_source(raw)
        dictionary = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        bindings = ReceiverBindings(['C'], external_types={
            dictionary: ('class', ('System.Object',), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), ''),
        })
        aliases = bindings.aliases(tree, raw, codec)
        pending, actual = [tree.root_node], []
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type != 'invocation_expression':
                continue
            function = node.child_by_field_name('function')
            if not function or function.type != 'member_access_expression':
                continue
            method = node.parent
            while method.type != 'method_declaration':
                method = method.parent
            actual.append(bindings.declared_dictionary_reference(function.child_by_field_name('expression'),
                                                                  method, 'C', raw, codec, aliases))
        expected = ('C', 'external::' + dictionary + '<#string,#string>')
        self.assertEqual(actual, [None, expected, None, None, expected, None])

    def test_cross_switch_explicit_local_requires_dominating_assignment_and_no_shadows(self):
        raw = b"""class Item {} class C { void Run(int flag, Item value) {
            switch (flag) {
            case 0: Item item = value; break;
            case 1: { item = value; item.Touch(); } break;
            case 2: { item.Touch(); } break;
            case 3: { if (flag == 0) item = value; item.Touch(); } break;
            case 4: { item = value; label: item.Touch(); } break;
            case 5: { item = value; if (flag == 0) { item.Touch(); } } break;
            case 6: { item = value; System.Action action = () => item.Touch(); } break;
            case 7: { { item = value; } item.Touch(); } break;
            case 8: { item.Touch(); item = value; } break;
            case 9: { item += value; item.Touch(); } break;
            }
        }}"""
        def results(source):
            codec, tree = parse_source(source)
            bindings = ReceiverBindings(['Item', 'C'])
            bindings.kinds['Item'] = 'class'
            pending, actual = [tree.root_node], []
            while pending:
                node = pending.pop()
                pending.extend(reversed(node.named_children))
                if node.type != 'invocation_expression':
                    continue
                function = node.child_by_field_name('function')
                if function.type != 'member_access_expression':
                    continue
                method = node.parent
                while method and method.type != 'method_declaration':
                    method = method.parent
                actual.append(bindings.receiver(function.child_by_field_name('expression'), method, 'C', source, codec, {}))
            return actual
        self.assertEqual(results(raw), [('type', ('C', 'Item'))] + [None] * 8)
        self.assertEqual(results(raw.replace(b'Item item = value;', b'var item = new Item();')), [None] * 9)
        duplicate = raw.replace(b'case 2: { item.Touch(); }', b'case 2: Item item = value;')
        self.assertIsNone(results(duplicate)[0])
        nested = raw.replace(b'case 0: Item item = value;', b'case 0: { Item item = value; }')
        self.assertIsNone(results(nested)[0])
        shadow = raw.replace(b'case 1: { item = value; item.Touch(); }',
                             b'case 1: { foreach (Item item in new Item[0]) { item = value; item.Touch(); } }')
        # The lexical foreach variable may bind on its own, but never as a
        # cross-section declaration. An unrelated shadow still resolves its
        # own exact type through receiver; no new cross-section proof needed.
        self.assertEqual(results(shadow)[0], ('type', ('C', 'Item')))

    def test_named_loop_external_nominal_and_enum_require_exact_lexical_types(self):
        raw = b"""using System; using System.Collections; using System.IO;
        class C {
            void Good(IList row, Stream pen, int[] arr) {
                foreach (var item in arr) row.Add(pen:pen, align:StringComparison.Ordinal);
            }
            void UnknownArgument(IList row, dynamic pen, int[] arr) {
                foreach (var item in arr) row.Add(pen:pen, align:StringComparison.Ordinal);
            }
            void UnknownReceiver(dynamic row, Stream pen, int[] arr) {
                foreach (var item in arr) row.Add(pen:pen, align:StringComparison.Ordinal);
            }
            void ShadowEnum(IList row, Stream pen, dynamic StringComparison, int[] arr) {
                foreach (var item in arr) row.Add(pen:pen, align:StringComparison.Ordinal);
            }
            void MissingEnum(IList row, Stream pen, int[] arr) {
                foreach (var item in arr) row.Add(pen:pen, align:StringComparison.Unknown);
            }
        }"""
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['C'], external_types={
            'System.Object': ('class', (), frozenset(), ''),
            'System.Collections.IList': ('interface', (), frozenset(), ''),
            'System.IO.Stream': ('class', ('System.Object',), frozenset(), ''),
            'System.StringComparison': ('struct', ('System.Enum',), frozenset({'Ordinal'}), ''),
            'System.Enum': ('class', ('System.Object',), frozenset(), ''),
        })
        aliases = bindings.aliases(tree, raw, codec)
        pending, actual = [tree.root_node], []
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type != 'invocation_expression':
                continue
            method = node.parent
            while method.type != 'method_declaration':
                method = method.parent
            actual.append(scalar_arguments(node, method, raw, codec, bindings, 'C', aliases))
        self.assertEqual(actual, [['@external::System.IO.Stream', '@external::System.StringComparison']] + [None] * 4)
        self.assertEqual(actual[0].names, ['pen', 'align'])

    def test_homogeneous_implicit_array_does_not_guess_common_type(self):
        raw = b"""class C { void Run(dynamic unknown) {
            F(new[] {"a", "b"}); F(new[] {1, 2});
            F(new[] {1, 2L}); F(new[] {null, "a"});
            F(new[,] {{1,2},{3,4}}); F(new[] {unknown, "a"});
            for (int i=0;i<1;i++) F(new[] {"a", "b"});
        } }"""
        codec, tree = parse_source(raw)
        pending, calls, method = [tree.root_node], [], None
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                calls.append(node)
        bindings = ReceiverBindings(['C'])
        self.assertEqual([scalar_arguments(c, method, raw, codec, bindings, 'C', {}) for c in calls],
                         [['string[]'], ['int[]'], None, None, None, None, ['string[]']])

    def test_proved_contextual_lambda_only_exposes_ordinary_zero_argument_member_call(self):
        raw = b"""class C { void Run(dynamic unknown) {
            System.Action<object> outer = value => {
                value.F(); value.F(unknown); value.F<int>();
                System.Action inner = () => value.F();
            };
        } }"""
        codec, tree = parse_source(raw)
        pending, calls, method, outer = [tree.root_node], [], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'lambda_expression' and outer is None:
                outer = node
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['C'])
        self.assertEqual([scalar_arguments(c, method, raw, codec, bindings, 'C', {}) for c in calls], [None] * 4)
        bindings.contextual_event_parameters[outer.id] = {'value': ('C', '#object')}
        self.assertEqual([scalar_arguments(c, method, raw, codec, bindings, 'C', {}) for c in calls], [[], None, None, None])

    def test_literal_arguments_survive_loop_but_not_unknown_or_anonymous_scope(self):
        raw = b"""class C { void Run(int[] items, dynamic unknown) {
            foreach (int item in items) {
                F("x"); F(item); F(unknown); F(value: "x"); F<int>(1);
                System.Action a = () => { for(int i=0;i<1;i++) F("nested"); };
            }
        } }"""
        codec, tree = parse_source(raw)
        pending, calls, method = [tree.root_node], [], None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['C'])
        values = [scalar_arguments(c, method, raw, codec, bindings, 'C', {}) for c in calls]
        self.assertEqual(values, [['string'], ['int'], None, ['string'], ['int'], None])
        self.assertEqual(values[3].names, ['value'])
        self.assertEqual(list(values[4].type_arguments), ['int'])

    def test_contextual_string_results_retain_exact_positional_signature(self):
        from csharp_extension_binding import primitive_receiver
        raw = b"""class Reader {
            void Run(string[] items, dynamic unknown) {
                foreach (string text in items) {
                    text.Replace("a", "b").Flag();
                    text.Replace(1, 2).Flag();
                    text.Replace(unknown, "b").Flag();
                    text.Replace(oldValue: "a", newValue: "b").Flag();
                }
            }
        }"""
        codec, tree = parse_source(raw)
        methods, receivers, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if raw[function.start_byte:function.end_byte].endswith(b'.Flag'):
                    receivers.append(function.child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['Reader'])
        self.assertEqual([primitive_receiver(receiver, methods[0], 'Reader', raw, codec, bindings)
                          for receiver in receivers], ['string', None, None, None])

    def test_external_array_receivers_require_element_index_not_range(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class Reader {
            void Run(Lib.Item[] items, int index, System.Range range) {
                items[index].Value.Flag();
                items[range].Value.Flag();
            }
        }'''
        codec, tree = parse_source(raw)
        methods, receivers, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                receivers.append(node.child_by_field_name('function').child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['Reader'], external_types={
            'Lib.Item': ('class', (), frozenset({'Value'}), '', {'Value': 'object'}),
            'System.Range': ('struct', (), frozenset(), ''),
        })
        kinds = [primitive_receiver(receiver, methods[0], 'Reader', raw, codec, bindings) for receiver in receivers]
        self.assertEqual(kinds, ['object', None])

    def test_scalar_elements_respect_params_loop_shadowing_and_range(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class Reader {
            string[] Values;
            void Run(params object[] Values) {
                Values[0].Flag();
                Values[1..].Flag();
                for (int i = 0; i < Values.Length; i++) Values[i].Flag();
            }
            void Read(string[] texts) {
                foreach (string Values in texts) Values.Flag();
            }
        }'''
        codec, tree = parse_source(raw)
        calls, pending = [], [(tree.root_node, None)]
        while pending:
            node, method = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                calls.append((node.child_by_field_name('function').child_by_field_name('expression'), method))
            pending.extend((child, method) for child in reversed(node.named_children))
        bindings = ReceiverBindings(['Reader'])
        bindings.scalar_element_members['Reader', 'Values'] = ('Reader', '#string[]')
        kinds = [primitive_receiver(receiver, method, 'Reader', raw, codec, bindings) for receiver, method in calls]
        self.assertEqual(kinds, ['object', None, 'object', 'string'])

    def test_property_setter_receiver_uses_implicit_parameter_type(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class Reader {
            string value;
            int Number {
                get { return value.Flag(); }
                set { value.Flag(); this.value.Flag(); }
            }
            Reader Other {
                set { value.Flag(); }
            }
        }'''
        codec, tree = parse_source(raw)
        calls, pending = [], [(tree.root_node, None)]
        while pending:
            node, member = pending.pop()
            if node.type == 'property_declaration':
                member = node
            if node.type == 'invocation_expression':
                calls.append((node.child_by_field_name('function').child_by_field_name('expression'), member))
            pending.extend((child, member) for child in reversed(node.named_children))
        bindings = ReceiverBindings(['Reader'])
        bindings.scalar_members['Reader', 'value'] = ('string', False, True, False, False, False)
        kinds = [primitive_receiver(receiver, member, 'Reader', raw, codec, bindings) for receiver, member in calls]
        self.assertEqual(kinds, ['string', 'int', 'string', None])

    def test_expression_receivers_do_not_infer_unknown_cast_or_utf8_string(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class Reader {
            void Run(object value) {
                ((string)value).Flag();
                ((Reader)value).Flag();
                "abc"u8.Flag();
                "abc".Flag();
            }
        }'''
        codec, tree = parse_source(raw)
        calls, pending = [], [(tree.root_node, None)]
        while pending:
            node, method = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                calls.append((node.child_by_field_name('function').child_by_field_name('expression'), method))
            pending.extend((child, method) for child in reversed(node.named_children))
        bindings = ReceiverBindings(['Reader'])
        kinds = [primitive_receiver(receiver, method, 'Reader', raw, codec, bindings) for receiver, method in calls]
        self.assertEqual(kinds, ['string', None, None, 'string'])

    def test_nullable_closed_list_value_preserves_only_verified_cli_reference(self):
        raw = b"""using System.Collections.Generic;
            class Item { }
            class C {
                List<Item>? Rows { get; set; }
                int? Number { get; set; }
            }"""
        codec, tree = parse_source(raw)
        fields = tree.root_node.named_children[-1].child_by_field_name('body').named_children
        list_type = 'System.Collections.Generic.List' + chr(96) + '1'
        info = ('class', ('System.Object',), frozenset(), '')
        def types(source, metadata):
            bindings = ReceiverBindings(source, external_types=metadata)
            bindings.classes.add('Item')
            bindings.kinds['Item'] = 'class'
            aliases = bindings.aliases(tree, raw, codec)
            return [bindings.value_type(field.child_by_field_name('type'), raw, codec, 'C', field, aliases)
                    for field in fields]
        self.assertEqual(types(['Item', 'C'], {list_type: info}),
                         ['@external::' + list_type + '<global::Item>', 'int?'])
        self.assertNotEqual(types(['Item', 'C', 'List' + chr(96) + '1'], {list_type: info})[0],
                            '@external::' + list_type + '<global::Item>')
        self.assertIsNone(types(['Item', 'C'], {})[0])
        self.assertIsNone(types(['Item', 'C'], {list_type: ('struct', ('System.ValueType',), frozenset(), '')})[0])

    def test_nullable_receiver_is_not_underlying_type_without_value_access(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'class Reader { void Run(int? value) { value.Flag(); value.Value.Flag(); value.GetValueOrDefault().Flag(); } }'
        codec, tree = parse_source(raw)
        methods, receivers, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if raw[function.start_byte:function.end_byte].endswith(b'.Flag'):
                    receivers.append(function.child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['Reader'])
        kinds = [primitive_receiver(receiver, methods[0], 'Reader', raw, codec, bindings) for receiver in receivers]
        self.assertEqual(kinds, [None, 'int', 'int'])

    def test_inferred_extension_lambda_rejects_possible_source_select(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'using System.Linq; class Reader { void Run(string[] values) { values.Select(value => value.Flag()); } }'
        codec, tree = parse_source(raw)
        method, receiver, pending = None, None, [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if raw[function.start_byte:function.end_byte].endswith(b'.Flag'):
                    receiver = function.child_by_field_name('expression')
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['Reader'])
        aliases = bindings.aliases(tree, raw, codec)
        self.assertEqual(primitive_receiver(receiver, method, 'Reader', raw, codec, bindings, aliases), 'string')
        bindings.linq_methods.add('Select')
        self.assertIsNone(primitive_receiver(receiver, method, 'Reader', raw, codec, bindings, aliases))

    def test_linq_predicate_requires_nominal_collection_and_framework_method(self):
        raw = b'''using System.Linq;
        using System.Collections.Generic;
        class Reader {
            void Run(List<Item> items, Item[] array, Dictionary<int, Item> map,
                     IList<Item> list, Custom custom) {
                items.FirstOrDefault(x => x.Name.Flag());
                array.FirstOrDefault(x => x.Name.Flag());
                map.FirstOrDefault(x => x.Name.Flag());
                list.FirstOrDefault(x => x.Name.Flag());
                custom.FirstOrDefault(x => x.Name.Flag());
                var alias = items;
                alias.FirstOrDefault(x => x.Name.Flag());
                items.Count(x => x.Name.Flag());
                array.Count(x => x.Name.Flag());
                array.FirstOrDefault(predicate: x => x.Name.Flag());
            }
        }'''
        codec, tree = parse_source(raw)
        pending, lambdas, method = [tree.root_node], [], None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'lambda_expression':
                lambdas.append(node)
            pending.extend(reversed(node.named_children))
        external = {
            'System.Linq.Enumerable': ('class', (), frozenset({'FirstOrDefault', 'Count'}), ''),
            'System.Collections.Generic.List'+chr(96)+'1': ('class', (), frozenset({'Count'}), ''),
            'System.Collections.Generic.Dictionary'+chr(96)+'2': ('class', (), frozenset(), ''),
            'System.Collections.Generic.IList'+chr(96)+'1': ('interface', (), frozenset(), ''),
        }
        bindings = ReceiverBindings(['Reader', 'Item', 'Custom'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        def inferred():
            return [bool(bindings.linq_parameter(node, method, 'Reader', raw, codec, aliases)) for node in lambdas]
        self.assertEqual(inferred(), [True, True, False, False, False, False, False, True, False])
        bindings.linq_methods.add('FirstOrDefault')
        self.assertEqual(inferred(), [False] * 7 + [True, False])
        bindings.linq_methods.clear()
        bindings.global_static_import = True
        self.assertEqual(inferred(), [False] * 9)
        bindings.global_static_import = False
        del bindings.external_types['System.Linq.Enumerable']
        self.assertEqual(inferred(), [False] * 9)

    def test_ordered_linq_collection_requires_complete_verified_chain(self):
        raw = b'''using System.Linq;
        using System.Collections.Generic;
        class Reader {
            void Run(List<Item> items, Item[] array, Custom custom) {
                var sorted = items.OrderBy(x => x.Name).ToList();
                sorted.FirstOrDefault(x => x.Name.Flag());
                var descending = array.OrderByDescending(x => x.Name).ToList();
                descending.FirstOrDefault(x => x.Name.Flag());
                var wrong = items.Select(x => x.Name).ToList();
                wrong.FirstOrDefault(x => x.Name.Flag());
                var named = items.OrderBy(keySelector: x => x.Name).ToList();
                named.FirstOrDefault(x => x.Name.Flag());
                var comparer = items.OrderBy(x => x.Name, null).ToList();
                comparer.FirstOrDefault(x => x.Name.Flag());
                var extra = items.OrderBy(x => x.Name).ToList(1);
                extra.FirstOrDefault(x => x.Name.Flag());
                var other = custom.OrderBy(x => x.Name).ToList();
                other.FirstOrDefault(x => x.Name.Flag());
                var alias = sorted;
                alias.FirstOrDefault(x => x.Name.Flag());
                sorted.Count(x => x.Name.Flag());
            }
        }'''
        codec, tree = parse_source(raw)
        pending, lambdas, method = [tree.root_node], [], None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'lambda_expression':
                invocation = node.parent.parent.parent
                function = invocation.child_by_field_name('function')
                name = function.child_by_field_name('name') if function else None
                if name and raw[name.start_byte:name.end_byte] in (b'FirstOrDefault', b'Count'):
                    lambdas.append(node)
            pending.extend(reversed(node.named_children))
        external = {
            'System.Linq.Enumerable': ('class', (), frozenset({'OrderBy', 'OrderByDescending', 'ToList', 'FirstOrDefault', 'Count'}), ''),
            'System.Linq.IOrderedEnumerable'+chr(96)+'1': ('interface', (), frozenset(), ''),
            'System.Collections.Generic.List'+chr(96)+'1': ('class', (), frozenset({'Count'}), ''),
        }
        bindings = ReceiverBindings(['Reader', 'Item', 'Custom'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        def inferred():
            return [bool(bindings.linq_parameter(node, method, 'Reader', raw, codec, aliases)) for node in lambdas]
        self.assertEqual(inferred(), [True, True] + [False] * 7)
        for name in ('ToList', 'FirstOrDefault'):
            bindings.linq_methods.add(name)
            self.assertEqual(inferred(), [False] * 9)
            bindings.linq_methods.clear()
        bindings.linq_methods.add('OrderBy')
        self.assertEqual(inferred(), [False, True] + [False] * 7)
        bindings.linq_methods.clear()
        bindings.global_var_alias = True
        self.assertEqual(inferred(), [False] * 9)
        bindings.global_var_alias = False
        del bindings.external_types['System.Linq.IOrderedEnumerable'+chr(96)+'1']
        self.assertEqual(inferred(), [False] * 9)

    def test_keyed_collection_element_substitutes_item_and_rejects_unknown_ancestry(self):
        tick = chr(96)
        keyed = 'System.Collections.ObjectModel.KeyedCollection'+tick+'2'
        collection = 'System.Collections.ObjectModel.Collection'+tick+'1'
        enumerable = 'System.Collections.Generic.IEnumerable'+tick+'1'
        external = {
            keyed: ('class', (None,), frozenset(), '', {}, {}, (), ((collection, (1,)), ())),
            collection: ('class', ('System.Object', None), frozenset(), '', {}, {}, (),
                         (None, ((enumerable, (0,)),))),
            enumerable: ('interface', (), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), ''),
        }
        items, derived = 'N.Items'+tick+'2', 'N.Derived'+tick+'2'
        bindings = ReceiverBindings([items, derived, 'N.Item', 'N.Key'], external_types=external)
        bindings.classes.update((items, derived, 'N.Item', 'N.Key'))
        bindings.type_parameters.update({items: ('K', 'T'), derived: ('T', 'K')})
        bindings.bases[items] = (items, 'external::'+keyed+'<!K,!T>')
        bindings.bases[derived] = (derived, 'global::'+items+'<!K,!T>')
        bindings.type_bases.update({key: [value] for key, value in bindings.bases.items()})
        reference = ('N.Reader', 'global::'+derived+'<global::N.Item,global::N.Key>')
        self.assertEqual(bindings.keyed_collection_element(reference, 'FirstOrDefault'), 'global::N.Item')
        bindings.scalar_members[(items, 'FirstOrDefault')] = None
        self.assertIsNone(bindings.keyed_collection_element(reference, 'FirstOrDefault'))
        del bindings.scalar_members[(items, 'FirstOrDefault')]
        bindings.type_bases[items].append((items, 'external::Unknown'))
        self.assertIsNone(bindings.keyed_collection_element(reference, 'FirstOrDefault'))
        bindings.type_bases[items].pop()
        original = external[keyed]
        external[keyed] = ('class', (None,), frozenset({'FirstOrDefault'}), '', {}, {}, (), original[7])
        self.assertIsNone(bindings.keyed_collection_element(reference, 'FirstOrDefault'))
        external[keyed] = ('class', (None,), frozenset(), '', {}, {}, (), ((collection, (0,)), ()))
        self.assertIsNone(bindings.keyed_collection_element(reference, 'FirstOrDefault'))
        external[keyed] = original
        original_coll = external[collection]
        external[collection] = ('class', ('System.Object', None), frozenset(), '')
        self.assertIsNone(bindings.keyed_collection_element(reference, 'FirstOrDefault'))
        external[collection] = original_coll[:7] + ((None, ((enumerable, (('Unknown', (0,)),)),)),)
        self.assertIsNone(bindings.keyed_collection_element(reference, 'FirstOrDefault'))
        external[collection] = original_coll
        del external[enumerable]
        self.assertIsNone(bindings.keyed_collection_element(reference, 'FirstOrDefault'))

    def test_disjoint_local_shadow_keeps_opaque_and_same_block_blockers(self):
        from csharp_receiver_binding import disjoint_local_shadow, local_names
        raw = b'''class A {
            void Disjoint() { M(value); { int value = 1; M(value); } M(value); }
            void Same() { M(value); int value = 1; }
            void Parameter(int value) { M(value); }
            void Pattern(object input) { M(value); if (input is int value) { } }
            void Loop(int[] inputs) { M(value); foreach (var value in inputs) { } }
        }'''
        codec, tree = parse_source(raw)
        methods = tree.root_node.named_children[0].child_by_field_name('body').named_children
        for method in methods:
            body = method.child_by_field_name('body')
            invocation = body.named_children[0].named_children[0]
            argument = invocation.child_by_field_name('arguments').named_children[0].named_children[0]
            spelling = raw[method.child_by_field_name('name').start_byte:method.child_by_field_name('name').end_byte]
            self.assertIn('value', local_names(method, raw, codec))
            self.assertEqual(disjoint_local_shadow(method, argument, 'value', raw, codec), spelling == b'Disjoint')
            if spelling == b'Disjoint':
                inner = body.named_children[1].named_children[-1].named_children[0]
                inner_argument = inner.child_by_field_name('arguments').named_children[0].named_children[0]
                self.assertFalse(disjoint_local_shadow(method, inner_argument, 'value', raw, codec))

    def test_local_function_receiver_uses_own_typed_parameter_not_unknown_capture(self):
        raw = b'''class C {
            void Outer(Item captured) {
                void Local(Item column) {
                    column.Touch();
                    captured.Touch();
                }
            }
        }'''
        codec, tree = parse_source(raw)
        outer = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        local = outer.child_by_field_name('body').named_children[0]
        calls = [row.named_children[0] for row in local.child_by_field_name('body').named_children]
        bindings = ReceiverBindings(['C', 'Item'])
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name: 'class' for name in bindings.types})
        aliases = bindings.aliases(tree, raw, codec)
        results = [bindings.receiver(call.child_by_field_name('function').child_by_field_name('expression'),
                                    local, 'C', raw, codec, aliases) for call in calls]
        self.assertEqual(bindings.resolve_receiver(results[0]), 'Item')
        self.assertIsNone(results[1])

    def test_imported_nested_static_scalar_type_is_lexical_and_unshadowed(self):
        raw = b'''using N.Util;
        namespace N { class Reader {
            void Run() { Setting.Path.Error.Use(); }
            void Shadow(Other Setting) { Setting.Path.Error.Use(); }
        }}'''
        codec, tree = parse_source(raw)
        reader = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        methods = reader.child_by_field_name('body').named_children
        owner, nested = 'N.Reader', 'N.Util.Setting+Path'
        bindings = ReceiverBindings([owner, 'N.Other', 'N.Util.Setting', nested])
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name: 'class' for name in bindings.types})
        bindings.accessible_nested.add(nested)
        bindings.scalar_members[(nested, 'Error')] = ('string', True, True, True, True, False)
        aliases = bindings.aliases(tree, raw, codec)

        def receiver(method):
            call = method.child_by_field_name('body').named_children[0].named_children[0]
            return call.child_by_field_name('function').child_by_field_name('expression')

        def actual(method):
            return bindings.static_source_member_value(receiver(method), method, owner, raw, codec, aliases)

        self.assertEqual(actual(methods[0]), 'string')
        self.assertIsNone(actual(methods[1]))
        bindings.scalar_members[(owner, 'Setting')] = None
        self.assertIsNone(actual(methods[0]))
        del bindings.scalar_members[(owner, 'Setting')]
        bindings.accessible_nested.clear()
        bindings.scoped_types.clear()
        self.assertIsNone(actual(methods[0]))

    def test_nested_same_name_alias_uses_only_unambiguous_outer_imports(self):
        def resolved(source):
            raw = source.encode()
            codec, tree = parse_source(raw)
            types = ReceiverBindings(['N.C'], external_types={
                'Outer.Match': ('class', (), frozenset(), ''),
                'Other.Match': ('class', (), frozenset(), '')})
            aliases = types.aliases(tree, raw, codec)
            return [scope['Match'] for scope in aliases.values() if 'Match' in scope]

        body = 'namespace N { using Match = Match; class C {} }'
        self.assertEqual(resolved('using Outer; ' + body), ['external::Outer.Match'])
        self.assertEqual(resolved('using Outer; using Other; ' + body), [None])
        self.assertEqual(resolved('namespace N { using Outer; using Match = Match; class C {} }'), [None])
        self.assertEqual(resolved('using Outer; namespace N { using Other; using Match = Match; class C {} }'),
                         ['external::Outer.Match'])

    def test_namespace_alias_does_not_import_extensions_or_block_outer_import(self):
        from csharp_extension_binding import visible_namespaces
        for source in (
                b'using E; namespace N { using Alias = Unrelated.Type; class C {} }',
                b'using E; namespace N; using Alias = Unrelated.Type; class C {}'):
            codec, tree = parse_source(source)
            self.assertEqual(visible_namespaces('N.C', tree.root_node, source, codec, set()), {'', 'N', 'E'})
            self.assertEqual(visible_namespaces('N.C`1+Inner', tree.root_node, source, codec, set()), {'', 'N', 'E'})
        for source in (
                b'using E; namespace N { using Other; class C {} }',
                b'using E; namespace N { using static Other.C; class C {} }'):
            codec, tree = parse_source(source)
            self.assertIsNone(visible_namespaces('N.C', tree.root_node, source, codec, set()))

    def test_callback_extension_collision_requires_complete_inventory(self):
        from csharp_extension_binding import no_extension_alternative
        info = ('class', (), frozenset(), '') + (None,) * 18
        bindings = ReceiverBindings([], external_types={'System.Object': info})
        self.assertFalse(no_extension_alternative('Delete', bindings))
        bindings.external_types['System.Object'] = info + (frozenset({'Replace'}),)
        self.assertTrue(no_extension_alternative('Delete', bindings))
        self.assertFalse(no_extension_alternative('Replace', bindings))
        bindings.source_extension_names.add('Delete')
        self.assertFalse(no_extension_alternative('Delete', bindings))
        bindings.source_extension_names.clear()
        bindings.source_extension_inventory_complete = False
        self.assertFalse(no_extension_alternative('Delete', bindings))

    def test_static_source_import_requires_unique_complete_extension_free_class(self):
        from csharp_extension_binding import ExtensionBindings, nested_static_extension_import
        owner = 'Library.Helper'
        bindings = ReceiverBindings([owner])
        bindings.classes.add(owner)
        bindings.extension_bindings = ExtensionBindings()
        call = lambda: nested_static_extension_import('using static Library.Helper;', '', bindings)
        self.assertTrue(call())
        bindings.extension_bindings.extension_declaring_types.add(owner)
        self.assertFalse(call())
        bindings.extension_bindings.extension_declaring_types.clear()
        bindings.source_extension_inventory_complete = False
        self.assertFalse(call())
        bindings.source_extension_inventory_complete = True
        bindings.base_types.add(owner)
        self.assertFalse(call())
        bindings.base_types.clear()
        bindings.incomplete_type_bases.add(owner)
        self.assertFalse(call())
        bindings.incomplete_type_bases.clear()
        bindings.external_types[owner] = ('class', (), frozenset(), '')
        self.assertFalse(call())
        del bindings.external_types[owner]
        bindings.namespaces.add(owner)
        self.assertFalse(call())
        bindings.namespaces.remove(owner)
        self.assertFalse(nested_static_extension_import('using static Library.Helper;', 'N', bindings))
        self.assertTrue(nested_static_extension_import('using static global::Library.Helper;', 'N', bindings))

    def test_static_source_import_requires_complete_source_class_ancestry(self):
        from csharp_extension_binding import ExtensionBindings, nested_static_extension_import
        derived, middle, root = 'Library.Derived', 'Library.Middle', 'Library.Root'
        bindings = ReceiverBindings([derived, middle, root])
        bindings.classes.update((derived, middle, root))
        bindings.extension_bindings = ExtensionBindings()
        bindings.base_types.update((derived, middle))
        bindings.bases.update({derived: (derived, 'global::' + middle),
                               middle: (middle, 'global::' + root)})
        call = lambda: nested_static_extension_import('using static Library.Derived;', '', bindings)
        self.assertTrue(call())
        bindings.extension_bindings.extension_declaring_types.add(root)
        self.assertFalse(call())
        bindings.extension_bindings.extension_declaring_types.clear()
        bindings.incomplete_type_bases.add(middle)
        self.assertFalse(call())
        bindings.incomplete_type_bases.clear()
        bindings.bases[middle] = (middle, 'external::Library.Unknown')
        self.assertFalse(call())
        bindings.bases[middle] = (middle, 'global::' + derived)
        self.assertFalse(call())

    def test_extension_import_scope_is_lexical_and_nested_static_type_is_safe(self):
        from csharp_extension_binding import visible_namespaces
        def scopes(source, owner='N.C', nested=True):
            raw = source.encode()
            codec, tree = parse_source(raw)
            info = ('class', (), frozenset(), '', {}, {}, (), (None, ()), {}, None,
                    None, {}, frozenset(), None, False, frozenset({'Nested'}))
            types = ReceiverBindings(['N.C', 'E.Extensions', 'N.E.Other', 'Other.Extensions'],
                                     external_types={'Framework.Parent': info if nested else info[:4]})
            pending = [tree.root_node]
            while pending:
                node = pending.pop()
                if node.type == 'class_declaration':
                    return visible_namespaces(owner, tree.root_node, raw, codec, set(), types, node)
                pending.extend(reversed(node.named_children))
            self.fail('No class')
        self.assertEqual(scopes('using static Framework.Parent.Nested; namespace N { using E; class C {} }'),
                         {'', 'N', 'N.E'})
        self.assertIsNone(scopes('using static Framework.Parent.Nested; namespace N { class C {} }', nested=False))
        self.assertIsNone(scopes('using static E.Extensions; namespace N { class C {} }'))
        self.assertEqual(scopes('namespace N { using global::E; class C {} } namespace Other { using Unknown; }'),
                         {'', 'N', 'E'})
        self.assertIsNone(scopes('using E = Other; namespace N { using E; class C {} }'))
        self.assertEqual(scopes('namespace N; using global::E; class C {}'), {'', 'N', 'E'})

    def test_keyed_foreach_proves_pattern_and_rejects_hiding(self):
        tick = chr(96)
        keyed = 'System.Collections.ObjectModel.KeyedCollection' + tick + '2'
        collection = 'System.Collections.ObjectModel.Collection' + tick + '1'
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        enumerator = 'System.Collections.Generic.IEnumerator' + tick + '1'
        collection_info = ('class', ('System.Object', None), frozenset({'GetEnumerator'}), '', {}, {}, (),
                           (None, ((enumerable, (0,)),)), {}, None, None, {}, frozenset(),
                           (enumerator, (0,)))
        enumerator_info = ('interface', (), frozenset({'Current'}), '', {}, {}, [], (None, ()), {'Current': 0})
        external = {keyed: ('class', (None,), frozenset(), '', {}, {}, (), ((collection, (1,)), ())),
                    collection: collection_info, enumerable: ('interface', (), frozenset(), ''),
                    enumerator: enumerator_info, 'System.Object': ('class', (), frozenset(), '')}
        items = 'N.Items' + tick + '1'
        bindings = ReceiverBindings([items, 'N.Item'], external_types=external)
        bindings.classes.update((items, 'N.Item'))
        bindings.type_parameters[items] = ('T',)
        base = (items, 'external::' + keyed + '<#long,!T>')
        bindings.bases[items] = base
        bindings.type_bases[items] = [base]
        reference = ('N.Reader', 'global::' + items + '<global::N.Item>')

        def actual():
            return bindings.keyed_collection_element(reference, None, foreach=True)

        self.assertEqual(actual(), 'global::N.Item')
        bindings.method_returns[(items, 'GetEnumerator')] = None
        self.assertIsNone(actual())
        del bindings.method_returns[(items, 'GetEnumerator')]
        bindings.scalar_members[(items, 'GetEnumerator')] = None
        self.assertIsNone(actual())
        del bindings.scalar_members[(items, 'GetEnumerator')]
        external[collection] = collection_info[:13]
        self.assertIsNone(actual())
        external[collection] = collection_info[:13] + ((enumerator, (1,)),)
        self.assertIsNone(actual())
        external[collection] = collection_info
        external[enumerator] = enumerator_info[:8] + ({'Current': 1},)
        self.assertIsNone(actual())
        external[enumerator] = enumerator_info
        external[keyed] = external[keyed][:2] + (frozenset({'GetEnumerator'}),) + external[keyed][3:]
        self.assertIsNone(actual())

    def test_unqualified_nominal_list_foreach_requires_readable_unshadowed_member(self):
        import json
        from pathlib import Path
        raw = b"""class C {
            void Run() { foreach(var item in entries) item.Touch(); }
            void Shadow(Other[] entries) { foreach(var item in entries) item.Touch(); }
        }"""
        codec, tree = parse_source(raw)
        methods = tree.root_node.named_children[0].child_by_field_name('body').named_children
        external = json.loads((Path(__file__).parent / 'tests/binding/foreach_unqualified_source_list_member.json').read_text())
        external = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                    for name, (kind, bases, members, indexer, *rest) in external.items()}
        bindings = ReceiverBindings(['C', 'Item', 'Other'], external_types=external)
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name: 'class' for name in bindings.types})
        aliases = bindings.aliases(tree, raw, codec)
        list_type = 'System.Collections.Generic.List' + chr(96) + '1'
        value = '@external::' + list_type + '<global::Item>'
        key = ('C', 'entries')
        bindings.scalar_members[key] = (value, False, True, False, False, False)
        def targets():
            nodes = [method.child_by_field_name('body').named_children[0].child_by_field_name('body').named_children[0]
                     .child_by_field_name('function').child_by_field_name('expression') for method in methods]
            return [bindings.resolve_receiver(bindings.receiver(node, method, 'C', raw, codec, aliases))
                    for node, method in zip(nodes, methods)]
        self.assertEqual(targets(), ['Item', 'Other'])
        bindings.scalar_members[key] = (value, False, False, False, False, False)
        self.assertEqual(targets(), [None, 'Other'])
        bindings.scalar_members[key] = (value, False, True, False, False, False)
        del external[list_type]
        self.assertEqual(targets(), [None, 'Other'])

    def test_var_source_member_receiver_requires_exact_readable_instance(self):
        raw = b"""class C {
            void Run() { var a = Table; a.Touch(); var b = this.Table; b.Touch(); }
            void Shadow(Item Table) { var a = Table; a.Touch(); }
        }"""
        codec, tree = parse_source(raw)
        methods = tree.root_node.named_children[0].child_by_field_name('body').named_children
        bindings = ReceiverBindings(['C', 'Item'])
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name: 'class' for name in bindings.types})
        aliases = bindings.aliases(tree, raw, codec)
        value = ('@global::Item', False, True, True, True, False)
        bindings.scalar_members[('C', 'Table')] = value

        def receiver(method, n):
            invocation = method.child_by_field_name('body').named_children[n].named_children[0]
            node = invocation.child_by_field_name('function').child_by_field_name('expression')
            return bindings.receiver(node, method, 'C', raw, codec, aliases)

        self.assertEqual(receiver(methods[0], 1), ('type', ('C', 'global::Item')))
        self.assertEqual(receiver(methods[0], 3), ('type', ('C', 'global::Item')))
        # The typed parameter shadows the member, but the alias can retain
        # the parameter's separately proved source type.
        self.assertEqual(bindings.resolve_receiver(receiver(methods[1], 1)), 'Item')
        bindings.scalar_members[('C', 'Table')] = ('@global::Item', False, False, False, False, False)
        self.assertIsNone(receiver(methods[0], 1))
        self.assertIsNone(receiver(methods[0], 3))
        bindings.scalar_members[('C', 'Table')] = value
        bindings.global_var_alias = True
        self.assertIsNone(receiver(methods[0], 1))

    def test_local_bound_call_initializer_respects_declaration_order_and_resource_scope(self):
        raw = b"""class C { void Run() {
            early.Ready;
            var early = Open();
            early.Ready;
            using (var value = Open()) {
                value.Ready;
            }
            value.Ready;
            var dynamicResult = missing;
            dynamicResult.Ready;
            Call(value => value.Ready);
        } }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['C'])
        aliases = bindings.aliases(tree, raw, codec)
        pending, receivers = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'member_access_expression':
                receivers.append(node.child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        def targets():
            result = [bindings.local_bound_call_initializer(n, method, raw, codec, aliases) for n in receivers]
            return [raw[n.start_byte:n.end_byte].decode(codec) if n else None for n in result]
        self.assertEqual(targets(), [None, 'Open', 'Open', None, None, None])
        bindings.global_var_alias = True
        self.assertEqual(targets(), [None] * 6)

    def test_source_as_local_requires_proven_object_operand_and_closed_reference(self):
        raw = b"""class C {
            void Run(object value, dynamic unknown, int count) {
                var good = value as Item; good.Touch();
                var bad = unknown as Item; bad.Touch();
                var invalid = count as Item; invalid.Touch();
                var missing = Unknown() as Item; missing.Touch();
                var wrong = value as Point; wrong.Touch();
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['C','Item','Point'])
        bindings.classes.update(('C','Item'))
        bindings.kinds.update({'C':'class','Item':'class','Point':'struct'})
        aliases = bindings.aliases(tree, raw, codec)
        nodes = [statement.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for statement in method.child_by_field_name('body').named_children
                 if statement.type == 'expression_statement']
        def targets():
            return [bindings.resolve_receiver(bindings.receiver(n, method, 'C', raw, codec, aliases)) for n in nodes]
        self.assertEqual(targets(), ['Item', None, None, None, None])
        bindings.global_var_alias = True
        self.assertEqual(targets(), [None] * 5)

    def test_var_identifier_alias_rejects_unproved_source_and_forward_scope(self):
        raw = b"""class C {
            void Run(Item value, object opaque, dynamic unknown) {
                var valid = value; valid.Touch();
                var bad = opaque; bad.Touch();
                var dyn = unknown; dyn.Touch();
                var early = later; early.Touch();
                Item later = new Item();
                var cyclic = cyclic; cyclic.Touch();
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['C', 'Item'])
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name: 'class' for name in bindings.types})
        aliases = bindings.aliases(tree, raw, codec)
        nodes = [statement.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for statement in method.child_by_field_name('body').named_children
                 if statement.type == 'expression_statement']
        def targets():
            return [bindings.resolve_receiver(bindings.receiver(n, method, 'C', raw, codec, aliases)) for n in nodes]
        self.assertEqual(targets(), ['Item', None, None, None, None])
        bindings.global_var_alias = True
        self.assertEqual(targets(), [None] * 5)

    def test_list_string_sequence_requires_nominal_declaration_and_no_member_collision(self):
        raw = b"""using System.Collections.Generic;
        class C {
            void Run(List<string> list, List<int> ints, string[] array, object unknown) {
                list.Check("x");
                ints.Check("x");
                array.Check("x");
                unknown.Check("x");
                var implicitList = new List<string>();
                implicitList.Check("x");
                List<string> local = new List<string>();
                local.Check("x");
            }
        }"""
        codec, tree = parse_source(raw)
        declaration = next(n for n in tree.root_node.named_children if n.type == 'class_declaration')
        method = declaration.child_by_field_name('body').named_children[0]
        collection = 'System.Collections.Generic.List' + chr(96) + '1'
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        info = ('class', ('System.Object', None), frozenset(), '', {}, {}, (), (None, ((enumerable, (0,)),)))
        external = {collection: info, enumerable: ('interface', (), frozenset(), ''),
                    'System.Object': ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['C'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                values.append(node.child_by_field_name('function').child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        source = '@external::' + collection + '<#string>'
        self.assertEqual([bindings.declared_string_sequence_reference(value, method, 'C', raw, codec, aliases)
                          for value in values], [source, None, None, None, None, source])
        self.assertTrue(bindings.string_collection_enumerable(source, 'Check'))
        external[collection] = info[:2] + (frozenset({'Check'}),) + info[3:]
        self.assertFalse(bindings.string_collection_enumerable(source, 'Check'))
        external[collection] = info
        external[enumerable] = ('interface', (), frozenset({'Check'}), '')
        self.assertFalse(bindings.string_collection_enumerable(source, 'Check'))
        external[enumerable] = ('interface', (), frozenset(), '')
        del external[collection]
        self.assertIsNone(bindings.declared_string_sequence_reference(values[0], method, 'C', raw, codec, aliases))

    def test_nominal_interface_extension_result_requires_named_signature_and_known_ancestry(self):
        from csharp_extension_binding import ExtensionBindings

        raw = b"""using System.Collections;
        class C {
            void Run(IList list, object value) {
                list.Make(size: 2).Render();
                ((IList)value).Make(size: 2).Render();
                list.Make(missing: 2).Render();
            }
        }
        static class Ext {
            public static ICollection Make(this IList list, int size = 0) => list;
            public static ICollection Make(this ICollection list, int size = 0) => list;
        }"""
        codec, tree = parse_source(raw)
        caller, extension = tree.root_node.named_children[-2:]
        method = caller.child_by_field_name('body').named_children[0]
        lst, collection = ('System.Collections.' + t for t in ('IList', 'ICollection'))
        lst_info = ('interface', (collection,), frozenset(), '')
        external = {lst: lst_info, collection: ('interface', (), frozenset(), ''),
                    'System.Object': ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['C', 'Ext'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        for i, declaration in enumerate(extension.child_by_field_name('body').named_children):
            extensions.add_method('Ext', 'Make', ('Ext', 'fixture', i, 1), declaration, raw, codec, bindings, aliases)
        nodes = [s.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for s in method.child_by_field_name('body').named_children]
        result = 'C', 'external::' + collection

        def actual():
            return [extensions.nominal_result_reference(node, method, 'C', raw, codec, bindings, aliases, {''})
                    for node in nodes]

        self.assertEqual(actual(), [result, result, None])
        external[lst] = ('interface', (collection,), frozenset({'Make'}), '')
        self.assertEqual(actual(), [None] * 3)
        external[lst] = lst_info
        extensions.methods['Make'].append(extensions.methods['Make'][0])
        self.assertEqual(actual(), [None] * 3)
        extensions.methods['Make'].pop()
        del external[collection]
        self.assertEqual(actual(), [None] * 3)

    def test_explicit_external_cast_requires_exact_target_and_known_reference_operand(self):
        raw = b"""using System.Collections;
        using Alias = System.Collections.IList;
        class C {
            void Run(object value, dynamic unknown, int number) {
                ((IList)value).Render();
                ((Alias)value).Render();
                ((IList)unknown).Render();
                ((IList)number).Render();
                ((Missing)value).Render();
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        name = 'System.Collections.IList'
        bindings = ReceiverBindings(['C'], external_types={name: ('interface', (), frozenset(), '')})
        aliases = bindings.aliases(tree, raw, codec)
        nodes = [s.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for s in method.child_by_field_name('body').named_children]

        def actual():
            return [bindings.explicit_external_cast_reference(node, method, 'C', raw, codec, aliases) for node in nodes]

        result = 'C', 'external::' + name
        self.assertEqual(actual(), [result, result, None, None, None])
        bindings.external_types.clear()
        self.assertEqual(actual(), [None] * 5)

    def test_external_cast_from_unqualified_object_getter_requires_exact_readable_value(self):
        raw = b"""using System.Collections;
        class C {
            void Run() { ((IList)DataSource).Render(); }
            void Shadow(dynamic DataSource) { ((IList)DataSource).Render(); }
            void StaticCall() { ((IList)Unknown).Render(); }
        }"""
        codec, tree = parse_source(raw)
        methods = tree.root_node.named_children[-1].child_by_field_name('body').named_children
        target = 'System.Collections.IList'
        bindings = ReceiverBindings(['C'], external_types={target: ('interface', (), frozenset(), '')})
        bindings.classes.add('C')
        bindings.kinds['C'] = 'class'
        aliases = bindings.aliases(tree, raw, codec)
        key = 'C', 'DataSource'
        def row(kind='object', readable=True):
            return kind, False, readable, True, True, False
        bindings.scalar_members[key] = row()
        def results():
            return [bindings.explicit_external_cast_reference(
                method.child_by_field_name('body').named_children[0].named_children[0]
                    .child_by_field_name('function').child_by_field_name('expression'),
                method, 'C', raw, codec, aliases, object_only=True) for method in methods]
        self.assertEqual(results(), [('C','external::'+target),None,None])
        for unavailable in (row(kind='string'),row(readable=False),None):
            bindings.scalar_members[key] = unavailable
            self.assertEqual(results(), [None]*3)
        bindings.scalar_members[key] = row()
        bindings.external_types.clear()
        self.assertEqual(results(), [None]*3)

    def test_contextual_zero_scalar_result_requires_exact_receiver_and_unique_extension(self):
        from csharp_extension_binding import ExtensionBindings, primitive_receiver
        raw = b"""using E;
            class C {
                void Run() {
                    Consume(row => ((object)row.Value).TextValue());
                    Consume(row => row.Value.TextValue());
                    Consume(row => ((object)row.Value).TextValue(row.Unknown));
                }
            }
            namespace E {
                static class Ext {
                    public static string TextValue(this object value) => "";
                    public static string TextValue(this object value, object extra) => "";
                }
            }"""
        codec, tree = parse_source(raw)
        caller = next(n for n in tree.root_node.named_children if n.type == 'class_declaration')
        method = caller.child_by_field_name('body').named_children[0]
        extension = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        declarations = extension.child_by_field_name('body').named_children
        bindings = ReceiverBindings(['C','E.Ext'])
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        for i, declaration in enumerate(declarations):
            extensions.add_method('E.Ext','TextValue',('E.Ext','A.cs',i,1),declaration,
                                  raw,codec,bindings,aliases)
        calls = []
        pending = [method]
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                name = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
                if name and raw[name.start_byte:name.end_byte] == b'TextValue':
                    calls.append(node)
            pending.extend(reversed(node.named_children))
        def results():
            return [primitive_receiver(node,method,'C',raw,codec,bindings,aliases,(extensions,{'E'})) for node in calls]
        self.assertEqual(results(), ['string',None,None])
        extensions.methods['TextValue'].append(extensions.methods['TextValue'][0])
        self.assertEqual(results(), [None]*3)

    def test_source_enum_scalar_arguments_require_declared_constant_and_unshadowed_type(self):
        raw = b"""using Alias = Status;
        class C {
            void Run() {
                Pick(Status.Ready);
                Pick(Alias.Ready);
                Pick(Status.Missing);
                Pick(Other.Ready);
            }
            void Shadow(Fake Status) { Pick(Status.Ready); }
        }"""
        codec, tree = parse_source(raw)
        methods = tree.root_node.named_children[-1].child_by_field_name('body').named_children
        bindings = ReceiverBindings(['C', 'Status', 'Other', 'Fake'])
        bindings.classes.update({'C', 'Fake'})
        bindings.kinds.update({'C': 'class', 'Fake': 'class', 'Status': 'enum', 'Other': 'enum'})
        bindings.enum_members.update({'Status': frozenset({'Ready'}), 'Other': frozenset({'Ready'})})
        bindings.scalar_members[('Fake', 'Ready')] = ('int', False, True, True, True, False)
        aliases = bindings.aliases(tree, raw, codec)

        def actual(method):
            return [scalar_arguments(s.named_children[0], method, raw, codec, bindings, 'C', aliases)
                    for s in method.child_by_field_name('body').named_children]

        self.assertEqual(actual(methods[0]), [['@global::Status'], ['@global::Status'], None, ['@global::Other']])
        self.assertEqual(actual(methods[1]), [['int']])
        bindings.scalar_members[('C', 'Status')] = None
        self.assertEqual(actual(methods[0]), [None, ['@global::Status'], None, ['@global::Other']])

    def test_external_interface_named_extensions_require_complete_ancestry_and_applicability(self):
        from csharp_extension_binding import ExtensionBindings

        raw = b"""using System.Collections;
        static class Ext {
            public static int Render(this object value, string title = "", float size = 0) => 0;
            public static int Render(this ICollection value, string title = "", float size = 0) => 1;
            public static int Render(this IList value, string title = "", float size = 0) => 2;
        }"""
        codec, tree = parse_source(raw)
        declarations = tree.root_node.named_children[-1].child_by_field_name('body').named_children
        lst, collection, enumeration = ('System.Collections.' + t for t in ('IList', 'ICollection', 'IEnumerable'))
        lst_info = ('interface', (collection, enumeration), frozenset(), '')
        external = {lst: lst_info, collection: ('interface', (enumeration,), frozenset(), ''),
                    enumeration: ('interface', (), frozenset(), ''), 'System.Object': ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['Ext'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        for i, declaration in enumerate(declarations):
            extensions.add_method('Ext', 'Render', ('Ext', 'fixture', i, 1),
                                  declaration, raw, codec, bindings, aliases)
        values = ScalarArguments(['int', 'string'], ['size', 'title'])

        def actual(receiver, arguments=values):
            return extensions.resolve_external_interface('Render', '@external::' + receiver, len(arguments), {''},
                                                         arguments, bindings)

        self.assertEqual(actual(lst), ('Ext', 'fixture', 2, 1))
        self.assertEqual(actual(collection), ('Ext', 'fixture', 1, 1))
        self.assertEqual(actual(enumeration), ('Ext', 'fixture', 0, 1))
        self.assertIsNone(actual(lst, ScalarArguments(['string'], ['missing'])))
        self.assertIsNone(actual(lst, ScalarArguments(['string'], ['size'])))
        external[lst] = ('interface', (collection, None), frozenset(), '')
        self.assertIsNone(actual(lst))
        external[lst] = ('interface', (collection, enumeration), frozenset({'Render'}), '')
        self.assertIsNone(actual(lst))
        external[lst] = lst_info
        extensions.methods['Render'].append(extensions.methods['Render'][-1])
        self.assertIsNone(actual(lst))
        extensions.methods['Render'].pop()
        del external[enumeration]
        self.assertIsNone(actual(lst))

    def test_nominal_func_selectors_require_complete_overload_and_both_results(self):
        from csharp_extension_binding import ExtensionBindings

        raw = b"""using System;
        using System.Data;
        class C {
            void Run(DataTable table, DataView view) {
                table.Map(row => row["x"].Text(), row => row["y"].Number());
                table.Map(row => row["x"].Text(), row => row[1].Number());
                table.Map(row => row["x"].Text(), row => row["y"].Unknown());
                table.Filter("x").Map(row => row["x"].Text(), row => row["y"].Number());
                table.Map(row => row["x"].ToString(), row => row["y"].Number());
                table.Map(row => row["x"].ToString(1), row => row["y"].Number());
            }
        }
        static class Ext {
            public static object Map<K,V>(this DataTable table, Func<DataRowView,K> key, Func<DataRowView,V> value) => null;
            public static object Map<K,V>(this DataView view, Func<DataRowView,K> key, Func<DataRowView,V> value) => null;
            public static string Text(this object value) => "";
            public static int Number(this object value) => 0;
            public static DataTable Filter(this DataTable table, string key) => table;
        }"""
        codec, tree = parse_source(raw)
        caller, extension = tree.root_node.named_children[-2:]
        method = caller.child_by_field_name('body').named_children[0]
        table, view, row = ('System.Data.' + name for name in ('DataTable', 'DataView', 'DataRowView'))
        obj = 'System.Object'
        info = ('class', (obj,), frozenset(), '')
        row_info = ('class', (obj,), frozenset(), 'object', {}, {}, (('string',),))
        func = 'System.Func' + chr(96) + '2'
        external = {table: info, view: info, row: row_info, obj: ('class', (), frozenset(), ''),
                    func: ('class', ('System.MulticastDelegate',), frozenset(), '')}
        bindings = ReceiverBindings(['C', 'Ext'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        for i, declaration in enumerate(extension.child_by_field_name('body').named_children):
            name = declaration.child_by_field_name('name')
            spelling = raw[name.start_byte:name.end_byte].decode(codec)
            extensions.add_method('Ext', spelling, ('Ext', 'fixture', i, 1), declaration, raw, codec, bindings, aliases)
        calls = [statement.named_children[0] for statement in method.child_by_field_name('body').named_children]
        expected = [('Ext', 'fixture', n, 1) for n in (0, 2, 3)]

        def actual():
            result = [extensions.func_selector_call(call, method, 'C', raw, codec, bindings, aliases, {''})
                      for call in calls]
            return [[item[2] for item in group] if group else None for group in result]

        self.assertEqual(actual(), [expected, None, None, expected, None, None])
        external[row] = row_info[:6] + ((('string',), ('int',)),)
        self.assertEqual(actual(), [expected, expected, None, expected, None, None])
        external[row] = row_info
        external[table] = ('class', (obj,), frozenset({'Map'}), '')
        self.assertEqual(actual(), [None] * 6)
        external[table] = ('class', (obj,), frozenset({'Filter'}), '')
        self.assertEqual(actual(), [expected, None, None, None, None, None])
        external[table] = info
        external[obj] = ('class', (), frozenset({'ToString'}), '', {}, {}, (), (None, ()), {}, None, None,
                         {'ToString': ('string', ((),))})
        expected_instance = [('Ext', 'fixture', 0, 1), None, ('Ext', 'fixture', 3, 1)]
        self.assertEqual(actual(), [expected, None, None, expected, expected_instance, None])
        external[obj] = ('class', (), frozenset(), '')
        extensions.methods['Map'].append(extensions.methods['Map'][0])
        self.assertEqual(actual(), [None] * 6)
        extensions.methods['Map'].pop()
        del external[obj]
        self.assertEqual(actual(), [None] * 6)

    def test_framework_cast_sequence_requires_exact_global_owners_and_nonquery_ancestry(self):
        import json
        from pathlib import Path
        raw = b"""using System.Collections; using System.Linq; using System.Data;
            class Item {} class C {
                void Run(IEnumerable values, IQueryable query, ParallelQuery parallel, EnumerableRowCollection rows, object unknown) {
                    values.Cast<Item>(); query.Cast<Item>(); parallel.Cast<Item>(); rows.Cast<Item>(); unknown.Cast<Item>();
                }
            }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        calls = [s.named_children[0] for s in method.child_by_field_name('body').named_children]
        fixture = Path(__file__).parent / 'tests/binding/extension_linq_cast_action.json'
        external = {name:(kind,tuple(bases),frozenset(members),indexer,*getters)
                    for name,(kind,bases,members,indexer,*getters) in json.loads(fixture.read_text()).items()}
        for name,kind in (('System.Linq.IQueryable','interface'),('System.Linq.ParallelQuery','class'),
                          ('System.Data.EnumerableRowCollection','class')):
            external[name]=(kind,('System.Collections.IEnumerable',),frozenset(),'')
        bindings = ReceiverBindings(['C','Item'], external_types=external)
        bindings.classes.update({'C','Item'})
        aliases = bindings.aliases(tree, raw, codec)
        def results(scope={'','System.Linq','System.Collections','System.Data'}):
            return [bindings.linq_cast_sequence_reference(call, method,'C',raw,codec,aliases,scope) for call in calls]
        expected=('C','external::System.Collections.Generic.IEnumerable' + chr(96) + '1<global::Item>')
        self.assertEqual(results(), [expected,None,None,None,None])
        self.assertEqual(results({'','System.Collections'}), [None]*5)
        original = external['System.Object']
        owners = original[29]['Cast']
        for invalid in ([*owners,'Other.Extensions'], [*owners,owners[0]], [None], []):
            external['System.Object'] = original[:29] + ({'Cast':invalid},)
            self.assertEqual(results(), [None]*5)
        external['System.Object'] = original[:22] + (None,) + original[23:]
        self.assertEqual(results(), [None]*5)
        external['System.Object'] = original
        linq=external['System.Linq.Enumerable']
        external['System.Linq.Enumerable'] = linq[:30]
        self.assertEqual(results(), [None]*5)
        external['System.Linq.Enumerable'] = linq
        bindings.linq_methods.add('Cast')
        self.assertEqual(results(), [None]*5)

    def test_lambda_nominal_pair_value_requires_exact_cli_var_getter(self):
        from csharp_extension_binding import array_lambda_member
        raw = b"class Item {} class C { void Run() { pair.Value.ToString(); } }"
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        call = method.child_by_field_name('body').named_children[0].named_children[0]
        member = call.child_by_field_name('function').child_by_field_name('expression')
        pair = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
        original = ('struct', ('System.ValueType',), frozenset({'Value'}), '', {}, {}, (), (None,()), {'Value':1})
        external = {pair: original, 'System.Object': ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['C','Item'], external_types=external)
        value = '@external::' + pair + '<#int,global::Item>'
        def result(element=value):
            return array_lambda_member(member,'pair',element,'C',raw,codec,bindings)
        self.assertEqual(result(), '@global::Item')
        self.assertIsNone(result(value.replace('Item','Missing')))
        external[pair] = original[:8]
        self.assertIsNone(result())
        external[pair] = original[:8] + ({'Value':2},)
        self.assertIsNone(result())
        external[pair] = original
        external['System.Object'] = ('class', (), frozenset({'Value'}), '')
        self.assertIsNone(result())

    def test_scoped_cli_extension_absence_requires_complete_scope_and_inventory(self):
        from csharp_extension_binding import ExtensionBindings, cli_extension_absent, no_extension_alternative
        obj = ('class', (), frozenset(), '') + (None,) * 18 + (frozenset({'Visit','Render'}),)
        complete = obj + ({}, {}, {}, {'Visit':('Hidden.Tools',), 'Render':('', 'Other')})
        external = {'System.Object': complete}
        bindings = ReceiverBindings(['C'], external_types=external)
        extensions = ExtensionBindings()
        bindings.extension_bindings = extensions
        scope = {'', 'Visible'}
        self.assertTrue(cli_extension_absent('Visit', bindings, scope))
        self.assertFalse(cli_extension_absent('Visit', bindings, {'', 'Hidden.Tools'}))
        self.assertFalse(cli_extension_absent('Render', bindings, scope))
        self.assertFalse(cli_extension_absent('Visit', bindings, None))
        self.assertFalse(cli_extension_absent('Visit', bindings, {'', '@Hidden'}))
        self.assertFalse(cli_extension_absent('Visit', bindings, {'', None}))
        self.assertFalse(no_extension_alternative('Visit', bindings))  # narrow change only
        for invalid in (None, {'Visit':('Hidden.Tools',)}, {'Visit':(None,), 'Render':('Other',)},
                        {'Visit':(), 'Render':('Other',)}, {'Visit':('Hidden.Tools',), 'Render':()},
                        {'Visit':('Hidden.Tools',), 'Render':('@Invalid',)},
                        {'Visit':('Hidden.Tools',), 'Render':('Other','Other')},
                        {'Visit':None, 'Render':('Other',)}):
            external['System.Object'] = complete[:26] + (invalid,)
            self.assertFalse(cli_extension_absent('Visit', bindings, scope))
        # An uncertain unrelated owner must not erase a complete known name.
        external['System.Object'] = complete[:26] + ({'Visit':('Hidden.Tools',), 'Render':None},)
        self.assertTrue(cli_extension_absent('Visit', bindings, scope))
        self.assertFalse(cli_extension_absent('Render', bindings, scope))
        self.assertFalse(cli_extension_absent('Visit', bindings, {'', 'Hidden.Tools'}))
        external['System.Object'] = complete
        bindings.source_extension_inventory_complete = False
        self.assertFalse(cli_extension_absent('Visit', bindings, scope))
        bindings.source_extension_inventory_complete = True
        extensions.global_import('global using static Some.Tools;')
        self.assertFalse(cli_extension_absent('Visit', bindings, scope))
        extensions.static_import = False
        extensions.global_import('global /*comment*/ using @Hidden.Tools;')
        self.assertFalse(cli_extension_absent('Visit', bindings, scope))
        extensions.global_scope_complete = True
        extensions.global_import('global using Alias.Tools;')
        bindings.global_aliases['Alias'] = 'Hidden'
        self.assertFalse(cli_extension_absent('Visit', bindings, scope))
        # The pre-existing globally absent proof remains usable with old metadata.
        external['System.Object'] = obj
        self.assertTrue(cli_extension_absent('Missing', bindings))

    def test_array_string_concat_requires_independent_exact_string_operand(self):
        from csharp_extension_binding import array_action_object_key_or_unused
        raw = b"""class C { void Run(string[] values, string prefix, object unknown) {
            values.Visit(g => { _ = prefix + g; });
            values.Visit(g => { _ = g + "x"; });
            values.Visit(g => { _ = unknown + g; });
            values.Visit(g => { _ = g + g; });
            values.Visit(g => { _ = prefix + g; g = null; });
        }}"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        calls = [statement.named_children[0] for statement in method.child_by_field_name('body').named_children]
        obj = ('class', (), frozenset(), '') + (None,) * 18 + (frozenset(),)
        bindings = ReceiverBindings(['C'], external_types={'System.Object': obj})
        def actual(element):
            return [array_action_object_key_or_unused(call, method, 'C', raw, codec, bindings, {},
                                                      {'', 'Visible'}, element) for call in calls]
        self.assertEqual(actual('string'), [True, True, False, False, False])
        self.assertEqual(actual('int'), [False]*5)

    def test_array_object_key_or_unused_rejects_other_uses(self):
        from csharp_extension_binding import array_action_object_key_or_unused
        raw = b"""using System.Collections;
        class C { void Run(object[] values, IDictionary map) {
            values.Visit(x => { });
            values.Visit(x => { map[x] = null; });
            values.Visit(x => { x = new object(); });
            values.Visit(x => { map[x] = x; });
        }}"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        calls = [s.named_children[0] for s in method.child_by_field_name('body').named_children]
        obj = ('class', (), frozenset(), '') + (None,) * 18 + (frozenset(),)
        external = {'System.Object': obj, 'System.Collections.IDictionary':
                    ('interface', (), frozenset(), 'object', {}, {}, (('object',),))}
        bindings = ReceiverBindings(['C'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        def check(namespaces=None):
            return [array_action_object_key_or_unused(call, method, 'C', raw, codec, bindings, aliases, namespaces) for call in calls]
        self.assertEqual(check(), [True, True, False, False])
        external['System.Object'] = obj[:22] + (frozenset({'Visit','Opaque'}), {}, {}, {}, {'Visit': ('Hidden',), 'Opaque':None})
        self.assertEqual(check({'', 'Visible'}), [True, True, False, False])
        self.assertEqual(check({'', 'Hidden'}), [False]*4)
        external['System.Object'] = obj
        external['System.Collections.IDictionary'] = ('interface', (), frozenset(), 'object', {}, {}, (('object',), ('string',)))
        self.assertEqual(check(), [True, False, False, False])

    def test_pattern_only_action_rejects_other_parameter_uses_and_unproved_targets(self):
        from csharp_extension_binding import pattern_only_action_parameter
        raw = b"""using System.Reflection;
        class C {
            void Run(object seq) {
                seq.Visit(x => { if (x is MethodInfo method) {} });
                seq.Visit(x => { if (x is MethodInfo method) {} x = new object(); });
                seq.Visit(x => { if (x is string text) {} });
                seq.Visit(x => { if (x is MethodInfo method) {} Use(x); });
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        calls = [s.named_children[0] for s in method.child_by_field_name('body').named_children]
        obj = ('class', (), frozenset(), '') + (None,) * 18 + (frozenset(),)
        external = {'System.Object': obj,
                    'System.Reflection.MemberInfo': ('class', ('System.Object',), frozenset(), ''),
                    'System.Reflection.MethodInfo': ('class', ('System.Reflection.MemberInfo',), frozenset(), '')}
        bindings = ReceiverBindings(['C'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        def check(namespaces=None):
            return [pattern_only_action_parameter(call, '@external::System.Reflection.MemberInfo',
                    method, 'C', raw, codec, bindings, aliases, namespaces) for call in calls]
        self.assertEqual(check(), [True, False, False, False])
        external['System.Object'] = obj[:22] + (frozenset({'Visit','Opaque'}), {}, {}, {}, {'Visit': ('Hidden',), 'Opaque':None})
        self.assertEqual(check({'', 'Visible'}), [True, False, False, False])
        self.assertEqual(check({'', 'Hidden'}), [False]*4)
        external['System.Object'] = obj[:22] + (frozenset({'Visit'}),)
        self.assertEqual(check(), [False] * 4)

    def test_forwarded_func_selector_requires_exact_declared_parameter(self):
        from csharp_extension_binding import declared_func_selector
        raw = b"""using System; using System.Data;
        class C {
            void Run<T>(Func<DataRowView,T> key, Func<string,T> wrong) {
                Map(key, wrong, unknown);
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        invocation = method.child_by_field_name('body').named_children[0].named_children[0]
        arguments = invocation.child_by_field_name('arguments').named_children
        bindings = ReceiverBindings(['C'], external_types={
            'System.Func' + chr(96) + '2': ('class', ('System.MulticastDelegate',), frozenset(), ''),
            'System.Data.DataRowView': ('class', ('System.Object',), frozenset(), '')})
        aliases = bindings.aliases(tree, raw, codec)
        self.assertEqual([declared_func_selector(arg.named_children[0], invocation,
                         'external::System.Data.DataRowView', method, 'C', raw, codec, bindings, aliases)
                          for arg in arguments], [True, False, False])

    def test_nominal_source_extension_result_requires_verified_overload_and_var_scope(self):
        from csharp_extension_binding import ExtensionBindings

        raw = b"""using System.Data;
        class C {
            void Run(DataTable table) {
                var result = table.Filter("x");
                result.Visit();
                table.Filter("x").Visit();
                table.Filter(1).Visit();
                table.Filter("x").Filter("y").Visit();
            }
        }
        static class Ext {
            public static DataTable Filter(this DataTable table, string key) => table;
            public static DataRow Filter(this DataRow row, string key) => row;
        }"""
        codec, tree = parse_source(raw)
        caller, extension = tree.root_node.named_children[-2:]
        method = caller.child_by_field_name('body').named_children[0]
        table, row, obj = 'System.Data.DataTable', 'System.Data.DataRow', 'System.Object'
        info = ('class', (obj,), frozenset(), '')
        external = {table: info, row: info, obj: ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['C', 'Ext'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        for i, declaration in enumerate(extension.child_by_field_name('body').named_children):
            extensions.add_method('Ext', 'Filter', ('Ext', 'fixture', i, 1), declaration, raw, codec, bindings, aliases)
        calls = [statement.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for statement in method.child_by_field_name('body').named_children[1:]]
        result = ('C', 'external::' + table)

        def actual():
            return [extensions.nominal_result_reference(node, method, 'C', raw, codec, bindings, aliases, {''})
                    for node in calls]

        self.assertEqual(actual(), [result, result, None, result])
        bindings.global_var_alias = True
        self.assertEqual(actual(), [None, result, None, result])
        bindings.global_var_alias = False
        external[table] = ('class', (obj,), frozenset({'Filter'}), '')
        self.assertEqual(actual(), [None] * 4)
        external[table] = info
        extensions.methods['Filter'].append(extensions.methods['Filter'][0])
        self.assertEqual(actual(), [None] * 4)
        extensions.methods['Filter'].pop()
        del external[obj]
        self.assertEqual(actual(), [None] * 4)

    def test_source_indexer_external_getter_requires_both_proven_declarations(self):
        raw = b"""class T { } class Catalog { } class Registry { }
        class C {
            void Run(Catalog catalog) {
                _ = catalog["x"].Data;
                _ = Registry.Tables["x"].Data;
                _ = catalog[1].Data;
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        external = {'System.Data.DataTable': ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['T', 'Catalog', 'Registry', 'C'], external_types=external)
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name: 'class' for name in bindings.types})
        bindings.scalar_members[('Registry', 'Tables')] = ('@global::Catalog', True, True, True, True, False)
        value = '@external::System.Data.DataTable'
        member = value, False, True, True, True, False
        bindings.scalar_members[('T', 'Data')] = member
        row = ('location', ScalarSignature(['string'], ['key'], [False]), (True, False), (True, False),
               ('Catalog', 'global::T'))
        bindings.source_indexers['Catalog'] = [row]
        aliases = bindings.aliases(tree, raw, codec)
        nodes = [s.named_children[0].child_by_field_name('right') for s in method.child_by_field_name('body').named_children]

        def actual():
            return [bindings.external_expression_reference(node, method, 'C', raw, codec, aliases) for node in nodes]

        reference = 'C', value[1:]
        self.assertEqual(actual(), [reference, reference, None])
        bindings.scalar_members[('T', 'Data')] = (value, False, False, False, False, False)
        self.assertEqual(actual(), [None] * 3)
        bindings.scalar_members[('T', 'Data')] = (value, True, True, True, True, False)
        self.assertEqual(actual(), [None] * 3)
        bindings.scalar_members[('T', 'Data')] = member
        bindings.source_indexers['Catalog'] = [row[:3] + ((False, False), row[4])]
        self.assertEqual(actual(), [None] * 3)
        bindings.source_indexers['Catalog'] = [row]
        del external['System.Data.DataTable']
        self.assertEqual(actual(), [None] * 3)

    def test_source_indexer_result_requires_exact_readable_source_declaration(self):
        raw = b"""class T { } class Catalog { } class Registry { }
        class C {
            void Run(Catalog catalog, object unknown) {
                _ = catalog["x"];
                _ = Registry.Tables["x"];
                _ = catalog[unknown];
                _ = catalog[1];
            }
            void Shadow(Catalog Registry) { _ = Registry.Tables["x"]; }
        }"""
        codec, tree = parse_source(raw)
        method, shadow = tree.root_node.named_children[-1].child_by_field_name('body').named_children
        bindings = ReceiverBindings(['T', 'Catalog', 'Registry', 'C'])
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name: 'class' for name in bindings.types})
        bindings.scalar_members[('Registry', 'Tables')] = ('@global::Catalog', True, True, True, True, False)
        reference = ('Catalog', 'global::T')
        row = ('location', ScalarSignature(['string'], ['key'], [False]), (True, False), (True, False), reference)
        bindings.source_indexers['Catalog'] = [row]
        aliases = bindings.aliases(tree, raw, codec)

        def actual(method):
            nodes = [s.named_children[0].child_by_field_name("right") for s in method.child_by_field_name('body').named_children]
            return [bindings.source_indexer_result_reference(n, method, 'C', raw, codec, aliases) for n in nodes]

        self.assertEqual(actual(method), [reference, reference, None, None])
        self.assertEqual(actual(shadow), [None])
        bindings.source_indexers['Catalog'] = [row, ('other', None, (True, False), (True, False), reference)]
        self.assertEqual(actual(method), [None] * 4)
        bindings.source_indexers['Catalog'] = [row[:3] + ((False, False), reference)]
        self.assertEqual(actual(method), [None] * 4)
        bindings.source_indexers['Catalog'] = [row]
        bindings.scalar_members[('Registry', 'Tables')] = ('@global::Catalog', True, False, False, False, False)
        self.assertEqual(actual(method), [reference, None, None, None])
        bindings.incomplete_type_bases.add('Catalog')
        self.assertEqual(actual(method), [None] * 4)

    def test_source_invocation_cast_requires_closed_clr_class_result_and_subclass(self):
        raw = b"""class Lookup { } class Fault { } class Unrelated { } class C {
            void Run(Lookup lookup) {
                _ = (Fault)lookup.Find("key");
                _ = (Unrelated)lookup.Find("key");
                _ = (Fault)lookup.Find(1);
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['Lookup', 'Fault', 'Unrelated', 'C'])
        bindings.classes.update({'Lookup', 'Fault', 'Unrelated', 'C'})
        bindings.kinds.update({name: 'class' for name in bindings.classes})
        bindings.external_types.update({'System.Exception': ('class', ('System.Object',), frozenset(), ''),
                                        'System.Object': ('class', (), frozenset(), '')})
        bindings.base_types.add('Fault')
        bindings.bases['Fault'] = ('Fault', 'external::System.Exception')
        bindings.type_bases['Fault'] = [bindings.bases['Fault']]
        aliases = bindings.aliases(tree, raw, codec)
        casts, pending = [], [method]
        while pending:
            node = pending.pop()
            if node.type == 'cast_expression':
                casts.append(node)
            pending.extend(reversed(node.named_children))
        key = 'Lookup', 'Find'
        signature = ScalarSignature(['string'], ['key'], [False])
        row = signature, '@external::System.Exception', True
        bindings.nominal_result_methods[key] = [None]
        bindings.external_class_result_methods[key] = [row]

        def actual():
            return [bindings.explicit_source_cast_reference(cast, method, 'C', raw, codec, aliases) for cast in casts]

        result = actual()
        self.assertEqual(bindings.resolve(result[0]), 'Fault')
        self.assertEqual(result[1:], [None, None])
        bindings.nominal_result_methods[key].append(None)
        self.assertEqual(actual(), [None] * 3)
        bindings.nominal_result_methods[key].pop()
        bindings.external_class_result_methods[key] = [(signature, row[1], False)]
        self.assertEqual(actual(), [None] * 3)
        bindings.external_class_result_methods[key] = [row]
        bindings.type_bases.clear()
        self.assertEqual(actual(), [None] * 3)

    def test_source_instance_scalar_result_requires_complete_applicable_overload_set(self):
        raw = b"""class T { } class C {
            void Run(T table, object unknown) {
                table.Read("x", "y");
                table.Read("x");
                table.Read("x", 1);
                table.Read("x", unknown);
                table.Read(value: "x");
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['T', 'C'])
        bindings.classes.update({'T', 'C'})
        bindings.kinds.update({'T': 'class', 'C': 'class'})
        aliases = bindings.aliases(tree, raw, codec)
        calls = [s.named_children[0] for s in method.child_by_field_name('body').named_children]
        first = ScalarSignature(['object', 'string', 'string'], ['value', 'field', 'key'], [False, True, True])
        second = ScalarSignature(['string', 'int'], ['field', 'count'], [False, False])
        key = 'T', 'Read'
        rows = [(first, 'object', True), (second, 'string', True)]
        bindings.scalar_result_methods[key] = rows

        def actual():
            return [bindings.source_instance_scalar_result(call, method, 'C', raw, codec, aliases) for call in calls]

        self.assertEqual(actual(), ['object', 'object', 'string', None, None])
        bindings.scalar_result_methods[key] = rows + [None]
        self.assertEqual(actual(), [None] * 5)
        bindings.scalar_result_methods[key] = [rows[0], (second, 'string', False)]
        self.assertEqual(actual(), [None] * 5)
        bindings.scalar_result_methods[key] = rows
        bindings.base_types.add('T')
        self.assertEqual(actual(), [None] * 5)
        bindings.bases['T'] = ('T', 'external::Lib.Base')
        bindings.external_types['Lib.Base'] = ('class', (), frozenset(), '')
        self.assertEqual(actual(), ['object', 'object', 'string', None, None])
        bindings.external_types['Lib.Base'] = ('class', (), frozenset({'Read'}), '')
        self.assertEqual(actual(), [None] * 5)
        bindings.base_types.clear()
        bindings.scalar_result_methods[key] = [rows[0], rows[0]]
        self.assertEqual(actual(), [None] * 5)

    def test_static_sequence_result_requires_unique_accessible_source_method(self):
        raw = b"""using System.Collections.Generic;
        class Network { }
        class C {
            void Run() {
                var list = Network.Get();
                list.Check("x");
                Network.Get().Check("x");
                Network.Get(1).Check("x");
                Network.Other().Check("x");
            }
            void Shadow(Network Network) { Network.Get().Check("x"); }
        }"""
        codec, tree = parse_source(raw)
        declaration = tree.root_node.named_children[-1]
        method, shadow = declaration.child_by_field_name('body').named_children
        collection = 'System.Collections.Generic.List' + chr(96) + '1'
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        info = ('class', ('System.Object', None), frozenset(), '', {}, {}, (), (None, ((enumerable, (0,)),)))
        external = {collection: info, enumerable: ('interface', (), frozenset(), ''),
                    'System.Object': ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['Network', 'C'], external_types=external)
        bindings.classes.update({'Network', 'C'})
        bindings.kinds.update({'Network': 'class', 'C': 'class'})
        aliases = bindings.aliases(tree, raw, codec)
        key = 'Network', 'Get'
        source = '@external::' + collection + '<#string>'
        bindings.add_method_return(*key, ('Network', '#string[]'), True, True, (0, 0))
        bindings.static_sequence_returns[key] = source, True

        def receivers(method):
            pending, result = [method], []
            while pending:
                node = pending.pop()
                if node.type == 'invocation_expression':
                    function = node.child_by_field_name('function')
                    name = function.child_by_field_name('name')
                    if name and raw[name.start_byte:name.end_byte] == b'Check':
                        result.append(function.child_by_field_name('expression'))
                pending.extend(reversed(node.named_children))
            return result

        def actual(method):
            return [bindings.declared_string_sequence_reference(value, method, 'C', raw, codec, aliases)
                    for value in receivers(method)]

        self.assertEqual(actual(method), [source, source, None, None])
        self.assertEqual(actual(shadow), [None])
        bindings.static_sequence_returns[key] = source, False
        self.assertEqual(actual(method), [None] * 4)
        bindings.static_sequence_returns[key] = source, True
        bindings.global_var_alias = True
        self.assertEqual(actual(method), [None, source, None, None])
        bindings.global_var_alias = False
        bindings.base_types.add('Network')
        self.assertEqual(actual(method), [None] * 4)
        bindings.base_types.clear()
        bindings.static_sequence_returns[key] = source.replace('#string', '#int'), True
        self.assertEqual(actual(method), [None] * 4)
        bindings.static_sequence_returns[key] = source, True
        bindings.add_method_return(*key, ('Network', '#string[]'), True, True, (0, 1))
        self.assertEqual(actual(method), [None] * 4)

    def test_static_callback_requires_exact_type_qualifier_and_signature(self):
        from csharp_extension_binding import static_callback_requires_element
        raw = b"""using System; class C {
            void Run(Type type) { Activator.CreateInstance(type); }
            void Shadow(Type type, Local Activator) { Activator.CreateInstance(type); }
            void Wrong(Type type) { Fake.CreateInstance(type); }
        }"""
        codec, tree = parse_source(raw)
        cls = tree.root_node.named_children[-1]
        methods = cls.child_by_field_name('body').named_children
        record = ('class', ('System.Object',), frozenset({'CreateInstance'}), '') + (None,) * 24 + (
            {'CreateInstance': '@external::System.Type'},)
        external = {
            'System.Object': ('class', (), frozenset(), ''),
            'System.Type': ('class', ('System.Object',), frozenset(), ''),
            'System.Activator': record,
        }
        bindings = ReceiverBindings(['C','Local','Fake'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        def result(element='@external::System.Type'):
            return [static_callback_requires_element(
                method.child_by_field_name('body').named_children[0].named_children[0],
                'type',element,method,'C',raw,codec,bindings,aliases) for method in methods]
        self.assertEqual(result(), [True,False,False])
        self.assertEqual(result('object'), [False,False,False])
        external['System.Activator'] = record[:28]
        self.assertEqual(result(), [False,False,False])
        external['System.Activator'] = record
        def complete_class(base=()):
            return ('class', base, frozenset(), '') + (None,) * 10 + (False,)
        external['System.Object'] = complete_class()
        external['System.Type'] = complete_class(('System.Object',))
        external['System.ActivationContext'] = complete_class(('System.Object',))
        external['System.AppDomain'] = complete_class(('System.Object',))
        external['System.Activator'] = record[:28] + ({
            'CreateInstance': '@external::System.Type',
            'CreateInstanceOtherFormals': ('@external::System.ActivationContext', '@external::System.AppDomain')},)
        self.assertEqual(result(), [True,False,False])
        external['System.Type'] = complete_class(('System.ActivationContext',))
        self.assertEqual(result(), [False,False,False])
        external['System.Type'] = complete_class(('System.Object',))
        external['System.ActivationContext'] = complete_class(('System.Unknown',))
        self.assertEqual(result(), [False,False,False])
        external['System.ActivationContext'] = complete_class(('System.Object',))[:14] + (True,)
        self.assertEqual(result(), [False,False,False])
        external['System.Activator'] = record
        bindings.types.add('System.Activator')
        self.assertEqual(result(), [False,False,False])

    def test_open_enumerable_action_requires_same_method_slot_or_proved_constraint(self):
        from csharp_extension_binding import open_enumerable_action
        raw = b"""using System; using System.Collections.Generic;
            class Entry {} class C {
                void Forward<T>(IEnumerable<T> values, Action<T> sink) { values.Visit(x => sink(x)); }
                void ObjectSink<T>(IEnumerable<T> values, Action<object> sink) { values.Visit(x => sink(x)); }
                void WrongFamily<T>(IList<T> values, Action<T> sink) { values.Visit(x => sink(x)); }
                void Constrained<T>(IEnumerable<T> values) where T : Entry { values.Visit(x => x.Render(true)); }
                void Opaque<T>(IEnumerable<T> values) { values.Visit(x => x.Render(true)); }
                void Nested<T>(IEnumerable<T> values, Action<T> sink) { values.Visit(x => Other(() => sink(x))); }
            }"""
        codec, tree = parse_source(raw)
        cls = tree.root_node.named_children[-1]
        methods = cls.child_by_field_name('body').named_children
        prefix = 'System.Collections.Generic.'
        enumerable, ilist = [prefix + name + chr(96) + '1' for name in ('IEnumerable','IList')]
        action = 'System.Action' + chr(96) + '1'
        external = {
            enumerable: ('interface', (), frozenset(), ''),
            ilist: ('interface', (), frozenset(), ''),
            action: ('class', ('System.MulticastDelegate',), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), '') + (None,) * 18 + ((),),
        }
        bindings = ReceiverBindings(['C','Entry'], external_types=external)
        bindings.classes.update({'C','Entry'})
        bindings.scalar_result_methods['Entry','Render'] = [(ScalarSignature(['bool'],['flag'],[False]),'string',True)]
        aliases = bindings.aliases(tree, raw, codec)
        def result():
            rows = []
            for method in methods:
                call = method.child_by_field_name('body').named_children[0].named_children[0]
                receiver = call.child_by_field_name('function').child_by_field_name('expression')
                resolved = open_enumerable_action(call,receiver,method,'C',raw,codec,bindings,aliases)
                rows.append(None if resolved is None else resolved[2] or True)
            return rows
        self.assertEqual(result(), [True,None,None,('C','global::Entry'),None,None])
        original = external['System.Object']
        external['System.Object'] = original[:22] + (('Render',),)
        self.assertEqual(result(), [True,None,None,None,None,None])
        external['System.Object'] = original
        bindings.scalar_result_methods['Entry','Render'].append(None)
        self.assertEqual(result(), [True,None,None,None,None,None])
        del external[action]
        self.assertEqual(result(), [None]*6)

    def test_hashset_action_requires_nominal_ancestry_and_single_namespace(self):
        from csharp_extension_binding import ExtensionBindings
        raw = b"""using System; using System.Collections.Generic;
            class Item {} class C { void Run(HashSet<Item> input) {
                input.Visit(item => item.X++);
            }}
            static class E { public static void Visit<T>(this HashSet<T> values, Action<T> action) {} }
            static class F { public static void Visit<T>(this IEnumerable<T> values, Action<T> action) {} }"""
        codec, tree = parse_source(raw)
        item, cls, ext, fallback = [node for node in tree.root_node.named_children if node.type == 'class_declaration']
        method = cls.child_by_field_name('body').named_children[0]
        call = method.child_by_field_name('body').named_children[0].named_children[0]
        prefix = 'System.Collections.Generic.'
        hashset, enumerable = [prefix + name + chr(96) + '1' for name in ('HashSet','IEnumerable')]
        nominal = ('class', ('System.Object', None), frozenset(), '', {}, {}, (), (None, ((enumerable,(0,)),)))
        external = {
            hashset: nominal,
            enumerable: ('interface', (), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), ''),
            'System.Action' + chr(96) + '1': ('class', ('System.MulticastDelegate',), frozenset(), ''),
        }
        bindings = ReceiverBindings(['C','Item','E','F'], external_types=external)
        bindings.classes.update({'Item','C'})
        bindings.scalar_members['Item','X'] = ('int', False, True, True, True, False)
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        for owner, decl in [('E',ext), ('F',fallback)]:
            extension = decl.child_by_field_name('body').named_children[0]
            extensions.add_method(owner,'Visit',(owner,'fixture',1,1),extension,raw,codec,bindings,aliases)
        def result(namespaces={''}):
            rows = extensions.enumerable_action_call(call,method,'C',raw,codec,bindings,aliases,namespaces)
            return rows[0][2][0] if rows else None
        self.assertEqual(result(), 'E')
        row = extensions.methods['Visit'][1]
        extensions.methods['Visit'][1] = ('Other', *row[1:])
        self.assertIsNone(result({'', 'Other'}))
        extensions.methods['Visit'][1] = row
        external[hashset] = nominal[:7]
        self.assertIsNone(result())
        external[hashset] = ('class', nominal[1], frozenset({'Visit'}), *nominal[3:])
        self.assertIsNone(result())
        external[hashset] = nominal
        bindings.types.add(hashset)
        self.assertIsNone(result())
        bindings.types.remove(hashset)
        extension = fallback.child_by_field_name('body').named_children[0]
        extensions.add_method('G','Visit',('G','fixture',1,1),extension,raw,codec,bindings,aliases)
        # Duplicate applicable IEnumerable declarations do not beat a proved
        # exact HashSet identity; a competing exact HashSet does.
        self.assertEqual(result(), 'E')
        extension = ext.child_by_field_name('body').named_children[0]
        extensions.add_method('H','Visit',('H','fixture',1,1),extension,raw,codec,bindings,aliases)
        self.assertIsNone(result())

    def test_loop_string_collection_arguments_require_source_member_and_complete_ancestry(self):
        raw = b"""class C {
            void Run(string text, int[] rows) {
                foreach (int row in rows) { text.Check(words); text.Check(unknown); }
            }
            void Shadow(string text, int[] rows, dynamic words) {
                foreach (int row in rows) text.Check(words);
            }
        }"""
        codec, tree = parse_source(raw)
        prefix = 'System.Collections.Generic.'
        collection, enumerable = (prefix + name + chr(96) + '1' for name in ('HashSet', 'IEnumerable'))
        original = ('class', ('System.Object', None), frozenset(), '', {}, {}, (),
                    (None, ((enumerable, (0,)),)))
        external = {collection: original, enumerable: ('interface', (), frozenset(), ''),
                    'System.Object': ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['C'], external_types=external)
        source = '@external::' + collection + '<#string>'
        bindings.scalar_members[('C', 'words')] = (source, False, True, False, True, False)
        methods = tree.root_node.named_children[0].child_by_field_name('body').named_children
        def actual(method):
            pending, calls = [method], []
            while pending:
                node = pending.pop()
                if node.type == 'invocation_expression':
                    calls.append(node)
                pending.extend(reversed(node.named_children))
            return [scalar_arguments(call, method, raw, codec, bindings, 'C', {}) for call in calls]
        self.assertEqual(actual(methods[0]), [[source], None])
        self.assertEqual(actual(methods[1]), [None])
        external[collection] = original[:7]
        self.assertEqual(actual(methods[0]), [None, None])
        external[collection] = original
        bindings.scalar_members[('C', 'words')] = (source.replace('#string', '#int'), False, True, False, True, False)
        self.assertEqual(actual(methods[0]), [None, None])

    def test_nested_scalar_extension_argument_requires_visible_unique_applicable_return(self):
        from csharp_extension_binding import ExtensionBindings
        raw = b"""class C {
            void Run(decimal price, dynamic unknown, int[] rows) {
                foreach (int row in rows) {
                    Use(price.Format());
                    Use(unknown.Format());
                    Use(price.Format(unknown));
                }
            }
        }
        static class E1 {
            public static string Format(this decimal value) => "";
        }
        static class E2 {
            public static int Format(this decimal value) => 0;
        }"""
        codec, tree = parse_source(raw)
        cls, first, second = tree.root_node.named_children
        method = cls.child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['C', 'E1', 'E2'])
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        ext = first.child_by_field_name('body').named_children[0]
        extensions.add_method('E1', 'Format', ('E1','fixture',1,1), ext, raw, codec, bindings, aliases)
        pending, calls = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression' and node.child_by_field_name('function').type == 'identifier':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        def actual(namespaces):
            return [scalar_arguments(call, method, raw, codec, bindings, 'C', aliases,
                                     extension_context=(extensions,namespaces)) for call in calls]
        self.assertEqual(actual({''}), [['string'], None, None])
        self.assertEqual(actual({'Invisible'}), [None, None, None])
        ext = second.child_by_field_name('body').named_children[0]
        extensions.add_method('E2', 'Format', ('E2','fixture',2,1), ext, raw, codec, bindings, aliases)
        self.assertEqual(actual({''}), [None, None, None])

    def test_hashset_string_enumerable_requires_complete_nominal_generic_ancestry(self):
        prefix = 'System.Collections.Generic.'
        tick = chr(96)
        collection, intermediate, enumerable = (prefix + name + tick + '1' for name in
                                               ('HashSet', 'ICollection', 'IEnumerable'))
        original = ('class', ('System.Object', None, None), frozenset(), '', {}, {}, (),
                    (None, ((intermediate, (0,)), (enumerable, (0,)))))
        external = {
            collection: original,
            intermediate: ('interface', (None,), frozenset(), '', {}, {}, (), (None, ((enumerable, (0,)),))),
            enumerable: ('interface', (), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), ''),
        }
        bindings = ReceiverBindings([], external_types=external)
        source = '@external::' + collection + '<#string>'
        target = '@external::' + enumerable + '<#string>'
        self.assertTrue(bindings.implicit_conversion(source, target))
        self.assertFalse(bindings.implicit_conversion(source.replace('#string', '#int'), target))
        self.assertFalse(bindings.implicit_conversion(source.replace('HashSet', 'FakeHashSet'), target))
        self.assertFalse(bindings.implicit_conversion(source, 'string'))
        external[collection] = original[:7] + ((None, ((intermediate, (0,)),)),)
        self.assertFalse(bindings.implicit_conversion(source, target))
        external[collection] = original[:7] + ((None, ((intermediate, (0,)), (enumerable, (1,)))),)
        self.assertFalse(bindings.implicit_conversion(source, target))
        external[collection] = original
        del external[intermediate]
        self.assertFalse(bindings.implicit_conversion(source, target))
        external[intermediate] = ('interface', (None,), frozenset(), '', {}, {}, (), (None, ((enumerable, (0,)),)))
        bindings.types.add(collection)
        self.assertFalse(bindings.implicit_conversion(source, target))

    def test_external_struct_extension_identity_or_verified_boxing(self):
        from csharp_extension_binding import ExtensionBindings

        raw = b"""using System;
        static class Ext {
            public static int Display(this DateTime value, string pattern = "") => 0;
            public static int Display(this TimeSpan value, string pattern = "") => 1;
            public static int Display(this object value, string pattern = "") => 2;
        }"""
        codec, tree = parse_source(raw)
        declarations = tree.root_node.named_children[-1].child_by_field_name('body').named_children
        date, duration, value_type, obj = ('System.' + t for t in ('DateTime','TimeSpan','ValueType','Object'))
        info = ('struct', (value_type,), frozenset(), '')
        external = {date: info, duration: info, value_type: ('class',(obj,),frozenset(),''), obj: ('class',(),frozenset(),'')}
        bindings = ReceiverBindings(['Ext'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        for i, declaration in enumerate(declarations):
            extensions.add_method('Ext', 'Display', ('Ext','fixture',i,1), declaration, raw, codec, bindings, aliases)

        def actual(typ, arguments):
            return extensions.resolve_external_struct('Display','@external::'+typ,len(arguments),{''},arguments,bindings)

        self.assertEqual(actual(date, []), ('Ext','fixture',0,1))
        self.assertEqual(actual(duration, ScalarArguments(['string'],['pattern'])), ('Ext','fixture',1,1))
        self.assertIsNone(actual(date, ['int']))
        self.assertIsNone(actual(date, ScalarArguments(['string'],['unknown'])))
        external[date] = ('struct',(value_type,),frozenset({'Display'}),'')
        self.assertIsNone(actual(date, []))
        external[date] = info
        extensions.methods['Display'].append(extensions.methods['Display'][0])
        self.assertIsNone(actual(date, []))
        extensions.methods['Display'].pop()
        del external[value_type]
        self.assertIsNone(actual(date, []))

    def test_external_nullable_struct_requires_framework_nullable_and_exact_value_type(self):
        from csharp_extension_binding import ExtensionBindings, nullable_receiver

        raw = b"""using System;
        using Alias = System.DateTime;
        class Item { }
        class C {
            void Run(Item item, DateTime? date, Alias? alias, DateTime value) {
                date.ReadDate();
                alias.ReadDate();
                item.Date.ReadDate();
                value.ReadDate();
            }
        }
        static class Ext {
            public static int ReadDate(this object value, string format = "") => 0;
            public static int ReadDate(this DateTime value, string format = "") => 1;
            public static int Exact(this DateTime? value) => 2;
            public static int Exact(this object value) => 0;
        }"""
        codec, tree = parse_source(raw)
        caller, extension = tree.root_node.named_children[-2:]
        method = caller.child_by_field_name('body').named_children[0]
        date, nullable = 'System.DateTime', 'System.Nullable' + chr(96) + '1'
        info = ('struct', ('System.ValueType',), frozenset(), '')
        external = {date: info, nullable: info}
        bindings = ReceiverBindings(['Item','C','Ext'], external_types=external)
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name:'class' for name in bindings.types})
        canonical = '@external::' + nullable + '<external::' + date + '>'
        bindings.scalar_members[('Item','Date')] = (canonical, False, True, True, True, False)
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        for i, declaration in enumerate(extension.child_by_field_name('body').named_children):
            name = declaration.child_by_field_name('name')
            spelling = raw[name.start_byte:name.end_byte].decode(codec)
            extensions.add_method('Ext', spelling, ('Ext','fixture',i,1), declaration, raw, codec, bindings, aliases)
        nodes = [s.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for s in method.child_by_field_name('body').named_children]

        def actual():
            return [nullable_receiver(n, method, 'C', raw, codec, bindings, aliases) for n in nodes]

        self.assertEqual(actual(), [canonical, canonical, canonical, None])
        self.assertEqual(extensions.resolve_nullable('ReadDate',canonical,0,{''},[],bindings), ('Ext','fixture',0,1))
        self.assertEqual(extensions.resolve_nullable('Exact',canonical,0,{''},[],bindings), ('Ext','fixture',2,1))
        self.assertTrue(bindings.implicit_conversion('@external::' + date, canonical))
        self.assertTrue(bindings.implicit_conversion(canonical, 'object'))
        self.assertTrue(bindings.implicit_conversion('null', canonical))
        self.assertFalse(bindings.implicit_conversion(canonical, '@external::' + date))
        external[date] = ('class', ('System.Object',), frozenset(), '')
        self.assertEqual(actual(), [None] * 4)
        external[date] = info
        del external[nullable]
        self.assertEqual(actual(), [None] * 4)

    def test_nullable_primitive_receiver_requires_identity_or_boxing_not_unwrap(self):
        from csharp_extension_binding import ExtensionBindings, nullable_receiver

        raw = b"""class Item { }
        class C {
            void Run(Item item, double? number, double value) {
                number.ConvertValue();
                item.Amount.ConvertValue();
                value.ConvertValue();
            }
        }
        static class Ext {
            public static int ConvertValue(this object value, string format = "") => 0;
            public static int ConvertValue(this double value, string format = "") => 1;
            public static int Exact(this double? value) => 2;
            public static int Exact(this object value) => 0;
        }"""
        codec, tree = parse_source(raw)
        caller, extension = tree.root_node.named_children[-2:]
        method = caller.child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['Item','C','Ext'])
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name:'class' for name in bindings.types})
        bindings.scalar_members[('Item','Amount')] = ('double?', False, True, True, True, False)
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        for i, declaration in enumerate(extension.child_by_field_name('body').named_children):
            name = declaration.child_by_field_name('name')
            spelling = raw[name.start_byte:name.end_byte].decode(codec)
            extensions.add_method('Ext', spelling, ('Ext','fixture',i,1), declaration, raw, codec, bindings, aliases)
        nodes = [s.named_children[0].child_by_field_name('function').child_by_field_name('expression')
                 for s in method.child_by_field_name('body').named_children]
        self.assertEqual([nullable_receiver(n, method, 'C', raw, codec, bindings, aliases) for n in nodes],
                         ['double?', 'double?', None])
        self.assertEqual(extensions.resolve_nullable('ConvertValue','double?',0,{''},[],bindings), ('Ext','fixture',0,1))
        self.assertEqual(extensions.resolve_nullable('Exact','double?',0,{''},[],bindings), ('Ext','fixture',2,1))
        self.assertIsNone(extensions.resolve_nullable('Exact','double',0,{''},[],bindings))
        self.assertIsNone(extensions.resolve_nullable('ConvertValue','double?',1,{''},['int'],bindings))
        self.assertFalse(bindings.implicit_conversion('double?', 'double'))
        self.assertTrue(bindings.implicit_conversion('double?', 'object'))
        self.assertTrue(bindings.implicit_conversion('int?', 'double?'))
        self.assertTrue(bindings.implicit_conversion('int', 'double?'))
        self.assertTrue(bindings.implicit_conversion('null', 'double?'))
        self.assertFalse(bindings.implicit_conversion('object', 'double?'))
        bindings.scalar_members[('Item','Amount')] = ('double?', False, False, False, False, False)
        self.assertIsNone(nullable_receiver(nodes[1], method, 'C', raw, codec, bindings, aliases))

    def test_foreach_nested_nominal_list_requires_readable_members_and_complete_ancestry(self):
        raw = b"""using System.Collections.Generic;
        class C {
            void Run(Root root) {
                foreach (var item in root.Details.Items) {
                    item.ToString();
                }
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        collection = 'System.Collections.Generic.List' + chr(96) + '1'
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        info = ('class', ('System.Object', None), frozenset(), '', {}, {}, (), (None, ((enumerable, (0,)),)))
        external = {collection: info, enumerable: ('interface', (), frozenset(), ''), 'System.Object': ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['C', 'Root', 'Detail', 'Item'], external_types=external)
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name: 'class' for name in bindings.types})
        details = ('@global::Detail', False, True, True, True, False)
        items = ('@external::' + collection + '<global::Item>', False, True, True, True, False)
        bindings.scalar_members.update({('Root','Details'): details, ('Detail','Items'): items})
        aliases = bindings.aliases(tree, raw, codec)
        loop = method.child_by_field_name('body').named_children[0]
        invocation = loop.child_by_field_name('body').named_children[0].named_children[0]
        receiver = invocation.child_by_field_name('function').child_by_field_name('expression')

        def actual():
            return bindings.receiver(receiver, method, 'C', raw, codec, aliases)

        self.assertEqual(actual(), ('type', ('C', 'global::Item')))
        bindings.global_var_alias = True
        self.assertIsNone(actual())
        bindings.global_var_alias = False
        bindings.scalar_members[('Root','Details')] = ('@global::Detail', False, False, False, False, False)
        self.assertIsNone(actual())
        bindings.scalar_members[('Root','Details')] = details
        bindings.scalar_members[('Detail','Items')] = ('@external::' + collection + '<global::Item>', True, True, True, True, False)
        self.assertIsNone(actual())
        bindings.scalar_members[('Detail','Items')] = items
        external[collection] = info[:7] + ((None, ()),)
        self.assertIsNone(actual())
        external[collection] = info
        del external[enumerable]
        self.assertIsNone(actual())

    def test_dictionary_action_context_requires_exact_pair_and_applicable_captured_call(self):
        from csharp_extension_binding import ExtensionBindings

        raw = b"""using System;
        using System.Collections;
        using System.Collections.Generic;
        enum Mode { Title }
        class C {
            void Run(Dictionary<string,string> items, IList text) {
                items.Each(pair => text.Append(pair.Key, mode: Mode.Title));
                items.Each(pair => text.Append(pair.Value, mode: Mode.Title));
                items.Each(pair => text.Append("x", mode: Mode.Title));
                items.Each(pair => text.Append(pair.Key, mode: Mode.Missing));
                items.Each(pair => pair.Append(pair.Key, mode: Mode.Title));
            }
        }
        static class Ext {
            public static void Each<T>(this IEnumerable<T> source, Action<T> action) {}
            public static void Each(this IEnumerable source, Action<object> action) {}
            public static void Append(this IList text, string value, Mode mode = default) {}
            public static void Append(this IList text, object value, Mode mode = default) {}
        }"""
        codec, tree = parse_source(raw)
        caller, extension = tree.root_node.named_children[-2:]
        method = caller.child_by_field_name('body').named_children[0]
        prefix, tick = 'System.Collections.Generic.', chr(96)
        dictionary, interface, enumerable, pair = (prefix + name + tick + arity for name, arity in
            (('Dictionary', '2'), ('IDictionary', '2'), ('IEnumerable', '1'), ('KeyValuePair', '2')))
        obj, lst, nongeneric = 'System.Object', 'System.Collections.IList', 'System.Collections.IEnumerable'
        dictionary_info = ('class', (obj, None), frozenset(), '', {}, {}, (), (None, ((interface, (0, 1)),)))
        pair_info = ('struct', ('System.ValueType',), frozenset({'Key','Value'}), '', {}, {}, (),
                     (None, ()), {'Key': 0, 'Value': 1})
        external = {dictionary: dictionary_info, interface: ('interface', (None,), frozenset(), '', {}, {}, (),
                    (None, ((enumerable, ((pair, (0, 1)),)),))), enumerable: ('interface', (), frozenset(), ''),
                    pair: pair_info, obj: ('class', (), frozenset(), ''), lst: ('interface', (nongeneric,), frozenset(), ''),
                    nongeneric: ('interface', (), frozenset(), ''), 'System.Action' + tick + '1':
                    ('class', ('System.MulticastDelegate',), frozenset(), '')}
        bindings = ReceiverBindings(['C', 'Ext', 'Mode'], external_types=external)
        bindings.classes.update({'C', 'Ext'})
        bindings.kinds.update({'C':'class','Ext':'class','Mode':'enum'})
        bindings.enum_members['Mode'] = frozenset({'Title'})
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        for i, declaration in enumerate(extension.child_by_field_name('body').named_children):
            name = declaration.child_by_field_name('name')
            spelling = raw[name.start_byte:name.end_byte].decode(codec)
            extensions.add_method('Ext', spelling, ('Ext', 'fixture', i, 1), declaration, raw, codec, bindings, aliases)
        calls = [statement.named_children[0] for statement in method.child_by_field_name('body').named_children]
        expected = [('Ext', 'fixture', 0, 1), ('Ext', 'fixture', 2, 1)]

        def actual():
            result = [extensions.dictionary_action_call(call, method, 'C', raw, codec, bindings, aliases, {''})
                      for call in calls]
            return [[item[2] for item in group] if group else None for group in result]

        self.assertEqual(actual(), [expected, expected, None, None, None])
        external[dictionary] = dictionary_info[:7] + ((None, ()),)
        self.assertEqual(actual(), [None] * 5)
        external[dictionary] = dictionary_info
        external[pair] = pair_info[:8] + ({'Value': 1},)
        self.assertEqual(actual(), [None, expected, None, None, None])
        external[pair] = pair_info
        external[obj] = ('class', (), frozenset({'Key'}), '')
        self.assertEqual(actual(), [None, expected, None, None, None])
        external[obj] = ('class', (), frozenset(), '')
        extensions.methods['Each'].append(extensions.methods['Each'][0])
        self.assertEqual(actual(), [None] * 5)

    def test_dictionary_linq_element_requires_unambiguous_key_value_pair_ancestry(self):
        tick = chr(96)
        prefix = 'System.Collections.Generic.'
        dictionary, collection, enumerable, pair = (prefix + name + tick + arity for name, arity in
            (('IDictionary', '2'), ('ICollection', '1'), ('IEnumerable', '1'), ('KeyValuePair', '2')))
        dictionary_info = ('interface', (None, None), frozenset(), '', {}, {}, (),
                           (None, ((collection, ((pair, (0, 1)),)), (enumerable, ((pair, (0, 1)),)))))
        external = {
            dictionary: dictionary_info,
            collection: ('interface', (None,), frozenset({'Count'}), '', {}, {}, (), (None, ((enumerable, (0,)),))),
            enumerable: ('interface', (), frozenset(), ''),
            pair: ('struct', ('System.ValueType',), frozenset(), '')
        }
        bindings = ReceiverBindings([], external_types=external)
        ref = ('', 'external::' + dictionary + '<#int,#string>')
        self.assertEqual(bindings.dictionary_linq_element(ref, 'Any'), 'external::' + pair + '<#int,#string>')
        self.assertIsNone(bindings.dictionary_linq_element(ref, 'Count'))
        self.assertIsNone(bindings.dictionary_linq_element(('', 'external::' + dictionary + '<#int,unknown>'), 'Any'))
        external[dictionary] = dictionary_info[:7] + ((None, ((collection, ((pair, (0, 1)),)), (enumerable, (1,)))),)
        self.assertIsNone(bindings.dictionary_linq_element(ref, 'Any'))
        external[dictionary] = dictionary_info[:7] + ((None, ((collection, ((pair, (1, 0)),)), (enumerable, ((pair, (1, 0)),)))),)
        self.assertIsNone(bindings.dictionary_linq_element(ref, 'Any'))
        external[dictionary] = dictionary_info[:7] + ((None, ((collection, ((pair, (0, 2)),)),)),)
        self.assertIsNone(bindings.dictionary_linq_element(ref, 'Any'))
        external[dictionary] = dictionary_info
        del external[enumerable]
        self.assertIsNone(bindings.dictionary_linq_element(ref, 'Any'))

    def test_source_dictionary_linq_element_requires_complete_source_chain(self):
        tick = chr(96)
        prefix = 'System.Collections.Generic.'
        dictionary, enumerable, pair = (prefix + name + tick + arity for name, arity in
            (('IDictionary', '2'), ('IEnumerable', '1'), ('KeyValuePair', '2')))
        external = {
            dictionary: ('interface', (None,), frozenset(), '', {}, {}, (),
                         (None, ((enumerable, ((pair, (0, 1)),)),))),
            enumerable: ('interface', (), frozenset(), ''),
            pair: ('struct', ('System.ValueType',), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), ''),
        }
        source, derived = 'N.Map' + tick + '2', 'N.Reversed' + tick + '2'
        bindings = ReceiverBindings([source, derived], external_types=external)
        bindings.classes.update((source, derived))
        bindings.type_parameters.update({source: ('K', 'V'), derived: ('V', 'K')})
        bindings.type_bases.update({source: [(source, 'external::' + dictionary + '<!K,!V>')],
                                    derived: [(derived, 'global::' + source + '<!K,!V>')]})
        reference = ('N.Caller', 'global::' + derived + '<#string,#int>')
        self.assertEqual(bindings.source_dictionary_linq_element(reference, 'Any'),
                         'external::' + pair + '<#int,#string>')
        bindings.incomplete_type_bases.add(source)
        self.assertIsNone(bindings.source_dictionary_linq_element(reference, 'Any'))
        bindings.incomplete_type_bases.clear()
        bindings.type_bases[source].append((source, 'external::Unknown'))
        self.assertIsNone(bindings.source_dictionary_linq_element(reference, 'Any'))
        bindings.type_bases[source].pop()
        bindings.scalar_members[(source, 'Any')] = None
        self.assertIsNone(bindings.source_dictionary_linq_element(reference, 'Any'))
        del bindings.scalar_members[(source, 'Any')]
        bindings.type_bases[source] = [(source, 'global::' + derived + '<!V,!K>')]
        self.assertIsNone(bindings.source_dictionary_linq_element(reference, 'Any'))

    def test_source_dictionary_tuple_member_requires_readable_unshadowed_root(self):
        raw = b"""class Child {
            void Run() { Use(Values); Use(this.Values); Use(Hidden); Use(WriteOnly); }
            void Shadow(object Values) { Use(Values); Use(this.Values); }
            static void StaticRun() { Use(Values); }
        }"""
        codec, tree = parse_source(raw)
        methods = tree.root_node.named_children[0].child_by_field_name('body').named_children
        tick = chr(96)
        prefix = 'System.Collections.Generic.'
        dictionary, enumerable, pair = (prefix + name + tick + arity for name, arity in
            (('IDictionary', '2'), ('IEnumerable', '1'), ('KeyValuePair', '2')))
        external = {
            dictionary: ('interface', (None,), frozenset(), '', {}, {}, (),
                         (None, ((enumerable, ((pair, (0, 1)),)),))),
            enumerable: ('interface', (), frozenset(), ''),
            pair: ('struct', ('System.ValueType',), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), ''),
        }
        source = 'Map' + tick + '2'
        bindings = ReceiverBindings([source, 'Parent', 'Child'], external_types=external)
        bindings.classes.update((source, 'Parent', 'Child'))
        bindings.type_parameters[source] = ('K', 'V')
        bindings.type_bases[source] = [(source, 'external::' + dictionary + '<!K,!V>')]
        bindings.base_types.add('Child')
        bindings.bases['Child'] = ('Child', 'global::Parent')
        arguments = '<tuple::<#string,#string>,tuple::<#int,#int>>'
        value = '@global::' + source + arguments
        bindings.scalar_members.update({
            ('Parent', 'Values'): (value, False, True, False, False, True),
            ('Parent', 'Hidden'): (value, False, True, False, False, False),
            ('Parent', 'WriteOnly'): (value, False, False, True, False, False),
        })
        def roots(method):
            return [bindings.source_collection_member_root(
                statement.named_children[0].child_by_field_name('arguments').named_children[0].named_children[0],
                method, 'Child', raw, codec, {}, 'FirstOrDefault')
                    for statement in method.child_by_field_name('body').named_children]
        expected = ('type', ('Child', 'external::' + pair + arguments + '[]'))
        self.assertEqual(roots(methods[0]), [expected, expected, None, None])
        self.assertEqual(roots(methods[1]), [None, expected])
        self.assertEqual(roots(methods[2]), [None])
        bindings.incomplete_type_bases.add(source)
        self.assertEqual(roots(methods[0]), [None] * 4)

    def test_key_value_pair_linq_result_requires_verified_element_predicate(self):
        raw = b"""using System.Collections.Generic;
        using System.Linq;
        class C {
            void Run(IDictionary<string,int> map) {
                map.FirstOrDefault(x => x.Value == 1);
                map.Last(x => x.Value == 1);
                map.Any(x => x.Value == 1);
                map.Where(x => x.Value == 1);
                map.FirstOrDefault();
                map.FirstOrDefault(default);
                map.FirstOrDefault(predicate: x => x.Value == 1);
                map.FirstOrDefault((x) => x.Value == 1);
                map.FirstOrDefault(x => x.Value == 1, default);
            }
        }"""
        codec, tree = parse_source(raw)
        declaration = next(n for n in tree.root_node.named_children if n.type == 'class_declaration')
        method = declaration.child_by_field_name('body').named_children[0]
        tick = chr(96)
        prefix = 'System.Collections.Generic.'
        dictionary, enumerable, pair = (prefix + name + tick + arity for name, arity in
            (('IDictionary', '2'), ('IEnumerable', '1'), ('KeyValuePair', '2')))
        external = {
            dictionary: ('interface', (None,), frozenset(), '', {}, {}, (),
                         (None, ((enumerable, ((pair, (0, 1)),)),))),
            enumerable: ('interface', (), frozenset(), ''),
            pair: ('struct', ('System.ValueType',), frozenset({'Key', 'Value'}), '', {}, {}, (), (None, ()),
                   {'Key': 0, 'Value': 1}),
            'System.Linq.Enumerable': ('class', (), frozenset({'FirstOrDefault', 'Last', 'Any', 'Where'}), ''),
        }
        bindings = ReceiverBindings(['C'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        calls = [statement.named_children[0] for statement in method.child_by_field_name('body').named_children]
        def results():
            return [bindings.linq_element_result(call, method, 'C', raw, codec, aliases) for call in calls]
        expected = ('C', 'external::' + pair + '<#string,#int>')
        self.assertEqual(results(), [expected, expected] + [None] * 7)
        bindings.linq_methods.add('FirstOrDefault')
        self.assertEqual(results(), [None, expected] + [None] * 7)
        del external[enumerable]
        self.assertEqual(results(), [None] * 9)

    def test_linq_logical_predicate_requires_known_calls(self):
        raw = b"""class Item {} class C { void Run(Item[] values) {
            values.Where(x => x.Name.StartsWith("a") && x.Name != "b");
            values.Where(x => x.Name.Unknown("a") && x.Name != "b");
        }}"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        expressions = [s.named_children[0].child_by_field_name('arguments').named_children[0].named_children[0]
                       for s in method.child_by_field_name('body').named_children]
        types = {'System.String': ('class', ('System.Object',), frozenset({'StartsWith'}), '', {}, {}, (), (None, ()),
                                    {}, None, None, {'StartsWith': ('bool', (('string',),))})}
        bindings = ReceiverBindings(['Item','C'], external_types=types)
        bindings.classes.add('Item')
        bindings.scalar_members[('Item','Name')] = ('string', False, True, True, True, False)
        aliases = bindings.aliases(tree, raw, codec)
        def result():
            return [bindings.source_linq_predicate_body(e.child_by_field_name('body'), e.child_by_field_name('parameters'),
                    ('C','global::Item'), method, 'C', raw, codec, aliases) for e in expressions]
        self.assertEqual(result(), [True, False])
        types['System.String'] = types['System.String'][:11]
        self.assertEqual(result(), [False, False])

    def test_lookup_foreach_requires_exact_key_and_cli_indexer(self):
        raw = b"""using System.Linq; class Item {} class C {
            void Run(Item[] items) {
                var lookup = items.ToLookup(x => x.Name);
                void Build(string key, int wrong) {
                    foreach (var item in lookup[key]) {}
                    foreach (var item in lookup[wrong]) {}
                }
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        local = method.child_by_field_name('body').named_children[1]
        loops = local.child_by_field_name('body').named_children
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        iterator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        lookup = 'System.Linq.ILookup' + chr(96) + '2'
        external = {
            lookup: ('interface', (), frozenset(), '') + (None,) * 21 + ({'get_Item': (0,1)},),
            enumerable: ('interface', (), frozenset({'GetEnumerator'}), '', {}, {}, (), (None, ()),
                         {}, None, None, {}, frozenset(), (iterator,(0,))),
            iterator: ('interface', (), frozenset({'Current'}), '', {}, {}, (), (None,()), {'Current':0}),
            'System.Linq.Enumerable': ('class', (), frozenset({'ToLookup'}), ''),
            'System.Array': ('class', (), frozenset(), '')
        }
        bindings = ReceiverBindings(['Item','C'], external_types=external)
        bindings.classes.add('Item')
        bindings.scalar_members[('Item','Name')] = ('string', False, True, True, True, False)
        aliases = bindings.aliases(tree, raw, codec)
        def result():
            return [bindings.lookup_foreach_element(loop.child_by_field_name('right'), local, 'C', raw, codec, aliases)
                    for loop in loops]
        self.assertEqual(result(), [('C','Item'), None])
        external[lookup] = external[lookup][:25]
        self.assertEqual(result(), [None, None])

    def test_where_to_list_reference_requires_exact_framework_and_predicate(self):
        import json
        from pathlib import Path
        raw = b"""using System.Collections.Generic; using System.Linq;
        class C {
            void Run(List<Item> items) {
                items.Where(x => x.Active).ToList();
                items.Where(x => x.Active).ToList(1);
                items.Where(x => x.Name).ToList();
                items.Select(x => x).ToList();
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        calls = [statement.named_children[0] for statement in method.child_by_field_name('body').named_children]
        external = json.loads((Path(__file__).parent / 'tests/binding/foreach_materialized_where_list.json').read_text())
        external = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                    for name, (kind, bases, members, indexer, *rest) in external.items()}
        bindings = ReceiverBindings(['C','Item'], external_types=external)
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name:'class' for name in bindings.types})
        bindings.scalar_members['Item','Active'] = ('bool', False, True, True, True, False)
        bindings.scalar_members['Item','Name'] = ('string', False, True, True, True, False)
        aliases = bindings.aliases(tree, raw, codec)
        canonical = ('C', 'external::System.Collections.Generic.List' + chr(96) + '1<global::Item>')
        def result():
            return [bindings.materialized_where_list_reference(call, method, 'C', raw, codec, aliases)
                    for call in calls]
        self.assertEqual(result(), [canonical, None, None, None])
        bindings.linq_methods.add('ToList')
        self.assertEqual(result(), [None] * 4)
        bindings.linq_methods.remove('ToList')
        del external['System.Collections.Generic.List' + chr(96) + '1']
        self.assertEqual(result(), [None] * 4)

    def test_linq_foreach_element_requires_verified_enumerator_and_ordered_slot(self):
        raw = b"""using System.Linq; class Item {} class C {
            void Run(Item[] values) {
                values.Where(x=>true).OrderBy(x=>x);
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        call = method.child_by_field_name('body').named_children[0].named_children[0]
        sequence = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        iterator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        ordered = 'System.Linq.IOrderedEnumerable' + chr(96) + '1'
        external = {
            'System.Linq.Enumerable': ('class', (), frozenset({'Where', 'OrderBy'}), ''),
            'System.Array': ('class', ('System.Object',), frozenset(), ''),
            sequence: ('interface', (), frozenset({'GetEnumerator'}), '', {}, {}, (), (None, ()),
                       {}, None, None, {}, frozenset(), (iterator,(0,))),
            iterator: ('interface', (), frozenset({'Current'}), '', {}, {}, (), (None,()), {'Current':0}),
            ordered: ('interface', (None,), frozenset(), '', {}, {}, (), (None, ((sequence,(0,)),))),
        }
        bindings = ReceiverBindings(['Item', 'C'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        def result():
            return bindings.linq_foreach_source_element(call, method, 'C', raw, codec, aliases)
        self.assertEqual(result(), ('C','Item'))
        original = external[ordered]
        external[ordered] = original[:7] + ((None, ((sequence, (1,)),)),)
        self.assertIsNone(result())
        external[ordered] = original
        external[iterator] = external[iterator][:8]
        self.assertIsNone(result())

    def test_linq_source_element_result_requires_verified_collection_and_element_overload(self):
        raw = b"""using System.Linq; class Item {} class C {
            void Run(Item[] values) {
                values.FirstOrDefault(x => true);
                values.FirstOrDefault();
                values.Count(x => true);
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        external = {'System.Linq.Enumerable': ('class', (), frozenset({'FirstOrDefault', 'Count'}), ''),
                    'System.Array': ('class', ('System.Object',), frozenset(), '')}
        bindings = ReceiverBindings(['Item', 'C'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        calls = [s.named_children[0] for s in method.child_by_field_name('body').named_children]
        def results():
            return [bindings.linq_element_result(c, method, 'C', raw, codec, aliases) for c in calls]
        self.assertEqual(results(), [('C', 'Item'), ('C', 'Item'), None])
        bindings.linq_methods.add('FirstOrDefault')
        self.assertEqual(results(), [None, None, None])

    def test_source_concurrent_bag_member_linq_requires_nominal_ancestry_and_unshadowed_getter(self):
        import json
        from pathlib import Path
        raw = b"""using System.Linq; class C {
            void Run(C other) { Call(Records); Call(other.Records); Call(x => Records.Any(y => true)); }
            void Shadow(object Records) { Call(Records); }
            void LambdaShadow() { Call(Records => Records.Any(y => true)); }
        }"""
        codec, tree = parse_source(raw)
        methods = tree.root_node.named_children[-1].child_by_field_name('body').named_children
        external = json.loads((Path(__file__).parent / 'tests/binding/linq_nested_bag_source_callbacks.json').read_text())
        external = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                    for name, (kind, bases, members, indexer, *rest) in external.items()}
        bindings = ReceiverBindings(['C','Item'], external_types=external)
        bindings.classes.update(bindings.types)
        bindings.kinds.update({name:'class' for name in bindings.types})
        bag = 'System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1'
        value = '@external::' + bag + '<global::Item>'
        key = ('C', 'Records')
        bindings.scalar_members[key] = (value, False, True, True, True, False)
        aliases = bindings.aliases(tree, raw, codec)
        def roots(method):
            nodes, pending = [], [method]
            while pending:
                node = pending.pop()
                if node.type == 'argument':
                    expr = node.named_children[0]
                    if expr.type == 'identifier' or expr.type == 'member_access_expression':
                        nodes.append(expr)
                if node.type == 'member_access_expression' and raw[node.start_byte:node.end_byte].endswith(b'.Any'):
                    nodes.append(node.child_by_field_name('expression'))
                pending.extend(reversed(node.named_children))
            return [bindings.source_concurrent_bag_member_root(n, method, 'C', raw, codec, aliases, 'Any') for n in nodes]
        wanted = ('type', ('C', 'global::Item[]'))
        self.assertEqual(roots(methods[0]), [wanted, wanted, wanted])
        self.assertEqual(roots(methods[1]), [None])
        self.assertEqual(roots(methods[2]), [None])
        bindings.scalar_members[key] = (value, False, False, True, True, False)
        self.assertEqual(roots(methods[0]), [None] * 3)
        bindings.scalar_members[key] = (value, False, True, True, True, False)
        info = external[bag]
        external[bag] = info[:2] + (frozenset({'Any'}),) + info[3:]
        self.assertEqual(roots(methods[0]), [None] * 3)
        del external[bag]
        self.assertEqual(roots(methods[0]), [None] * 3)

    def test_linq_collection_member_requires_readable_instance_and_unshadowed_root(self):
        raw = b'''class Model {
            void Run(Model other, object Values) {
                Call(Values);
                Call(this.Values);
                Call(other.Values);
                Call(other.Hidden);
                Call(other.WriteOnly);
                Call(other.Static);
                Call(Unknown);
                Call(other.Child.Values);
            }
            static void StaticRun() { Call(Values); Call(this.Values); }
        }'''
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['Model', 'Items', 'Caller'])
        bindings.classes.update(('Model', 'Items', 'Caller'))
        def member(value, static=False, readable=True, public=True):
            return value, static, readable, public, False, False
        bindings.scalar_members.update({
            ('Model', 'Values'): member('@global::Items'),
            ('Model', 'Hidden'): member('@global::Items', public=False),
            ('Model', 'WriteOnly'): member('@global::Items', readable=False),
            ('Model', 'Static'): member('@global::Items', static=True),
            ('Model', 'Child'): member('@global::Model'),
        })
        aliases = bindings.aliases(tree, raw, codec)
        methods = tree.root_node.named_children[0].child_by_field_name('body').named_children
        def arguments(method, caller):
            pending, values = [method], []
            while pending:
                node = pending.pop()
                if node.type == 'argument':
                    value = node.named_children[0]
                    values.append(bindings.linq_source_member_value(value, method, caller, raw, codec, aliases))
                pending.extend(reversed(node.named_children))
            return values
        self.assertEqual(arguments(methods[0], 'Model'),
                         [None, '@global::Items', '@global::Items', '@global::Items', None, None, None, '@global::Items'])
        self.assertEqual(arguments(methods[0], 'Caller')[3], None)
        self.assertEqual(arguments(methods[1], 'Model'), [None, None])

    def test_nested_parameterless_trim_requires_exact_string_instance_group(self):
        raw = b"""class C {
            void Run(string text, dynamic unknown, object boxed, C custom) {
                Probe("prefix" + text.Trim());
                string local = text;
                Probe(local.Trim() + ":suffix");
                Probe("prefix" + text.Trim('a'));
                Probe("prefix" + unknown.Trim());
                Probe("prefix" + boxed.Trim());
                Probe("prefix" + custom.Trim());
                Probe("prefix" + text.Trim<char>());
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        pending, calls = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if function and raw[function.start_byte:function.end_byte] == b'Probe':
                    calls.append(node)
            pending.extend(reversed(node.named_children))
        from csharp_scalar_binding import scalar_arguments
        string_info = ('class', ('System.Object',), frozenset({'Trim'}), '', {}, {}, (), (None, ()),
                       {}, None, None, {'Trim': ('string', ((), ('char',), ('char[]',)))})
        obj_info = ('class', (), frozenset(), '')
        def run(string=string_info, obj=obj_info, shadow=False):
            external = {'System.String': string, 'System.Object': obj}
            binding = ReceiverBindings(['C'] + (['System.String'] if shadow else []), external_types=external)
            return [scalar_arguments(call, method, raw, codec, binding, 'C', {}) for call in calls]
        self.assertEqual(run(), [['string'], ['string']] + [None] * 5)
        net48 = string_info[:11] + ({'Trim': ('string', ((), ('char[]',)))},)
        self.assertEqual(run(net48), [['string'], ['string']] + [None] * 5)
        for proof in (None, ('string', ((),)), ('string', (('char[]',),)),
                      ('string', ((), (), ('char[]',))), ('string', ((), ('int',), ('char[]',))),
                      ('object', ((), ('char[]',))), ('string', ((), ('char[]',), (True,)))):
            bad = string_info[:11] + ({'Trim': proof},)
            self.assertEqual(run(bad), [None] * 7, proof)
        self.assertEqual(run(string_info[:11]), [None] * 7)
        self.assertEqual(run(string_info[:2] + (frozenset(),) + string_info[3:]), [None] * 7)
        self.assertEqual(run(obj=('class', (), frozenset({'Trim'}), '')), [None] * 7)
        self.assertEqual(run(shadow=True), [None] * 7)

    def test_string_concatenation_receiver_requires_proven_builtin_operands(self):
        from csharp_extension_binding import primitive_receiver
        from csharp_scalar_binding import numeric_expression_type
        raw = b"""class C {
            void Run(string text, int number, object value, bool flag, char character,
                     dynamic unknown, C custom, int? nullable) {
                (text + "x").Use();
                (text + number).Use();
                (value + text).Use();
                (text + flag).Use();
                (character + text).Use();
                (text + unknown).Use();
                (text + custom).Use();
                (text + nullable).Use();
                (text - "x").Use();
                (character + number).Use();
                (number + 1).Use();
                var joined = text + ":" + number + value;
                joined.Use();
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                values.append(node.child_by_field_name('function').child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['C'])
        self.assertEqual([primitive_receiver(node, method, 'C', raw, codec, bindings) for node in values],
                         ['string'] * 5 + [None] * 4 + ['int', 'int', 'string'])
        # The default arithmetic helper remains numeric-only and infers
        # each operand at most once when string concatenation is enabled.
        binary = values[0].named_children[0]
        calls = []
        def infer(node):
            calls.append(node)
            return 'string'
        self.assertIsNone(numeric_expression_type(binary, infer))
        calls.clear()
        self.assertEqual(numeric_expression_type(binary, infer, allow_string=True), 'string')
        self.assertEqual(len(calls), 2)

    def test_arithmetic_extension_receiver_requires_proven_primitive_operands(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class C {
            void Run(int i, decimal d, double f, int? nullable, uint unsigned,
                     byte small, object unknown, bool flag, C custom, dynamic dynamicValue) {
                (d + i).Use();
                (-i).Use();
                (d + f).Use();
                (nullable + i).Use();
                (unsigned + i).Use();
                (small + i).Use();
                (unknown + i).Use();
                (flag + i).Use();
                (custom + i).Use();
                (dynamicValue + i).Use();
                (i << 1).Use();
                (i == 2).Use();
                (++i).Use();
                (!flag).Use();
                (-2147483648).Use();
                (checked(i + 1)).Use();
            }
        }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                values.append(node.child_by_field_name('function').child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['C'])
        kinds = [primitive_receiver(node, method, 'C', raw, codec, bindings) for node in values]
        # !flag is a verified built-in boolean expression; unsupported
        # arithmetic, comparisons and user-defined operators stay unbound.
        self.assertEqual(kinds, ['decimal', 'int'] + [None] * 11 + ['bool', None, None])

    def test_dictionary_field_delegate_lambda_requires_exact_initializer_and_setter(self):
        raw = b"""using System;
        using System.Collections.Generic;
        class C {
            static Dictionary<string,Action<C,int,Editor>> Good = new() {
                ["x"] = static (model,i,editor) => editor.Text.Flag(),
                [nameof(Good)] = static (model,i,editor) => editor.Text.Flag()
            };
            static Dictionary<string,Action<C,int,Editor>> WrongKey = new() { [1] = (c,i,e) => e.Text.Flag() };
            static Dictionary<string,Action<C,int,Editor>> CollectionAdd = new() { { "x", (c,i,e) => e.Text.Flag() } };
            static Dictionary<string,Action<C,int,Editor>> Explicit = new Dictionary<string,Action<C,int,Editor>>() {
                ["x"] = (c,i,e) => e.Text.Flag()
            };
            static Dictionary<string,Action<C,int,Editor>> WrongType = new Dictionary<string,Action<Editor,int,C>>() {
                ["x"] = (e,i,c) => e.Text.Flag()
            };
        }"""
        codec, tree = parse_source(raw)
        declaration = next(n for n in tree.root_node.named_children if n.type == 'class_declaration')
        fields = [n.named_children[-1].named_children[-1] for n in declaration.child_by_field_name('body').named_children]
        tick = chr(96)
        dictionary = 'System.Collections.Generic.Dictionary' + tick + '2'
        info = ('class', ('System.Object',), frozenset({'Item'}), None, {}, {}, (), (None, ()), {}, (1, 0), (0, 1))
        external = {
            dictionary: info,
            'System.Action' + tick + '3': ('class', ('System.MulticastDelegate',), frozenset(), ''),
        }
        bindings = ReceiverBindings(['C', 'Editor'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        def contexts():
            output = []
            for field in fields:
                pending = [field]
                while pending:
                    node = pending.pop()
                    if node.type == 'lambda_expression':
                        output.append(bindings.field_delegate_parameters(field, node, 'C', raw, codec, aliases))
                    pending.extend(reversed(node.named_children))
            return output
        model = {'model': ('C', 'global::C'), 'i': ('C', '#int'), 'editor': ('C', 'global::Editor')}
        short = {'c': ('C', 'global::C'), 'i': ('C', '#int'), 'e': ('C', 'global::Editor')}
        self.assertEqual(contexts(), [model, model, None, None, short, None])
        bindings.field_delegate_bindings.clear()
        external[dictionary] = info[:10]
        self.assertEqual(contexts(), [None] * 6)
        bindings.field_delegate_bindings.clear()
        external[dictionary] = info[:10] + ((1, 0),)
        self.assertEqual(contexts(), [None] * 6)
        bindings.field_delegate_bindings.clear()
        external[dictionary] = info
        bindings.scalar_members[('C', 'nameof')] = None
        self.assertEqual(contexts(), [model, None, None, None, short, None])
        del bindings.scalar_members[('C', 'nameof')]
        bindings.base_types.add('C')
        bindings.type_bases['C'] = [('C', 'external::Lib.Base')]
        external['Lib.Base'] = ('class', ('System.Object',), frozenset(), '')
        external['System.Object'] = ('class', (), frozenset(), '')
        bindings.field_delegate_bindings.clear()
        self.assertEqual(contexts(), [model, model, None, None, short, None])
        external['Lib.Base'] = ('class', ('System.Object',), frozenset({'nameof'}), '')
        bindings.field_delegate_bindings.clear()
        self.assertEqual(contexts(), [model, None, None, None, short, None])

    def test_direct_field_delegate_context_requires_nominal_exact_parameters(self):
        raw = b"""using System;
        class C {
            static Func<string,int> Good = (string value) => value.Flag();
            static Action<string> Implicit = value => value.Flag();
            static Func<string,int> Wrong = (int value) => value.Flag();
            static Action<string> WrongCount = (x,y) => x.Flag();
            static Action<string> Ref = (ref string value) => value.Flag();
            static Custom<string> Unknown = value => value.Flag();
            static Func<string,int> Nested = value => (() => value.Flag())();
            static int Plain = 0;
        }"""
        codec, tree = parse_source(raw)
        declaration = next(n for n in tree.root_node.named_children if n.type == 'class_declaration')
        fields = [n.named_children[-1].named_children[-1] for n in declaration.child_by_field_name('body').named_children]
        tick = chr(96)
        external = {
            'System.Func' + tick + '2': ('class', ('System.MulticastDelegate',), frozenset(), ''),
            'System.Action' + tick + '1': ('class', ('System.MulticastDelegate',), frozenset(), ''),
        }
        bindings = ReceiverBindings(['C'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        def parameters(field):
            expression = field.named_children[-1]
            return bindings.field_delegate_parameters(field, expression, 'C', raw, codec, aliases)
        self.assertEqual([parameters(field) for field in fields],
                         [{'value': ('C', '#string')}, {'value': ('C', '#string')}, None, None, None, None,
                          {'value': ('C', '#string')}, None])
        nested = fields[6].named_children[-1].child_by_field_name('body')
        pending = [nested]
        while pending:
            node = pending.pop()
            if node.type == 'lambda_expression':
                self.assertIsNone(bindings.field_lambda_context(node.child_by_field_name('body'), fields[6],
                                                               'C', raw, codec, aliases))
                break
            pending.extend(node.named_children)
        bindings.field_delegate_bindings.clear()
        external['System.Func' + tick + '2'] = ('class', ('System.Object',), frozenset(), '')
        self.assertIsNone(parameters(fields[0]))

    def test_inherited_external_getter_requires_complete_unshadowed_source_chain(self):
        from csharp_extension_binding import primitive_receiver
        raw = b"""class Child {
            void Run() {
                InnerException.Message.Flag();
                this.InnerException.Message.Flag();
                Message.Flag();
                this.Message.Flag();
            }
            static void StaticRun() { Message.Flag(); }
            void Shadow(object InnerException) { InnerException.Message.Flag(); }
        }"""
        codec, tree = parse_source(raw)
        methods = tree.root_node.named_children[0].child_by_field_name('body').named_children
        info = ('class', ('System.Object',), frozenset({'InnerException', 'Message'}), '',
                {'InnerException': '@external::System.Exception', 'Message': 'string'})
        external = {'System.Exception': info, 'System.Object': ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['Child', 'Parent'], external_types=external)
        bindings.classes.update(('Child', 'Parent'))
        bindings.base_types.update(('Child', 'Parent'))
        bindings.bases.update({'Child': ('Child', 'global::Parent'),
                               'Parent': ('Parent', 'external::System.Exception')})
        def kinds(method):
            values, pending = [], [method]
            while pending:
                node = pending.pop()
                if node.type == 'invocation_expression':
                    values.append(node.child_by_field_name('function').child_by_field_name('expression'))
                pending.extend(reversed(node.named_children))
            return [primitive_receiver(value, method, 'Child', raw, codec, bindings) for value in values]
        self.assertEqual(kinds(methods[0]), ['string'] * 4)
        self.assertEqual(kinds(methods[1]), [None])
        self.assertEqual(kinds(methods[2]), [None])
        bindings.scalar_members[('Parent', 'InnerException')] = None
        self.assertEqual(kinds(methods[0]), [None, None, 'string', 'string'])
        del bindings.scalar_members[('Parent', 'InnerException')]
        bindings.incomplete_type_bases.add('Parent')
        self.assertEqual(kinds(methods[0]), [None] * 4)
        bindings.incomplete_type_bases.clear()
        external['System.Exception'] = info[:4] + ({'Message': 'string'},)
        self.assertEqual(kinds(methods[0]), [None, None, 'string', 'string'])
        del external['System.Exception']
        self.assertEqual(kinds(methods[0]), [None] * 4)

    def test_conditional_to_string_requires_exact_object_or_string_and_indexer(self):
        from csharp_extension_binding import primitive_receiver
        raw = b"""using System.Collections;
        class C {
            void Run(object item, string text, IList items, int index, long wide, dynamic dynamicItem,
                     C custom, object[] array) {
                (item?.ToString()).Flag();
                (text?.ToString()).Flag();
                (items[index]?.ToString()).Flag();
                (items[wide]?.ToString()).Flag();
                (items[index,index]?.ToString()).Flag();
                (item?.ToString("x")).Flag();
                (item?.GetType()).Flag();
                (dynamicItem?.ToString()).Flag();
                (custom?.ToString()).Flag();
                (array[index]?.ToString()).Flag();
                for(int i=0;i<items.Count;i++) {
                    var value = items[i]?.ToString();
                    value.Flag();
                }
            }
        }"""
        codec, tree = parse_source(raw)
        declaration = next(n for n in tree.root_node.named_children if n.type == 'class_declaration')
        method = declaration.child_by_field_name('body').named_children[0]
        name = 'System.Collections.IList'
        info = ('interface', (), frozenset({'Item'}), 'object', {}, {}, (('int',),))
        bindings = ReceiverBindings(['C'], external_types={name: info})
        aliases = bindings.aliases(tree, raw, codec)
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if function.type == 'member_access_expression':
                    values.append(function.child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        def kinds():
            return [primitive_receiver(node, method, 'C', raw, codec, bindings, aliases) for node in values]
        self.assertEqual(kinds(), ['string'] * 3 + [None] * 7 + ['string'])
        bindings.external_types[name] = info[:6]
        self.assertEqual(kinds(), ['string'] * 2 + [None] * 9)

    def test_string_indexer_char_requires_string_and_exact_int(self):
        from csharp_extension_binding import primitive_receiver
        raw = b"""class C {
            void Run(string text, int index, long wide, object unknown, int? nullable,
                     string[] strings, C custom, dynamic dynamicText) {
                text[index].Use();
                text[0].Use();
                text[wide].Use();
                text[unknown].Use();
                text[nullable].Use();
                text[^1].Use();
                text[1..2].Use();
                text[index,index].Use();
                text[ref index].Use();
                strings[index].Use();
                custom[index].Use();
                dynamicText[index].Use();
                ("abc")[1].Use();
                "abc"u8[0].Use();
                for (int i=0;i<text.Length;i++) {
                    text[i].Use();
                }
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['C'])
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                values.append(node.child_by_field_name('function').child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        self.assertEqual([primitive_receiver(node, method, 'C', raw, codec, bindings) for node in values],
                         ['char', 'char'] + [None] * 7 + ['string', None, None, 'char', None, 'char'])

    def test_static_dictionary_indexer_requires_readable_unshadowed_source_type(self):
        from csharp_extension_binding import primitive_receiver
        raw = b"""using System.Collections.Generic;
        class C {
            void Run() {
                Registry.Map[Status.Ready].Name.Use();
                Registry.Hidden[Status.Ready].Name.Use();
                Registry.WriteOnly[Status.Ready].Name.Use();
                Registry.Instance[Status.Ready].Name.Use();
                Registry.Map[Other.Ready].Name.Use();
                Registry.Map[0].Name.Use();
            }
            void Shadow(Registry Registry) {
                Registry.Map[Status.Ready].Name.Use();
            }
        }"""
        codec, tree = parse_source(raw)
        declaration = next(n for n in tree.root_node.named_children if n.type == 'class_declaration')
        methods = declaration.child_by_field_name('body').named_children
        dictionary = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        info = ('class', ('System.Object',), frozenset({'Item'}), None, {}, {}, (), (None, ()), {}, (1, 0))
        bindings = ReceiverBindings(['C', 'Item', 'Status', 'Other', 'Registry'], external_types={dictionary: info})
        bindings.classes.update(('C', 'Item', 'Registry'))
        bindings.enum_members.update({'Status': frozenset({'Ready'}), 'Other': frozenset({'Ready'})})
        value = '@external::' + dictionary + '<global::Status,global::Item>'
        bindings.scalar_members.update({
            ('Item', 'Name'): ('string', False, True, True, False, False),
            ('Registry', 'Map'): (value, True, True, True, False, False),
            ('Registry', 'Hidden'): (value, True, True, False, False, False),
            ('Registry', 'WriteOnly'): (value, True, False, True, False, False),
            ('Registry', 'Instance'): (value, False, True, True, False, False),
        })
        aliases = bindings.aliases(tree, raw, codec)
        def kinds(method):
            pending, values = [method], []
            while pending:
                node = pending.pop()
                if node.type == 'invocation_expression':
                    values.append(node.child_by_field_name('function').child_by_field_name('expression'))
                pending.extend(reversed(node.named_children))
            return [primitive_receiver(node, method, 'C', raw, codec, bindings, aliases) for node in values]
        self.assertEqual(kinds(methods[0]), ['string'] + [None] * 5)
        self.assertEqual(kinds(methods[1]), [None])
        bindings.scalar_members[('C', 'Registry')] = None
        self.assertEqual(kinds(methods[0]), [None] * 6)
        del bindings.scalar_members[('C', 'Registry')]
        bindings.external_types[dictionary] = info[:9]
        self.assertEqual(kinds(methods[0]), [None] * 6)

    def test_dictionary_enum_cast_requires_known_source_enum_and_exact_int_operand(self):
        from csharp_extension_binding import primitive_receiver
        raw = b"""using System.Collections.Generic;
        class C {
            void Run(Dictionary<Status,Item> map, Room room, int id, long wide, int? nullable, object unknown,
                     dynamic dynamicValue, Status current) {
                map[(Status)id].Name.Use();
                map[(Status)room.State].Name.Use();
                map[((Status)1)].Name.Use();
                map[(Status)wide].Name.Use();
                map[(Status)nullable].Name.Use();
                map[(Status)unknown].Name.Use();
                map[(Status)dynamicValue].Name.Use();
                map[(Other)id].Name.Use();
                map[(Fake)id].Name.Use();
                map[(Status)current].Name.Use();
            }
        }"""
        codec, tree = parse_source(raw)
        declaration = next(n for n in tree.root_node.named_children if n.type == 'class_declaration')
        method = declaration.child_by_field_name('body').named_children[0]
        dictionary = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        info = ('class', ('System.Object',), frozenset({'Item'}), None, {}, {}, (), (None, ()), {}, (1, 0))
        bindings = ReceiverBindings(['C', 'Item', 'Room', 'Status', 'Other', 'Fake'], external_types={dictionary: info})
        bindings.classes.update(('C', 'Item', 'Room', 'Fake'))
        bindings.enum_members.update({'Status': frozenset({'Ready'}), 'Other': frozenset({'Ready'})})
        bindings.scalar_members.update({
            ('Item', 'Name'): ('string', False, True, True, False, False),
            ('Room', 'State'): ('int', False, True, True, False, False),
        })
        aliases = bindings.aliases(tree, raw, codec)
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                values.append(node.child_by_field_name('function').child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        def kinds():
            return [primitive_receiver(node, method, 'C', raw, codec, bindings, aliases) for node in values]
        self.assertEqual(kinds(), ['string'] * 3 + [None] * 7)
        bindings.enum_members.pop('Status')
        self.assertEqual(kinds(), [None] * 10)

    def test_dictionary_enum_key_requires_declared_constant_and_unshadowed_qualifier(self):
        from csharp_extension_binding import primitive_receiver
        raw = b"""using System.Collections.Generic;
        class C {
            void Run(Dictionary<Status,Item> map, Status key) {
                map[Status.Ready].Name.Use();
                map[Status.Missing].Name.Use();
                map[Other.Ready].Name.Use();
                map[Fake.Ready].Name.Use();
                map[key].Name.Use();
                map[0].Name.Use();
            }
            void Shadow(Dictionary<Status,Item> map, Fake Status) {
                map[Status.Ready].Name.Use();
            }
        }"""
        codec, tree = parse_source(raw)
        declaration = next(n for n in tree.root_node.named_children if n.type == 'class_declaration')
        methods = declaration.child_by_field_name('body').named_children
        dictionary = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        info = ('class', ('System.Object',), frozenset({'Item'}), None, {}, {}, (), (None, ()), {}, (1, 0))
        bindings = ReceiverBindings(['C', 'Item', 'Status', 'Other', 'Fake'], external_types={dictionary: info})
        bindings.classes.update(('C', 'Item', 'Fake'))
        bindings.enum_members.update({'Status': frozenset({'Ready'}), 'Other': frozenset({'Ready'})})
        bindings.scalar_members[('Item', 'Name')] = ('string', False, True, True, False, False)
        bindings.scalar_members[('Fake', 'Ready')] = ('@global::Status', True, True, True, False, False)
        aliases = bindings.aliases(tree, raw, codec)
        def kinds(method):
            pending, values = [method], []
            while pending:
                node = pending.pop()
                if node.type == 'invocation_expression':
                    values.append(node.child_by_field_name('function').child_by_field_name('expression'))
                pending.extend(reversed(node.named_children))
            return [primitive_receiver(node, method, 'C', raw, codec, bindings, aliases) for node in values]
        self.assertEqual(kinds(methods[0]), ['string'] + [None] * 5)
        self.assertEqual(kinds(methods[1]), [None])
        bindings.scalar_members[('C', 'Status')] = None
        self.assertEqual(kinds(methods[0]), [None] * 6)
        del bindings.scalar_members[('C', 'Status')]
        bindings.incomplete_type_bases.add('C')
        self.assertEqual(kinds(methods[0]), [None] * 6)

    def test_concurrent_dictionary_tuple_key_requires_exact_scalar_component_types(self):
        from csharp_extension_binding import primitive_receiver
        raw = b"""using System.Collections.Concurrent;
        class C {
            void Run(ConcurrentDictionary<(string,string),string> map, string key, string site, int number, dynamic unknown) {
                map[(key,site)].Use();
                map[(key,number)].Use();
                map[(key,unknown)].Use();
                map[("a","b")].Use();
            }
        }"""
        codec, tree = parse_source(raw)
        method = next(n for n in tree.root_node.named_children if n.type == 'class_declaration').child_by_field_name('body').named_children[0]
        dictionary = 'System.Collections.Concurrent.ConcurrentDictionary' + chr(96) + '2'
        info = ('class', ('System.Object',), frozenset({'Item'}), None, {}, {}, (), (None, ()), {}, (1, 0))
        bindings = ReceiverBindings(['C'], external_types={dictionary: info})
        bindings.classes.add('C')
        aliases = bindings.aliases(tree, raw, codec)
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                values.append(node.child_by_field_name('function').child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        self.assertEqual([primitive_receiver(n, method, 'C', raw, codec, bindings, aliases) for n in values],
                         ['string', None, None, 'string'])

    def test_dictionary_indexer_scalar_member_requires_nominal_declaration_and_key(self):
        from csharp_extension_binding import primitive_receiver
        raw = b"""using System.Collections.Generic;
        class C {
            void Run(Dictionary<int,Item> map, Dictionary<string,Item> text, int key, string label, long wide, object unknown) {
                map[key].Name.Use();
                map[wide].Name.Use();
                map[label].Name.Use();
                map[unknown].Name.Use();
                text[label].Name.Use();
                text[key].Name.Use();
                map[key].Hidden.Use();
                map[key].WriteOnly.Use();
                map[key, key].Name.Use();
                map[ref key].Name.Use();
                var implicitMap = new Dictionary<int,Item>();
                implicitMap[key].Name.Use();
            }
        }"""
        codec, tree = parse_source(raw)
        declaration = next(n for n in tree.root_node.named_children if n.type == 'class_declaration')
        method = declaration.child_by_field_name('body').named_children[0]
        dictionary = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        info = ('class', ('System.Object',), frozenset({'Item'}), None, {}, {}, (), (None, ()), {}, (1, 0))
        bindings = ReceiverBindings(['C', 'Item'], external_types={dictionary: info})
        bindings.classes.update(('C', 'Item'))
        bindings.scalar_members.update({
            ('Item', 'Name'): ('string', False, True, True, False, False),
            ('Item', 'Hidden'): ('string', False, True, False, False, False),
            ('Item', 'WriteOnly'): ('string', False, False, True, False, False),
        })
        aliases = bindings.aliases(tree, raw, codec)
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                values.append(node.child_by_field_name('function').child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        def kinds():
            return [primitive_receiver(node, method, 'C', raw, codec, bindings, aliases) for node in values]
        self.assertEqual(kinds(), ['string', None, None, None, 'string'] + [None] * 6)
        bindings.external_types[dictionary] = info[:9]
        self.assertEqual(kinds(), [None] * 11)

    def test_source_collection_member_requires_nominal_collection_and_int_key(self):
        from csharp_extension_binding import primitive_receiver
        raw = b'''class Reader {
            void Run(Model model, int i, long wide, dynamic unknown) {
                model.Items[i].Money.Flag();
                model.Items[wide].Money.Flag();
                model.Items[unknown].Money.Flag();
                model.Map[i].Money.Flag();
                model.Custom[i].Money.Flag();
                model.Hidden[i].Money.Flag();
                model.Items[i].Hidden.Flag();
                model.Items[i].WriteOnly.Flag();
                model.Items[i, i].Money.Flag();
                model.Items[ref i].Money.Flag();
                model.Vector[i].Money.Flag();
                model.Items[i].Static.Flag();
            }
        }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        bindings = ReceiverBindings(['Reader', 'Model', 'Detail', 'Custom'])
        bindings.classes.update(['Reader', 'Model', 'Detail', 'Custom'])
        def member(value, static=False, readable=True, public=True):
            return value, static, readable, public, False, False
        bindings.scalar_members.update({
            ('Model', 'Items'): member('@external::System.Collections.Generic.List'+chr(96)+'1<global::Detail>'),
            ('Model', 'Map'): member('@external::System.Collections.Generic.Dictionary'+chr(96)+'2<#int,global::Detail>'),
            ('Model', 'Custom'): member('@global::Custom'),
            ('Model', 'Hidden'): member('@global::Detail[]', public=False),
            ('Model', 'Vector'): member('@global::Detail[]'),
            ('Detail', 'Money'): member('decimal'),
            ('Detail', 'Hidden'): member('decimal', public=False),
            ('Detail', 'WriteOnly'): member('decimal', readable=False),
            ('Detail', 'Static'): member('decimal', static=True),
        })
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                values.append(node.child_by_field_name('function').child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        kinds = [primitive_receiver(node, method, 'Reader', raw, codec, bindings) for node in values]
        self.assertEqual(kinds, ['decimal'] + [None] * 9 + ['decimal', None])

    def test_key_value_pair_tuple_getter_requires_nominal_scope_and_known_slot(self):
        from csharp_extension_binding import primitive_receiver

        raw = b"""using System.Collections.Generic;
        class C {
            void Run(KeyValuePair<(string,string),(int,int)> pair,
                     KeyValuePair<(string First,string Second),int> named,
                     KeyValuePair<(string,int?),int> unsupported, C fake) {
                pair.Key.Item2.Use();
                pair.Value.Item1.Use();
                var extracted = pair.Key;
                extracted.Item1.Use();
                pair.Missing.Item1.Use();
                pair.Key.Item3.Use();
                named.Key.Item1.Use();
                unsupported.Key.Item1.Use();
                fake.Key.Item1.Use();
            }
        }"""
        codec, tree = parse_source(raw)
        declaration = next(n for n in tree.root_node.named_children if n.type == 'class_declaration')
        method = declaration.child_by_field_name('body').named_children[0]
        name = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
        info = ('struct', ('System.ValueType',), frozenset({'Key', 'Value'}), '', {}, {}, (),
                (None, ()), {'Key': 0, 'Value': 1})
        bindings = ReceiverBindings(['C'], external_types={name: info})
        aliases = bindings.aliases(tree, raw, codec)
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                values.append(node.child_by_field_name('function').child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        def kinds():
            return [primitive_receiver(node, method, 'C', raw, codec, bindings, aliases) for node in values]
        self.assertEqual(kinds(), ['string', 'int', 'string'] + [None] * 5)
        bindings.external_types[name] = info[:-1] + ({'Value': 1},)
        self.assertEqual(kinds(), [None, 'int'] + [None] * 6)
        bindings.external_types[name] = info
        bindings.simple_type_names.add('KeyValuePair')
        self.assertEqual(kinds(), [None] * 8)

    def test_scalar_tuple_items_require_exact_unnamed_tuple_and_scope(self):
        from csharp_extension_binding import primitive_receiver
        raw = b"""class C {
            void Run((string,int) pair, (string First,int Second) named,
                     (string,int?) nullable, (string,(int,int)) nested,
                     (int,int,int,int,int,int,int,int) wide, C custom, string key) {
                pair.Item1.Use();
                pair.Item2.Use();
                pair.Item0.Use();
                pair.Item3.Use();
                named.Item1.Use();
                named.First.Use();
                nullable.Item1.Use();
                nested.Item1.Use();
                wide.Item1.Use();
                custom.Item1.Use();
                var pair2 = ("x", 1L, true, 2.5m);
                pair2.Item2.Use();
                pair2.Item4.Use();
                var namedLiteral = (First: "x", Second: 2);
                namedLiteral.Item1.Use();
                var inferredName = (key, 1);
                inferredName.Item1.Use();
                var nullLiteral = ("x", null);
                nullLiteral.Item1.Use();
                var utf8 = ("x"u8, 1);
                utf8.Item2.Use();
                var unsupported = (1u, "x");
                unsupported.Item2.Use();
                before.Item2.Use();
                var before = ("x", 1);
                {
                    (object,bool) scoped = (null, true);
                    scoped.Item1.Use();
                    scoped.Item2.Use();
                }
                scoped.Item2.Use();
                Call(pair => pair.Item1.Use());
            }
        }"""
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        pending, values = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if function.type == 'member_access_expression':
                    values.append(function.child_by_field_name('expression'))
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['C'])
        kinds = [primitive_receiver(node, method, 'C', raw, codec, bindings) for node in values]
        self.assertEqual(kinds, ['string', 'int'] + [None] * 8 + ['long', 'decimal'] +
                         [None] * 6 + ['object', 'bool', None, None])
        bindings.global_var_alias = True
        self.assertIsNone(primitive_receiver(values[10], method, 'C', raw, codec, bindings))

    def test_contextual_scalar_arguments_and_strict_applicability(self):
        from csharp_extension_binding import contextual_scalar_arguments, ExtensionBindings
        raw = b'''class C {
            void Run(int fallback, string key, long wide, object unknown) {
                Call(row => {
                    row[key].Use(1);
                    row[key].Use(fallback);
                    row[key].Use(key);
                    int local = 0;
                    row[key].Use(local);
                    row[key].Use((long)0);
                    row[key].Use(null);
                    row[key].Use(unknown);
                    row[key].Use(wide);
                    row[key].Use(row);
                    row[key].Use(fallback: 1);
                    row[key].Use(ref fallback);
                    row[key].Use(key + "x");
                    row[key].Use("x"u8);
                    var implicitLocal = 1;
                    row[key].Use(implicitLocal);
                });
            }
        }'''
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        pending, calls = [method], []
        while pending:
            node = pending.pop()
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if function.type == 'member_access_expression':
                    calls.append(node)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['C'])
        values = [contextual_scalar_arguments(node, method, 'C', raw, codec, bindings, {}) for node in calls]
        self.assertEqual(values, [['int'], ['int'], ['string'], ['int'], ['long'], ['null']] + [None] * 5 + [['string']] + [None] * 2)
        raw = b'namespace E { static class Ext { public static int Use(this object value, string text) => 0; } }'
        codec, tree = parse_source(raw)
        pending = [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                break
            pending.extend(node.named_children)
        extensions = ExtensionBindings()
        location = ('E.Ext', 'example.cs', 1, 1)
        extensions.add_method('E.Ext', 'Use', location, node, raw, codec, bindings, {})
        self.assertEqual(extensions.resolve('Use', 'object', 1, {'E'}, ['string'], bindings=bindings,
                                            require_applicable=True), location)
        self.assertIsNone(extensions.resolve('Use', 'object', 1, {'E'}, ['int'], bindings=bindings,
                                             require_applicable=True))
        self.assertIsNone(extensions.resolve('Use', 'object', 1, {'E'}, None, bindings=bindings,
                                             require_applicable=True))

    def test_numeric_literal_types_remain_conservative(self):
        from csharp_scalar_binding import numeric_literal_type
        self.assertEqual(numeric_literal_type('integer_literal', '0x7fffffff'), 'int')
        self.assertEqual(numeric_literal_type('integer_literal', '2147483648L'), 'long')
        self.assertEqual(numeric_literal_type('real_literal', '1.25m'), 'decimal')
        self.assertIsNone(numeric_literal_type('integer_literal', '2147483648'))
        self.assertIsNone(numeric_literal_type('integer_literal', '1u'))
        self.assertIsNone(numeric_literal_type('integer_literal', '9223372036854775808L'))

    def test_leading_argument_exclusion_requires_known_class_hierarchy(self):
        bindings = ReceiverBindings(['N.Connection'])
        bindings.classes.add('N.Connection')
        connection = '@global::N.Connection'
        self.assertTrue(incompatible_leading_argument(['string'], connection, bindings))
        self.assertFalse(incompatible_leading_argument(ScalarArguments(['string'], ['sql']), connection, bindings))
        bindings.user_conversions.add('N.Connection')
        self.assertFalse(incompatible_leading_argument(['string'], connection, bindings))

    def test_explicit_generic_identity_requires_complete_signatures_and_constraints(self):
        from csharp_scalar_binding import exact_explicit_generic_identity_winner
        bindings = ReceiverBindings(['N.Item', 'N.Filter'])
        bindings.kinds.update({'N.Item': 'class', 'N.Filter': 'class'})
        actual = ScalarArguments(['@global::N.Filter'], [None], ['@global::N.Item'])
        constraint = [(0, 'class', False)]
        exact = ScalarSignature(['@global::N.Filter'], ['param'], [False], 1, constraints=constraint)
        expression = ScalarSignature(['@external::System.Linq.Expressions.Expression`1<external::System.Func`2<#~0,#bool>>'],
                                     ['predicate'], [False], 1, constraints=constraint)
        object_optional = ScalarSignature(['object', 'string'], ['value', 'name'], [True, True], 1, constraints=constraint)
        self.assertEqual(exact_explicit_generic_identity_winner(actual, [0, 1, 2],
                         {0: exact, 1: expression, 2: object_optional}, bindings), 0)
        self.assertIsNone(exact_explicit_generic_identity_winner(actual, [0, 1], {0: exact, 1: None}, bindings))
        self.assertIsNone(exact_explicit_generic_identity_winner(actual, [0, 1], {0: exact, 1: exact}, bindings))
        invalid = ScalarArguments(['@global::N.Filter'], [None], ['int'])
        self.assertIsNone(exact_explicit_generic_identity_winner(invalid, [0], {0: exact}, bindings))

    def test_reference_constraint_requires_verified_reference_type(self):
        bindings = ReceiverBindings(['N.Child', 'N.Value', 'N.Interface'])
        bindings.kinds.update({'N.Child': 'class', 'N.Value': 'struct', 'N.Interface': 'interface'})
        signature = ScalarSignature(['~0'], ['value'], [False], 1, constraints=[(0, 'class', False)])
        for actual in ('string', 'object', '@global::N.Child', '@global::N.Interface', '@global::N.Value[]'):
            self.assertTrue(constraints_satisfied(signature, {0: actual}, bindings), actual)
        for actual in ('int', 'null', '@global::N.Value', '@global::N.Unknown', '@external::Unknown'):
            self.assertFalse(constraints_satisfied(signature, {0: actual}, bindings), actual)

    def test_struct_constraint_requires_verified_nonnullable_value(self):
        bindings = ReceiverBindings(['N.Value', 'N.Ref', 'N.Choice'],
            external_types={'Lib.Value': ('struct', (), frozenset(), ''),
                            'Lib.Ref': ('class', (), frozenset(), ''),
                            'System.Nullable`1': ('struct', (), frozenset(), '')})
        bindings.kinds.update({'N.Value': 'struct', 'N.Ref': 'class', 'N.Choice': 'enum'})
        signature = ScalarSignature(['~0'], ['value'], [False], 1, constraints=[(0, 'struct', False)])
        for actual in ('int', 'bool', 'decimal', '@global::N.Value', '@global::N.Choice', '@external::Lib.Value'):
            self.assertTrue(constraints_satisfied(signature, {0: actual}, bindings), actual)
        for actual in ('string', 'object', 'null', 'int?', '@global::N.Ref', '@global::N.Value[]',
                       '@global::N.Unknown', '@external::Lib.Ref', '@external::Lib.Value[]',
                       '@external::System.Nullable`1<#int>', '@external::System.Nullable`1', '@external::Unknown', '!T'):
            self.assertFalse(constraints_satisfied(signature, {0: actual}, bindings), actual)

    def test_constructor_constraint_requires_public_concrete_source_type(self):
        bindings = ReceiverBindings(['N.Child'])
        signature = ScalarSignature(['~0'], ['value'], [False], 1, constraints=[(0, None, True)])
        inferred = {0: '@global::N.Child'}
        self.assertFalse(constraints_satisfied(signature, inferred, bindings))
        bindings.public_default_constructors.add('N.Child')
        self.assertTrue(constraints_satisfied(signature, inferred, bindings))
        bindings.abstract_types.add('N.Child')
        self.assertFalse(constraints_satisfied(signature, inferred, bindings))

    def test_call_arguments_require_unique_source_return(self):
        raw = b'''class Case {
            int Count() => 1;
            int Ambiguous(int value) => value;
            string Ambiguous(string value) => value;
            void Run() { Pick(Count()); Pick(this.Count()); Pick(Ambiguous(1)); }
        }'''
        codec, tree = parse_source(raw)
        methods, calls, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        bindings = ReceiverBindings(['Case'])
        bindings.add_method_return('Case', 'Count', ('Case', '#int'), False, True, (0, 0))
        bindings.add_method_return('Case', 'Ambiguous', ('Case', '#int'), False, True, (1, 1))
        bindings.add_method_return('Case', 'Ambiguous', ('Case', '#string'), False, True, (1, 1))
        arguments = [scalar_arguments(call, methods[-1], raw, codec, bindings, 'Case')
                     for call in calls if raw[call.start_byte:call.end_byte].startswith(b'Pick(')]
        self.assertEqual(arguments, [['int'], ['int'], None])

    def test_external_generic_inference_requires_exact_class(self):
        formal = '@external::System.Collections.Generic.List`1<#~0>'
        actual = '@external::System.Collections.Generic.List`1<#int>'
        inferred = {}
        self.assertTrue(infer_external_arguments(formal, actual, inferred))
        self.assertEqual(inferred, {0: 'int'})
        self.assertEqual(substitute_external_parameter(formal, inferred), actual)
        self.assertFalse(infer_external_arguments(formal, 'string', {}))
        self.assertIsNone(infer_external_arguments(formal, '@external::Other`1<#int>', {}))
        self.assertIsNone(infer_external_arguments(formal, actual, {0: 'string'}))

    def test_object_cannot_convert_to_external_class(self):
        collection = '@external::System.Collections.Generic.List`1<#object>'
        signatures = {
            0: ScalarSignature(['object', 'string', 'bool'], ['value', 'name', 'child'], [True] * 3),
            1: ScalarSignature([collection] * 3, ['first', 'second', 'third'], [True] * 3),
        }
        bindings = ReceiverBindings([])
        self.assertEqual(select_overload(['object', 'string'], [0, 1], signatures,
                                         require_scalar=True, bindings=bindings), 0)
        self.assertIsNone(select_overload(['string', 'string'], [0, 1], signatures,
                                          require_scalar=True, bindings=bindings))

    def test_inapplicable_overload_does_not_block_external_params(self):
        connection = '@global::D_Connection'
        parameter = '@external::System.Data.SqlClient.SqlParameter'
        signatures = {
            0: ScalarSignature([connection, 'string', parameter + '[]'], ['connection', 'sql', 'parameters'],
                               [False, False, True], params=True),
            1: ScalarSignature(['string', parameter + '[]'], ['sql', 'parameters'], [False, True], params=True),
        }
        bindings = ReceiverBindings(['D_Connection'])
        self.assertEqual(select_overload(['string', parameter, parameter], [0, 1], signatures,
                                         require_scalar=True, bindings=bindings), 1)
        self.assertEqual(select_overload([connection, 'string', parameter], [0, 1], signatures,
                                         require_scalar=True, bindings=bindings), 0)
        self.assertIsNone(select_overload(['string', '@external::Unknown'], [0, 1], signatures,
                                          require_scalar=True, bindings=bindings))

    def test_numeric_literals_are_conservative(self):
        raw = b'''class A {
            void F(long x) {} void F(float x) {}
            void Run(int value) {
                this.F(-1); this.F(+2); this.F(0xFF); this.F(0b1010);
                this.F(0x100000000L); this.F(-1.0f); this.F(+2.0m);
                this.F(0xFFFFFFFF); this.F(-2147483648); this.F(-value); this.F(~1);
            }
        }'''
        codec, tree = parse_source(raw)
        methods, calls, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        self.assertEqual([scalar_arguments(c, methods[-1], raw, codec) for c in calls],
                         [['int'], ['int'], ['int'], ['int'], ['long'], ['float'], ['decimal'],
                          None, None, None, None])

    def test_explicit_locals_follow_block_scope(self):
        raw = b'''class A {
            void F(long x) {} void F(float x) {}
            void Run(int parameter) {
                int outer = 1;
                { float inner = 1f; this.F(inner); this.F(outer); }
                { int inner = 1; this.F(inner); }
                var inferred = 1; this.F(inferred); this.F(parameter);
            }
        }'''
        codec, tree = parse_source(raw)
        methods, calls, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        self.assertEqual([scalar_arguments(c, methods[-1], raw, codec) for c in calls],
                         [['float'], ['int'], ['int'], None, ['int']])

    def test_signatures_and_arguments(self):
        raw = b'''class A {
            void F(long x) {} void F(float x) {}
            void Generic<T>(T x) {} static void Static(int x) {}
            void Optional(int x = 1) {} void Ref(ref int x) {}
            void Run(int parameter) { this.F(1); this.F((float)parameter); this.F(x: 1); }
        }'''
        codec, tree = parse_source(raw)
        methods, calls, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        signatures = [scalar_signature(m, raw, codec) for m in methods]
        self.assertEqual(signatures[:6], [['long'], ['float'], None, None, ['int'], ['int']])
        arguments = [scalar_arguments(c, methods[-1], raw, codec) for c in calls]
        self.assertEqual(arguments, [['int'], ['float'], ['int']])
        self.assertEqual(arguments[2].names, ['x'])
        self.assertEqual(select_overload(arguments[0], [0, 1], {0: signatures[0], 1: signatures[1]}), 0)
        self.assertEqual(select_overload(arguments[1], [0, 1], {0: signatures[0], 1: signatures[1]}), 1)
        self.assertEqual(select_overload(arguments[2], [0, 1], {0: signatures[0], 1: signatures[1]}), 0)

    def test_string_expressions_are_conservative(self):
        raw = b'''class A {
            void F(string x) {}
            void Run(int n, object value, dynamic unknown, A custom) {
                F($"value {n}"); F(@"text" + n); F(n + "text");
                F(n + 1); F("text" + value); F($"value {n}" + "!");
                F("text" + unknown); F("text" + custom);
            }
        }'''
        codec, tree = parse_source(raw)
        methods, calls, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        self.assertEqual([scalar_arguments(call, methods[-1], raw, codec) for call in calls],
                         [['string'], ['string'], ['string'], None, ['string'], ['string'], None, None])

    def test_ambiguous_or_unsupported_groups_are_skipped(self):
        self.assertIsNone(select_overload(['int'], [0, 1], {0: ['float'], 1: ['decimal']}))
        self.assertIsNone(select_overload(['int'], [0, 1], {0: ['int'], 1: None}))
        self.assertIsNone(select_overload(['int'], [], {}))
