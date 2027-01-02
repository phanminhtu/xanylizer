"""Exact read-only static properties: no instance, field or name-only proof."""
import unittest

from csharp_external_property_binding import bind_external_property
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source
import test_csharp_external_property_binding as helpers


class StaticGetterTests(unittest.TestCase):
    def bind(self, body, prefix='', parameters='', update=None):
        types, payload = helpers.ExternalPropertyTests().metadata()
        row = next(r for r in payload['Members'] if r['Kind'] == 'Property')
        row.update(IsStatic=True, SetterIsPublic=True, SetterMetadataToken=0x06000004)
        if update:
            row.update(update)
        raw = f'{prefix} class Owner {{ void Run({parameters}) {{ {body} }} }}'.encode()
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['Owner'], external_types=types)
        bindings.classes.add('Owner')
        aliases = bindings.aliases(tree, raw, codec)
        result, pending = [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'member_access_expression':
                method = node.parent
                while method and method.type != 'method_declaration':
                    method = method.parent
                match = bind_external_property(node, method, 'Owner', raw, codec, bindings, aliases, helpers.Catalog(payload))
                if match:
                    result.append(match)
            pending.extend(node.named_children)
        return result

    def test_exact_static_read(self):
        rows = self.bind('_=global::Example.Thing.Size;')
        self.assertEqual([(r['MetadataToken'], op) for r, op in rows], [(0x17000001, 'Read')])

    def test_static_properties_never_write_or_reinterpret_instance(self):
        for body, params in (
            ('global::Example.Thing.Size=1;', ''),
            ('global::Example.Thing.Size+=1;', ''),
            ('global::Example.Thing.Size++;', ''),
            ('_=nameof(global::Example.Thing.Size);', ''),
            ('_=thing.Size;', 'Example.Thing thing'),
            ('_=Thing.Size;', 'Example.Thing Thing'),
            ('System.Func<int> f=()=>global::Example.Thing.Size;', ''),
        ):
            with self.subTest(body=body):
                self.assertFalse(self.bind(body, prefix='using Example;', parameters=params))

    def test_row_identity_gates(self):
        for update in ({'IsStatic':False}, {'Attribution':'ambiguous'}, {'Kind':'Field'},
                       {'GetterMetadataToken':0x17000001}, {'ParameterTypes':['System.Int32']}):
            with self.subTest(update=update):
                self.assertFalse(self.bind('_=global::Example.Thing.Size;', update=update))


if __name__ == '__main__':
    unittest.main()
