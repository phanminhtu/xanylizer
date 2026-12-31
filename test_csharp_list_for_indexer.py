import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class ListForIndexerTests(unittest.TestCase):
    def infer(self, declaration='List<Model> models = null;', loop='for(int i=0;i<1;i++)', expression='models[i]',
              metadata=True, prefix='using System.Collections.Generic;'):
        raw = f'{prefix} class Reader {{ void Run() {{ {declaration} {loop} {{ var item = {expression}; }} }} }} class Model {{}}'.encode()
        codec, tree = parse_source(raw)
        info = ('class', ('System.Object',), frozenset({'Item'}), '', {}, {}, (), (None, ()),
                {}, None, None, {}, frozenset(), None, None, frozenset(), None, 0)
        bindings = ReceiverBindings(['Reader','Model'], external_types={
            'System.Collections.Generic.List`1': info if metadata else info[:4],
            'System.Object': ('class', (), frozenset(), '')})
        aliases = bindings.aliases(tree, raw, codec)
        pending, method, index = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'element_access_expression':
                index = node
            pending.extend(node.named_children)
        return bindings.generic_integer_indexer_reference(index, method, 'Reader', raw, codec, aliases)

    def test_closed_nominal_list_for_scope(self):
        self.assertEqual(self.infer(), ('Reader', 'global::Model'))
        self.assertIsNone(self.infer(metadata=False))
        self.assertIsNone(self.infer(declaration='Model[] models = null;'))
        self.assertIsNone(self.infer(declaration='List<Model> models = null;', loop='for(object i=null;;)'))
        self.assertIsNone(self.infer(expression='models[i..]'))
        self.assertIsNone(self.infer(prefix=''))
        self.assertIsNone(self.infer(declaration='List<Model> models = null;', loop='for(List<Model> models = null;;)'))
        self.assertIsNone(self.infer(declaration='List<Model> models = null; int i=0;', loop='while (true)'))


if __name__ == '__main__':
    unittest.main()
