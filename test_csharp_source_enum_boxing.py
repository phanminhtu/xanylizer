import unittest

from csharp_extension_binding import ExtensionBindings
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class SourceEnumBoxingTests(unittest.TestCase):
    def select(self, extra='', parameters='', missing_metadata=False):
        raw = f"""using System;
namespace N {{
    enum State {{ Busy }}
    class Reader {{ void Run({parameters}) {{ State.Busy.Match("x"); }} }}
    static class Ext {{
        public static bool Match(this Enum item, object value) => true;
        public static bool Match(this object item, object value) => false;
        {extra}
    }}
}}""".encode()
        codec, tree = parse_source(raw)
        external = {'System.Object': ('class', (), frozenset(), ''),
                    'System.ValueType': ('class', ('System.Object',), frozenset(), ''),
                    'System.Enum': ('class', ('System.ValueType',), frozenset(), '')}
        if missing_metadata:
            del external['System.Enum']
        bindings = ReceiverBindings(['N.Reader', 'N.Ext', 'N.State'], external_types=external)
        bindings.classes.update(('N.Reader', 'N.Ext'))
        bindings.kinds.update({'N.Reader': 'class', 'N.Ext': 'class', 'N.State': 'enum'})
        bindings.enum_members['N.State'] = frozenset({'Busy'})
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        pending, call, method = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                name = node.child_by_field_name('name')
                spelling = raw[name.start_byte:name.end_byte].decode(codec)
                if spelling == 'Run':
                    method = node
                elif spelling == 'Match':
                    location = ('N.Ext', 'Case.cs', node.start_point.row + 1, 1)
                    extensions.add_method('N.Ext', spelling, location, node, raw, codec, bindings, aliases)
            if node.type == 'invocation_expression':
                call = node
            pending.extend(node.named_children)
        receiver = call.child_by_field_name('function').child_by_field_name('expression')
        return extensions.source_enum_constant_call(call, receiver, 'Match', method, 'N.Reader', raw, codec,
                                                     bindings, aliases, {'N'})

    def test_source_enum_boxing_requires_unshadowed_constant_and_complete_overload_group(self):
        selected = self.select()
        self.assertEqual(selected, ('N.Ext', 'Case.cs', 6, 1))
        self.assertIsNone(self.select(parameters='object State'))
        self.assertIsNone(self.select(missing_metadata=True))
        self.assertIsNone(self.select(extra='public static bool Match<T>(this T item, object value) => true;'))
        self.assertIsNone(self.select(extra='public static bool Match(this State item, object value) => true;'))


if __name__ == '__main__':
    unittest.main()
