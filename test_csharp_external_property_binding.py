import copy
import json
import os
from pathlib import Path
import tempfile
import unittest

from csharp_assembly_types import reference_types
from csharp_external_catalog import external_member_catalog
from csharp_external_property_binding import bind_external_property
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source
from test_csharp_external_catalog import fixture


class Catalog:
    def __init__(self, payload):
        self.rows = payload['Members']

    def members(self, owner, name, kind=None):
        return tuple(row for row in self.rows if row['MetadataOwner'] == owner and
                     row['MetadataName'] == name and (kind is None or row['Kind'] == kind))


def collect(raw, external_types, catalog, source_types=('Sample.C',), fields=None):
    codec, tree = parse_source(raw)
    bindings = ReceiverBindings(source_types, external_types=external_types)
    bindings.classes.update(source_types)
    bindings.scalar_members.update(fields or {})
    aliases = bindings.aliases(tree, raw, codec)
    result, pending = [], [tree.root_node]
    while pending:
        node = pending.pop()
        if node.type == 'member_access_expression':
            method = node.parent
            while method and method.type not in ('method_declaration', 'constructor_declaration',
                                                'property_declaration', 'indexer_declaration'):
                method = method.parent
            if method:
                match = bind_external_property(node, method, 'Sample.C', raw, codec, bindings, aliases, catalog)
                if match:
                    row, operation = match
                    name = node.child_by_field_name('name')
                    result.append((name.start_point[0] + 1, name.start_point[1] + 1, row, operation))
        pending.extend(reversed(node.named_children))
    return result


