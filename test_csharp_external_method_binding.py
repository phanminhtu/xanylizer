"""Exact opt-in CLI scalar method attribution and fail-closed overloads."""
from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest

from csharp_external_catalog import external_member_catalog
from csharp_external_method_binding import bind_external_invocation, bind_external_scalar_method
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source
from test_csharp_external_catalog import fixture


class CatalogView:
    def __init__(self, value):
        self.value = value

    def members(self, owner, name):
        return tuple(row for row in self.value['Members']
                     if row['MetadataOwner'] == owner and row['MetadataName'] == name)


class ExternalMethodBindingTests(unittest.TestCase):
    def make_catalog(self, data=None, path=None, requests=None):
        with tempfile.TemporaryDirectory() as directory:
            if path is None:
                path = Path(directory) / 'Tiny.dll'
                path.write_bytes(data if data is not None else fixture())
            return CatalogView(external_member_catalog([{'FullPath': str(path.resolve())}],
                               Path(directory) / 'Fixture.csproj',
                               requests or {'Example.Thing': ['Read', 'Size']}))

    def test_fixed_direct_identity(self):
        catalog = self.make_catalog()
        rows = catalog.members('Example.Thing', 'Read')
        self.assertTrue(all(row['RequiredParameters'] is True for row in rows))
        for args, token in (([], 0x06000001), (['System.Int32'], 0x06000002)):
            self.assertEqual(bind_external_scalar_method(catalog, 'Example.Thing', 'Read', args)
                             ['MetadataToken'], token)

    def test_unsupported_or_nonidentity(self):
        catalog = self.make_catalog()
        for args in (None, ['System.Int64'], ['System.Int32', 'System.Int32'], ['null'], ['dynamic']):
            self.assertIsNone(bind_external_scalar_method(catalog, 'Example.Thing', 'Read', args))
        self.assertIsNone(bind_external_scalar_method(catalog, 'Example.Thing', 'Size', []))
        self.assertIsNone(bind_external_scalar_method(catalog, 'Example.Derived', 'Read', []))
        unknown = self.make_catalog(data=fixture(unknown=True))
        self.assertIsNone(bind_external_scalar_method(unknown, 'Example.Thing', 'Read', []))

    def test_ambiguous_or_unproven_group(self):
        catalog = self.make_catalog()
        original = catalog.value
        for key, value in (('RequiredParameters', False), ('RequiredParameters', None),
                           ('Attribution', 'candidate'), ('Kind', 'Property')):
            catalog.value = deepcopy(original)
            catalog.value['Members'][1][key] = value
            self.assertIsNone(bind_external_scalar_method(catalog, 'Example.Thing', 'Read', []))
        catalog.value = deepcopy(original)
        catalog.value['Members'].append(deepcopy(catalog.value['Members'][0]))
        catalog.value['Members'][-1]['IsStatic'] = True
        self.assertIsNone(bind_external_scalar_method(catalog, 'Example.Thing', 'Read', []))
        catalog.value = deepcopy(original)
        catalog.value['Members'][0]['IsStatic'] = True
        self.assertIsNone(bind_external_scalar_method(catalog, 'Example.Thing', 'Read', []))

    def test_real_metadata_optional_and_private_overload_guards(self):
        for data in (fixture(optional=True), fixture(private_overload=True)):
            catalog = self.make_catalog(data=data)
            self.assertTrue(catalog.members('Example.Thing', 'Read'))
            self.assertIsNone(bind_external_scalar_method(catalog, 'Example.Thing', 'Read', []))

    def test_ast_explicit_lexical_receiver_and_arguments(self):
        catalog = self.make_catalog()
        def bind(body, params='Example.Thing item, int n'):
            raw = f'class Owner {{ void Run({params}) {{ {body} }} }}'.encode()
            codec, tree = parse_source(raw)
            bindings = ReceiverBindings(['Owner'], external_types={
                'Example.Thing': ('class', (), frozenset({'Read'})),
                'System.Int32': ('struct', (), frozenset()),
            })
            aliases = bindings.aliases(tree, raw, codec)
            pending, method, call = [tree.root_node], None, None
            while pending:
                node = pending.pop()
                if node.type == 'method_declaration':
                    method = node
                if node.type == 'invocation_expression':
                    function = node.child_by_field_name('function')
                    if function and b'Read' in raw[function.start_byte:function.end_byte]:
                        call = node
                pending.extend(node.named_children)
            return bind_external_invocation(call, method, 'Owner', raw, codec, bindings, aliases, catalog)
        for body, token in (('item.Read();', 0x06000001), ('item.Read(1);', 0x06000002),
                            ('item.Read(n);', 0x06000002),
                            ('Example.Thing local = item; local.Read(1);', 0x06000002),
                            ('var local = item; local.Read(1);', 0x06000002)):
            with self.subTest(body=body):
                self.assertEqual(bind(body)['MetadataToken'], token)
        for body in ('item.Read(1L);', 'item.Read(arg: 1);', 'item.Read(ref n);',
                     'item.Read<int>(1);', 'item?.Read();', 'Example.Thing.Read();',
                     'var local = item; local = item; local.Read(1);', 'System.Action f = () => item.Read();'):
            with self.subTest(body=body):
                self.assertIsNone(bind(body))

    def test_static_group_and_qualifier_guards(self):
        catalog = self.make_catalog(data=fixture(static=True))
        self.assertIsNone(bind_external_scalar_method(catalog, 'Example.Thing', 'Read', []))
        self.assertEqual(bind_external_scalar_method(catalog, 'Example.Thing', 'Read', [], static=True)
                         ['MetadataToken'], 0x06000001)
        def bind(body, params='', prefix='using Example;'):
            raw = f'{prefix} class Owner {{ void Run({params}) {{ {body} }} }}'.encode()
            codec, tree = parse_source(raw)
            obj = ('class', (), frozenset()) + (None,) * 12 + (frozenset(),)
            bindings = ReceiverBindings(['Owner'], external_types={
                'Example.Thing': ('class', (), frozenset({'Read'})),
                'System.Int32': ('struct', (), frozenset()),
                'System.Object': obj,
            })
            bindings.classes.add('Owner')
            aliases = bindings.aliases(tree, raw, codec)
            pending, method, call = [tree.root_node], None, None
            while pending:
                node = pending.pop()
                if node.type == 'method_declaration':
                    method = node
                if node.type == 'invocation_expression':
                    function = node.child_by_field_name('function')
                    if function and b'Read' in raw[function.start_byte:function.end_byte]:
                        call = node
                pending.extend(node.named_children)
            return bind_external_invocation(call, method, 'Owner', raw, codec, bindings, aliases, catalog)
        self.assertEqual(bind('global::Example.Thing.Read(1);')['MetadataToken'], 0x06000002)
        self.assertEqual(bind('Thing.Read(1);')['MetadataToken'], 0x06000002)
        for body, params, prefix in (
            ('Thing.Read(1);', 'Example.Thing Thing', 'using Example;'),
            ('Thing.Read(1);', '', 'using Thing = Example.Thing;'),
            ('Thing.Read(1);', '', 'using Example; using static Example.Thing;'),
            ('var Thing = new object(); Thing.Read(1);', '', 'using Example;'),
            ('global::Example.Thing.Read(1L);', '', ''),
            ('global::Example.Thing.Read(arg: 1);', '', ''),
            ('Example.Thing.Read(1);', '', ''),
        ):
            with self.subTest(body=body, params=params, prefix=prefix):
                self.assertIsNone(bind(body, params, prefix))

    def test_same_owner_nominal_static_signature(self):
        from csharp_external_usage import validate_catalog
        catalog = self.make_catalog(data=fixture(static=True, self_nominal=True))
        rows = catalog.members('Example.Thing', 'Read')
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row['SelfTypeToken'] == 0x02000002 and row['SelfTypeKind'] == 'struct' and
                            row['ReturnType'] == 'Example.Thing' for row in rows))
        self.assertEqual(rows[1]['ParameterTypes'], ['Example.Thing'])
        validate_catalog(catalog.value)
        self.assertEqual(bind_external_scalar_method(catalog, 'Example.Thing', 'Read', [], static=True),
                         rows[0])
        self.assertIsNone(bind_external_scalar_method(catalog, 'Example.Thing', 'Read', ['Example.Thing'], static=True))
        self.assertIsNone(bind_external_scalar_method(catalog, 'Example.Thing', 'Read', [], static=False))
        for bad in (fixture(static=True, self_nominal=True, wrong_self_ref=True),
                    fixture(static=False, self_nominal=True)):
            self.assertFalse(self.make_catalog(data=bad).members('Example.Thing', 'Read'))
        for key, value in (('SelfTypeToken', 0x06000001), ('SelfTypeKind', 'enum'),
                           ('ReturnType', 'Example.Other'), ('IsStatic', False)):
            tampered = deepcopy(catalog.value)
            tampered['Members'][0][key] = value
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    validate_catalog(tampered)

    def test_instance_self_formal_only_retained_as_competitor(self):
        from csharp_external_usage import validate_catalog
        catalog = self.make_catalog(data=fixture(self_nominal=True, self_formal_only=True))
        rows = catalog.members('Example.Thing', 'Read')
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]['SelfTypeToken'], 0x02000002)
        self.assertEqual(rows[1]['ReturnType'], 'System.Void')
        self.assertEqual(rows[1]['ParameterTypes'], ['Example.Thing'])
        validate_catalog(catalog.value)
        self.assertEqual(bind_external_scalar_method(catalog,'Example.Thing','Read',[]),rows[0])
        self.assertIsNone(bind_external_scalar_method(catalog,'Example.Thing','Read',['Example.Thing']))
        self.assertFalse(self.make_catalog(data=fixture(self_nominal=True,self_formal_only=True,
                                                        wrong_self_ref=True)).members('Example.Thing','Read'))
        invalid=deepcopy(catalog.value)
        invalid['Members'][1]['ReturnType']='Example.Thing'
        with self.assertRaises(ValueError):
            validate_catalog(invalid)

    def test_exact_integral_literal_cast_chain(self):
        from csharp_external_method_binding import explicit_integral_cast_literal
        def prove(expression):
            raw=('class C { void F(){ Call('+expression+'); } }').encode()
            codec,tree=parse_source(raw)
            pending=[tree.root_node]
            while pending:
                node=pending.pop()
                if node.type=='argument':
                    n=node.named_children[0]
                    while n.type=='parenthesized_expression':
                        n=n.named_children[0]
                    return explicit_integral_cast_literal(n,raw,codec)
                pending.extend(node.named_children)
        for value,kind in (('((int)(((byte)(139))))','int'),('(long)(ushort)65535','long'),
                           ('(int)(byte)0xFF','int'),('(uint)2147483647L','uint')):
            with self.subTest(value=value):
                self.assertEqual(prove(value),kind)
        for value in ('(int)(byte)256','(int)(sbyte)128','(int)variable','(int)(Other)2','(int)Call()',
                      'unchecked((byte)300)','(int)3.5','(int)(byte)-1'):
            with self.subTest(value=value):
                self.assertIsNone(prove(value))

    def test_real_qualified_designer_shape_when_supplied(self):
        drawing=os.environ.get('XANY_CATALOG_NET48_DRAWING')
        if not drawing:
            self.skipTest('Requires actual .NET Framework references')
        import json,subprocess
        from csharp_external_usage import collector_from_evidence
        from csharp_syntax_index import build_index
        drawing=Path(drawing).resolve()
        refs=[drawing,drawing.parent/'mscorlib.dll',drawing.parent/'System.dll',
              drawing.parent/'System.Windows.Forms.dll',drawing.parent/'Facades/netstandard.dll']
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory).resolve()
            project=root/'Fixture.csproj'; project.write_text('<Project/>')
            source='''using System.Windows.Forms;
namespace Sample {
public class Parent : Form {}
public class C : Parent {
 public void Init(){this.BackColor=System.Drawing.Color.FromArgb(((int)(((byte)(139)))),(int)(byte)220,(int)(byte)92);}
 public int Shadow(LocalSystem System)=>System.Drawing.Color.FromArgb((int)(byte)1,2,3);
}
public class LocalSystem { public LocalDrawing Drawing=new LocalDrawing(); }
public class LocalDrawing { public LocalColor Color=new LocalColor(); }
public class LocalColor { public int FromArgb(int a,int b,int c)=>0; }
}
namespace Shadow.System.Drawing { public static class Color { public static int FromArgb(int a,int b,int c)=>0; } }
namespace Shadow { public class C { public int Run()=>System.Drawing.Color.FromArgb((int)(byte)1,2,3); } }
'''
            (root/'Case.cs').write_text(source)
            (root/'.gitignore').write_text('analysis-out/\n')
            for args in (['init','-q'],['add','.'],['-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture']):
                subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)
            out=root/'analysis-out'; out.mkdir()
            evidence=out/'msbuild.json'
            evidence.write_text(json.dumps({'Properties':{'MSBuildProjectFullPath':str(project),'DefineConstants':''},
                'Items':{'Compile':[{'Identity':'Case.cs'}],'ReferencePath':[{'Identity':str(ref)} for ref in refs]}}))
            for mode in (False,True):
                collector=collector_from_evidence(project,evidence,{'System.Drawing.Color':['FromArgb']},
                                                   resolve_forwarders=True,qualifier_ancestry=mode)
                sidecar=build_index(project,evidence,external_usage=collector)
                self.assertEqual(len(sidecar['Positions']),1 if mode else 0)
                if mode:
                    row=sidecar['Positions'][0]
                    self.assertEqual(row['Line'],5)
                    self.assertEqual(sidecar['Targets'][row['TargetId']]['ParameterTypes'],['System.Int32']*3)

    def test_real_color_when_supplied(self):
        drawing = os.environ.get('XANY_CATALOG_NET48_DRAWING')
        if not drawing:
            self.skipTest('Requires actual .NET Framework System.Drawing reference')
        drawing = Path(drawing).resolve()
        refs = [{'FullPath': str(p)} for p in (drawing, drawing.parent/'mscorlib.dll',
                                             drawing.parent/'Facades/netstandard.dll')]
        catalog = CatalogView(external_member_catalog(refs, Path('Fixture.csproj'),
                      {'System.Drawing.Color': ['FromArgb']}, resolve_forwarders=True))
        rows = catalog.members('System.Drawing.Color', 'FromArgb')
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(row['SelfTypeKind'] == 'struct' and row['ReturnType'] == 'System.Drawing.Color'
                            for row in rows))
        self.assertTrue(any(row['ParameterTypes'] == ['System.Int32', 'System.Drawing.Color'] for row in rows))
        for count in (1, 3, 4):
            self.assertIsNotNone(bind_external_scalar_method(catalog, 'System.Drawing.Color', 'FromArgb',
                                                            ['System.Int32'] * count, static=True))
        self.assertIsNone(bind_external_scalar_method(catalog, 'System.Drawing.Color', 'FromArgb',
                                                    ['System.Int32', 'System.Drawing.Color'], static=True))

    def test_real_reference_when_supplied(self):
        for variable in ('XANY_CATALOG_NET9_REFERENCE', 'XANY_CATALOG_NET48_REFERENCE'):
            reference = os.environ.get(variable)
            if not reference:
                continue
            with self.subTest(reference=reference):
                catalog = self.make_catalog(path=Path(reference), requests={
                    'System.String': ['Substring', 'StartsWith', 'ToUpperInvariant'],
                    'System.IO.Stream': ['ReadByte', 'SetLength', 'Seek']})
                for owner, name, args, doc in (
                    ('System.String', 'Substring', ['System.Int32'], 'M:System.String.Substring(System.Int32)'),
                    ('System.String', 'Substring', ['System.Int32', 'System.Int32'], 'M:System.String.Substring(System.Int32,System.Int32)'),
                    ('System.String', 'ToUpperInvariant', [], 'M:System.String.ToUpperInvariant'),
                    ('System.IO.Stream', 'ReadByte', [], 'M:System.IO.Stream.ReadByte'),
                    ('System.IO.Stream', 'SetLength', ['System.Int64'], 'M:System.IO.Stream.SetLength(System.Int64)'),
                ):
                    self.assertEqual(bind_external_scalar_method(catalog, owner, name, args)['DocumentationId'], doc)
                self.assertIsNone(bind_external_scalar_method(catalog, 'System.String', 'StartsWith', ['System.String']))
                self.assertIsNone(bind_external_scalar_method(catalog, 'System.IO.Stream', 'Seek', ['System.Int64', 'System.Int32']))


if __name__ == '__main__':
    unittest.main()
