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
                            ('Example.Thing local = item; local.Read(1);', 0x06000002)):
            with self.subTest(body=body):
                self.assertEqual(bind(body)['MetadataToken'], token)
        for body in ('item.Read(1L);', 'item.Read(arg: 1);', 'item.Read(ref n);',
                     'item.Read<int>(1);', 'item?.Read();', 'Example.Thing.Read();',
                     'var local = item; local.Read(1);', 'System.Action f = () => item.Read();'):
            with self.subTest(body=body):
                self.assertIsNone(bind(body))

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
