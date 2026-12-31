"""Only impossible external class receiver competitors may be discarded."""
import unittest

from csharp_extension_binding import ExtensionBindings
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


def external_class(base=None, operator=False):
    return ('class', (base,) if base else (), frozenset(), '',
            {}, {}, (), (None, ()), {}, None, None, {}, frozenset(),
            None, operator, frozenset())


class EnumExternalClassCompetitorTests(unittest.TestCase):
    def select(self, competitor='public static bool Match(this Stream value, Stream other) => false;',
               metadata=None, shadow=False):
        raw = f'''using System;
using System.IO;
using M;
namespace N {{
    class Reader {{ void Run() {{ State.Busy.Match(1); }} }}
    static class LocalExt {{ {competitor} }}
}}
namespace M {{
    enum State {{ Busy }}
    static class EnumExt {{ public static bool Match(this Enum value, object other) => true; }}
}}'''.encode()
        codec, tree = parse_source(raw)
        external = {
            'System.Object': external_class(),
            'System.ValueType': external_class('System.Object'),
            'System.Enum': external_class('System.ValueType'),
            'System.MarshalByRefObject': external_class('System.Object'),
            'System.IO.Stream': external_class('System.MarshalByRefObject'),
            'System.IComparable': ('interface', (), frozenset(), ''),
        }
        if metadata is not None:
            external.update(metadata)
        kinds = {'N.Reader': 'class', 'N.LocalExt': 'class',
                 'M.State': 'enum', 'M.EnumExt': 'class'}
        bindings = ReceiverBindings(kinds, external_types=external)
        bindings.kinds.update(kinds)
        bindings.classes.update(name for name, kind in kinds.items() if kind == 'class')
        bindings.enum_members['M.State'] = frozenset({'Busy'})
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        pending, method, invocation = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                name = node.child_by_field_name('name')
                spelling = raw[name.start_byte:name.end_byte].decode(codec)
                if spelling == 'Run':
                    method = node
                elif spelling == 'Match':
                    declaration = node.parent.parent
                    declaring_node = declaration.child_by_field_name('name')
                    declaring = raw[declaring_node.start_byte:declaring_node.end_byte].decode(codec)
                    owner = 'N.LocalExt' if declaring == 'LocalExt' else 'M.EnumExt'
                    location = owner, 'Case.cs', node.start_point.row + 1, 1
                    extensions.add_method(owner, spelling, location, node, raw, codec, bindings, aliases)
            if node.type == 'invocation_expression':
                invocation = node
            pending.extend(node.named_children)
        if shadow:
            bindings.types.add('System.IO.Stream')
        receiver = invocation.child_by_field_name('function').child_by_field_name('expression')
        return extensions.source_enum_constant_call(invocation, receiver, 'Match', method, 'N.Reader',
                                                     raw, codec, bindings, aliases, {'N', 'M'})

    def test_external_class_is_excluded_only_with_complete_nominal_ancestry(self):
        self.assertEqual(self.select(), ('M.EnumExt', 'Case.cs', 10, 1))
        self.assertIsNone(self.select(metadata={'System.IO.Stream': external_class('System.MarshalByRefObject')[:14]}))
        self.assertIsNone(self.select(metadata={'System.IO.Stream': external_class('MissingParent')}))
        self.assertIsNone(self.select(metadata={'System.IO.Stream': external_class('System.IO.Stream')}))
        self.assertIsNone(self.select(metadata={'System.IO.Stream': external_class('System.MarshalByRefObject', True)}))
        self.assertIsNone(self.select(metadata={'System.MarshalByRefObject': external_class('System.Object', True)}))
        self.assertIsNone(self.select(metadata={'System.Enum': external_class('System.ValueType')[:14]}))
        self.assertIsNone(self.select(shadow=True))

    def test_applicable_or_unknown_receivers_remain_competitors(self):
        for formal in ('ValueType', 'object', 'IComparable', 'State', 'Unknown'):
            with self.subTest(formal=formal):
                self.assertIsNone(self.select(competitor=f'public static bool Match(this {formal} value, object other) => false;'))
        self.assertIsNone(self.select(competitor='public static bool Match<T>(this Stream value, Stream other) => false;'))
        self.assertIsNone(self.select(competitor='public static bool Match<T>(this T value, object other) => false;'))


if __name__ == '__main__':
    unittest.main()
