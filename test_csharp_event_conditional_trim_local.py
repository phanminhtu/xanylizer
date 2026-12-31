import unittest

from csharp_extension_binding import primitive_receiver
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class EventConditionalTrimLocalTests(unittest.TestCase):
    def infer(self, initializer='e.Argument?.ToString().Trim()', event=True,
              kind='object', declaration='var', prefix='', local='text'):
        raw = f'class Reader {{ void Run() {{ Act((s,e) => {{ {prefix} {declaration} text = {initializer}; ({local}).Check(); }}); }} }}'.encode()
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['Reader'], external_types={
            'System.ComponentModel.DoWorkEventArgs': ('class', ('System.Object',), frozenset({'Argument'}), '', {'Argument':kind}),
            'System.Object': ('class', (), frozenset(), '')})
        aliases = bindings.aliases(tree, raw, codec)
        pending, method, target = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'lambda_expression' and event:
                bindings.contextual_event_parameters[node.id] = {'s':('Reader','#object'),
                    'e':('Reader','external::System.ComponentModel.DoWorkEventArgs')}
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if function and raw[function.start_byte:function.end_byte].endswith(b'.Check'):
                    target = function.child_by_field_name('expression')
            pending.extend(node.named_children)
        return primitive_receiver(target, method, 'Reader', raw, codec, bindings, aliases)

    def test_event_local_requires_verified_delegate_and_exact_conditional_chain(self):
        self.assertEqual(self.infer(), 'string')
        self.assertEqual(self.infer("e.Argument?.ToString().Trim('x')"), 'string')
        self.assertIsNone(self.infer(event=False))
        self.assertIsNone(self.infer(kind='unknown'))
        self.assertIsNone(self.infer('e.Argument?.ToString().Other()'))
        self.assertIsNone(self.infer('e.Argument?.ToString().Trim(1)'))
        self.assertIsNone(self.infer('e.Argument?.ToString(1).Trim()'))
        self.assertIsNone(self.infer('e.Argument?.ToString().Trim()', local='unknown'))
        self.assertIsNone(self.infer('e.Argument?.ToString().Trim()', declaration='object'))


if __name__ == '__main__':
    unittest.main()
