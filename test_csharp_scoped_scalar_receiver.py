import unittest

from csharp_extension_binding import primitive_receiver
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class ScopedScalarReceiverTests(unittest.TestCase):
    def infer(self, parameters, body):
        raw = f'class Reader {{ void Run({parameters}) {{ {body} }} }}'.encode()
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['Reader'])
        aliases = bindings.aliases(tree, raw, codec)
        pending, method, receiver = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if function and raw[function.start_byte:function.end_byte].endswith(b'.Check'):
                    receiver = function.child_by_field_name('expression')
            pending.extend(node.named_children)
        return primitive_receiver(receiver, method, 'Reader', raw, codec, bindings, aliases)

    def test_direct_switch_using_local_and_explicit_parameter_capture(self):
        self.assertEqual(self.infer('int mode', 'switch (mode) { case 1: string item = ""; item.Check(); break; }'), 'string')
        self.assertEqual(self.infer('', 'using (object resource = null) { string item = ""; item.Check(); }'), 'string')
        self.assertEqual(self.infer('string path', 'System.Action a = () => path.Check();'), 'string')
        self.assertIsNone(self.infer('string path', 'System.Action a = static () => path.Check();'))
        self.assertIsNone(self.infer('string path', 'System.Action<object> a = path => path.Check();'))
        self.assertIsNone(self.infer('', 'string path = ""; System.Action a = () => path.Check();'))
        self.assertIsNone(self.infer('object mode', 'switch (mode) { case string item: item.Check(); break; }'))
        self.assertIsNone(self.infer('int mode', 'switch (mode) { case 0: string item = ""; break; default: item.Check(); break; }'))
        self.assertIsNone(self.infer('', 'using (string resource = "") { resource.Check(); }'))
        self.assertIsNone(self.infer('', 'using (object resource = null) { item.Check(); string item = ""; }'))


if __name__ == '__main__':
    unittest.main()
