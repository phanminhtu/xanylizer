import unittest

from csharp_extension_binding import primitive_receiver
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class DictionaryListElementTests(unittest.TestCase):
    def infer(self, expression='dict["key"].Values[0]', metadata='complete',
              getter='@external::System.Collections.Generic.List`1<#object>', readable=True,
              static=False, parameter='Dictionary<string, Combo> dict'):
        raw = f'''using System.Collections.Generic;
            class Combo {{ }}
            class Reader {{ void Run({parameter}) {{ ({expression}).Check(); }} }}
        '''.encode()
        codec, tree = parse_source(raw)
        dictionary = ('class', ('System.Object',), frozenset({'Item'}), '', {}, {}, (),
                      (None, ()), {}, (1, 0))
        vector = ('class', ('System.Object',), frozenset({'Item'}), '', {}, {}, (),
                  (None, ()), {}, None, None, {}, frozenset(), None, None, frozenset(), None, 0)
        bindings = ReceiverBindings(['Combo', 'Reader'], external_types={
            'System.Object': ('class', (), frozenset(), ''),
            'System.Collections.Generic.Dictionary`2': dictionary if metadata != 'dictionary' else dictionary[:4],
            'System.Collections.Generic.List`1': vector if metadata != 'list' else vector[:4]})
        bindings.classes.update(('Combo', 'Reader'))
        bindings.kinds.update({'Combo':'class', 'Reader':'class'})
        bindings.scalar_members[('Combo','Values')] = (getter, static, readable, True, False, False)
        aliases = bindings.aliases(tree, raw, codec)
        pending, method, receiver = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                receiver = node.child_by_field_name('function').child_by_field_name('expression')
            pending.extend(node.named_children)
        return primitive_receiver(receiver, method, 'Reader', raw, codec, bindings, aliases)

    def test_dictionary_list_requires_both_indexers_and_readable_source_member(self):
        self.assertEqual(self.infer(), 'object')
        self.assertIsNone(self.infer(metadata='dictionary'))
        self.assertIsNone(self.infer(metadata='list'))
        self.assertIsNone(self.infer('dict[1].Values[0]'))
        self.assertIsNone(self.infer('dict["key"].Values["index"]'))
        self.assertIsNone(self.infer('dict["key"].Values[0..1]'))
        self.assertIsNone(self.infer(readable=False))
        self.assertIsNone(self.infer(static=True))
        self.assertIsNone(self.infer(getter='object'))
        self.assertIsNone(self.infer(parameter='object dict'))


if __name__ == '__main__':
    unittest.main()
