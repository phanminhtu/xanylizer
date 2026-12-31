import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class GenericOutBindingTests(unittest.TestCase):
    def inferred(self, declaration, call, prefix='', extra=''):
        source = f"""{prefix}
class Item {{}}
class Pair<K,V> {{
    public bool Read(K key, out V value) {{ value = default; return true; }}
    public bool Read(V value, out K key) {{ key = default; return true; }}
    {extra}
}}
class Reader {{
    Pair<string,Item> map;
    void Run({declaration}) {{ {call}; }}
}}"""
        raw = source.encode()
        codec, tree = parse_source(raw)
        kinds = dict.fromkeys(('Reader', 'Item', 'Pair' + chr(96) + '2'), 'class')
        bindings = ReceiverBindings(kinds)
        bindings.classes.update(kinds)
        bindings.kinds.update(kinds)
        bindings.type_parameters['Pair' + chr(96) + '2'] = ('K', 'V')
        aliases = bindings.aliases(tree, raw, codec)
        bindings.scalar_members['Reader', 'map'] = (
            '@global::Pair' + chr(96) + '2<#string,global::Item>', False, True, False, False, False)
        pending, invocation, output, reader = [tree.root_node], None, None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                name = node.child_by_field_name('name')
                spelling = raw[name.start_byte:name.end_byte].decode(codec)
                if spelling == 'Read':
                    bindings.add_source_out_method('Pair' + chr(96) + '2', spelling, node, raw, codec, aliases, True)
                if spelling == 'Run':
                    reader = node
            if node.type == 'invocation_expression':
                invocation = node
            if node.type == 'declaration_expression':
                output = node
            pending.extend(node.named_children)
        return bindings.inferred_out_value(invocation, output, reader, 'Reader', raw, codec, aliases)

    def test_closed_slots_use_input_type_and_refuse_ambiguous_output(self):
        self.assertEqual(self.inferred('Pair<string,Item> p', 'p.Read("x", out var value)'), '@global::Item')
        self.assertEqual(self.inferred('Pair<string,Item> p, Item item', 'p.Read(item, out var value)'), 'string')
        self.assertIsNone(self.inferred('Pair<string,string> p', 'p.Read("x", out var value)'))
        self.assertIsNone(self.inferred('Pair<string,Item> p, object input', 'p.Read(input, out var value)'))
        self.assertIsNone(self.inferred('object map', 'map.Read("x", out var value)'))
        self.assertIsNone(self.inferred('Pair<string,Item> p', 'p.Read("x", out var value)', 'using var = Item;'))
        self.assertIsNone(self.inferred('Pair<string,Item> p', 'p.Read("x", out var value)', extra=
            'public bool Read<T>(T input, out V value) { value = default; return false; }'))

    def test_scalar_tuple_output_requires_unique_exact_input_identity(self):
        named = 'Pair<(string room, string day), (int row, int col)> p'
        self.assertEqual(self.inferred(named, 'p.Read(("R", "D"), out var value)'), '@tuple::<#int,#int>')
        self.assertEqual(self.inferred(named, 'p.Read((1, 2), out var value)'), '@tuple::<#string,#string>')
        self.assertIsNone(self.inferred('Pair<(int x,int y),(int a,int b)> p', 'p.Read((1,2), out var value)'))
        self.assertIsNone(self.inferred('Pair<(long,long),(string,string)> p', 'p.Read((1,2), out var value)'))
        self.assertIsNone(self.inferred(named + ', object unknown', 'p.Read((unknown,"D"), out var value)'))
        self.assertIsNone(self.inferred('Pair<(int x,int x),(string,string)> p', 'p.Read((1,2), out var value)'))


if __name__ == '__main__':
    unittest.main()
