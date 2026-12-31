import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_scalar_binding import scalar_arguments
from csharp_syntax import parse_source


class LoopRefBindingTests(unittest.TestCase):
    def infer(self, parameters, body):
        raw = f'class C {{ void Run({parameters}) {{ {body} }} }}'.encode()
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['C'])
        bindings.classes.add('C')
        bindings.kinds['C'] = 'class'
        aliases = bindings.aliases(tree, raw, codec)
        pending, method, invocation = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                invocation = node
            pending.extend(node.named_children)
        return scalar_arguments(invocation, method, raw, codec, bindings, 'C', aliases)

    def test_loop_ref_requires_exact_writable_local_or_parameter(self):
        proof = self.infer('string result', 'foreach (int i in new[] { 1 }) F(ref result);')
        self.assertEqual(proof, ['string'])
        self.assertEqual(proof.modes, ['ref'])
        proof = self.infer('', 'for (int i = 0; i < 1; i++) { int result = i; F(ref result); }')
        self.assertEqual(proof, ['int'])
        self.assertEqual(proof.modes, ['ref'])
        self.assertIsNone(self.infer('in string result', 'foreach (int i in new[] { 1 }) F(ref result);'))
        self.assertIsNone(self.infer('', 'foreach (string result in new[] { "" }) F(ref result);'))
        self.assertIsNone(self.infer('', 'const string result = ""; foreach (int i in new[] { 1 }) F(ref result);'))
        self.assertIsNone(self.infer('', 'foreach (int i in new[] { 1 }) { F(ref result); string result = ""; }'))
        self.assertIsNone(self.infer('dynamic result', 'foreach (int i in new[] { 1 }) F(ref result);'))
        self.assertIsNone(self.infer('string result', 'foreach (string result in new[] { "" }) F(ref result);'))


if __name__ == '__main__':
    unittest.main()