class ExternalPropertyTests(unittest.TestCase):
    def metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root/'Tiny.dll'
            path.write_bytes(fixture())
            items = [{'FullPath': str(path)}]
            types, _ = reference_types(items, root/'Fixture.csproj', {'Read', 'Size'})
            catalog = external_member_catalog(items, root/'Fixture.csproj', {'Example.Thing': ['Read', 'Size']})
            return types, catalog

    def test_exact_explicit_parameter_and_local_reads(self):
        types, catalog = self.metadata()
        raw = b'''namespace Sample { class C {
            void Run(Example.Thing thing) {
                _ = thing.Size;
                Example.Thing local = thing;
                _ = local.Size;
            }
        } }'''
        rows = collect(raw, types, Catalog(catalog))
        self.assertEqual([(line, row['MetadataToken'], op) for line, _, row, op in rows],
                         [(3, 0x17000001, 'Read'), (5, 0x17000001, 'Read')])

    def test_direct_source_field_and_local_shadow(self):
        types, catalog = self.metadata()
        raw = b'''namespace Sample { class C {
            Example.Thing field;
            void Run() {
                _ = field.Size; _ = this.field.Size;
            }
            void Shadow() { var field = new Example.Thing(); _ = field.Size; }
            int Size { get { return field.Size; } }
        } }'''
        fields = {('Sample.C', 'field'): ('@external::Example.Thing', False, True, False, False, False)}
        rows = collect(raw, types, Catalog(catalog), fields=fields)
        self.assertEqual([(line, op) for line, _, row, op in rows], [(4, 'Read'), (4, 'Read'), (6, 'Read'), (7, 'Read')])

    def test_abstains_cast_dynamic_namedof_ref_and_readonly_write(self):
        types, catalog = self.metadata()
        raw = b'''namespace Sample { class C {
            void Use(ref int n) {}
            void Run(Example.Thing thing, dynamic unknown) {
                var guessed = GetThing(); _ = guessed.Size;
                _ = ((Example.Thing)unknown).Size;
                _ = unknown.Size;
                _ = nameof(thing.Size);
                Use(ref thing.Size);
                thing.Size = 1; thing.Size += 1; thing.Size++;
                _ = thing.Read(1);
                System.Action callback = () => { _ = thing.Size; };
            }
        } }'''
        self.assertFalse(collect(raw, types, Catalog(catalog)))

    def test_var_creation_and_one_exact_alias(self):
        types, catalog = self.metadata()
        raw = b"""namespace Sample { class C {
            Example.Thing field;
            void Run(Example.Thing thing) {
                var constructed = new Example.Thing(); _ = constructed.Size;
                var alias = thing; _ = alias.Size;
                var fromField = this.field; _ = fromField.Size;
                var chain = alias; _ = chain.Size;
                var changed = thing; changed = thing; _ = changed.Size;
                var cast = (Example.Thing)thing; _ = cast.Size;
                var opaque = GetThing(); _ = opaque.Size;
                var later = thing; _ = later.Size; Mutate(ref later);
                { var shadow = thing; _ = shadow.Size; }
                { var shadow = thing; _ = shadow.Size; }
            }
        } }"""
        fields = {('Sample.C', 'field'): ('@external::Example.Thing', False, True, False, False, False)}
        rows = collect(raw, types, Catalog(catalog), fields=fields)
        self.assertEqual([line for line, _, _, _ in rows], [4, 5, 6])

    def test_var_type_name_or_alias_collision(self):
        types, catalog = self.metadata()
        raw = b"""namespace Sample { class C { void Run() {
            var constructed = new Example.Thing(); _ = constructed.Size;
        } } }"""
        self.assertFalse(collect(raw, types, Catalog(catalog), source_types=('Sample.C','Sample.var')))
        raw = b"""using var = Example.Thing; namespace Sample { class C { void Run() {
            var constructed = new Example.Thing(); _ = constructed.Size;
        } } }"""
        self.assertFalse(collect(raw, types, Catalog(catalog)))

    def test_exact_ordinary_declaration_pattern_receiver(self):
        types,catalog=self.metadata()
        raw=b"""namespace Sample { class C {
            void Run(object value) {
                if (value is Example.Thing first && first.Size>0) { _=first.Size; }
                if (value==null || !(value is Example.Thing last)) return;
                _=last.Size;
                System.Action callback=()=>{ _=last.Size; };
            }
            void Negative(object value) {
                if (!(value is Example.Thing hidden)) { _=hidden.Size; }
                if (value is Example.Thing maybe || true) { _=maybe.Size; }
            }
        } }"""
        rows=collect(raw,types,Catalog(catalog))
        self.assertEqual([(line,op) for line,_,_,op in rows],[(3,'Read'),(3,'Read'),(5,'Read')])

    def test_catalog_kind_visibility_and_operation_gate(self):
        types, catalog = self.metadata()
        raw = b'''namespace Sample { class C {
            void Run(Example.Thing thing) {
                _ = thing.Size; thing.Size = 1; thing.Size += 2; ++thing.Size;
            }
        } }'''
        # Unit-level operation gate: inject the already-associated exact
        # shape of a writable row. Real reference tests below exercise the
        # actual MethodSemantics-derived public setter independently.
        writable = copy.deepcopy(catalog)
        row = next(r for r in writable['Members'] if r['Kind'] == 'Property')
        row.update(SetterMetadataToken=0x06000004, SetterIsPublic=True)
        self.assertEqual([op for _, _, _, op in collect(raw, types, Catalog(writable))],
                         ['Read', 'Write', 'ReadWrite', 'ReadWrite'])
        row['SetterIsPublic'] = False
        self.assertEqual([op for _, _, _, op in collect(raw, types, Catalog(writable))], ['Read'])
        row['Attribution'] = 'ambiguous'
        self.assertFalse(collect(raw, types, Catalog(writable)))
        row['Attribution'] = 'exact'
        row['IsStatic'] = True
        self.assertFalse(collect(raw, types, Catalog(writable)))
        row['IsStatic'] = False
        row['GetterMetadataToken'] = 0x17000001
        self.assertFalse(collect(raw, types, Catalog(writable)))

    def test_exact_source_type_shadow_and_duplicate_catalog_row(self):
        types, catalog = self.metadata()
        raw = b'namespace Sample { class C { void Run(Example.Thing thing) { _ = thing.Size; } } }'
        self.assertFalse(collect(raw, types, Catalog(catalog), source_types=('Sample.C', 'Example.Thing')))
        duplicate = copy.deepcopy(catalog)
        duplicate['Members'].append(next(r for r in duplicate['Members'] if r['Kind'] == 'Property'))
        self.assertFalse(collect(raw, types, Catalog(duplicate)))

    def test_real_reference_and_oracle_when_supplied(self):
        raw = b'''using System.IO;
        namespace Sample { class C {
            void Run(string text, Stream stream) {
                _ = text.Length; Stream local = stream;
                local.Position = 1; local.Position += 2; ++local.Position;
                _ = local.Position;
            }
        } }'''
        for target in ('NET9', 'NET48'):
            reference = os.environ.get(f'XANY_CATALOG_{target}_REFERENCE')
            if not reference:
                continue
            with self.subTest(target=target):
                items = [{'FullPath': reference}]
                types, _ = reference_types(items, Path('Fixture.csproj'), {'Length', 'Position'})
                payload = external_member_catalog(items, Path('Fixture.csproj'),
                    {'System.String': ['Length'], 'System.IO.Stream': ['Position']})
                rows = collect(raw, types, Catalog(payload))
                self.assertEqual([op for _, _, _, op in rows], ['Read', 'Write', 'ReadWrite', 'ReadWrite', 'Read'])
                self.assertTrue(all(row['SetterIsPublic'] for _, _, row, _ in rows[1:]))
                oracle_path = os.environ.get(f'XANY_PROPERTY_{target}_ORACLE_DIR')
                if not oracle_path:
                    continue
                directory = Path(oracle_path)
                oracle = json.loads((directory/'analysis-out/external-member-oracle.json').read_text())
                rows = collect((directory/'Case.cs').read_bytes(), types, Catalog(payload))
                def key(row):
                    return (row['DefiningReference']['Sha256'], row['ModuleMvid'], row['MetadataToken'],
                            row['Kind'], row['MetadataOwner'], row['DocumentationId'])
                actual = {(line, col, op, key(row)) for line, col, row, op in rows}
                expected = {(pos['Line'], pos['Column'], pos['Operation'], key(oracle['Targets'][pos['TargetId']]))
                            for pos in oracle['Positions'] if pos['File'] == 'Case.cs' and
                            oracle['Targets'][pos['TargetId']]['DocumentationId'] in
                            ('P:System.String.Length', 'P:System.IO.Stream.Position')}
                self.assertEqual(actual, expected)


if __name__ == '__main__':
    unittest.main()
