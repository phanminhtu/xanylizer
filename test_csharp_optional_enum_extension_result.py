import unittest

from csharp_extension_binding import ExtensionBindings
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class OptionalEnumExtensionResultTests(unittest.TestCase):
    def select(self, extra='', enum_known=True, supplied=False):
        raw = f'''namespace N {{
            enum Unit {{ Day }}
            static class Ext {{
                public static bool Equal(this object first, object second, Unit unit = Unit.Day) => true;
                {extra}
            }}
        }}'''.encode()
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['N.Ext', 'N.Unit'])
        bindings.kinds.update({'N.Ext':'class', 'N.Unit':'enum'})
        if enum_known:
            bindings.enum_members['N.Unit'] = frozenset({'Day'})
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        pending = [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                location = ('N.Ext', 'Case.cs', node.start_point.row + 1, 1)
                extensions.add_method('N.Ext', 'Equal', location, node, raw, codec, bindings, aliases)
            pending.extend(node.named_children)
        args = ['object'] + (['@global::N.Unit'] if supplied else [])
        return extensions.resolve('Equal', 'object', len(args), {'N'}, args, bindings=bindings,
                                  require_applicable=True)

    def test_only_proved_omitted_optional_enum(self):
        self.assertEqual(self.select(), ('N.Ext', 'Case.cs', 4, 1))
        self.assertIsNone(self.select(enum_known=False))
        self.assertIsNone(self.select(supplied=True))
        self.assertIsNone(self.select(extra='public static bool Equal(this object first, object second, int value=0) => false;'))


if __name__ == '__main__':
    unittest.main()
