import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_scalar_binding import scalar_arguments
from csharp_syntax import parse_source


class StringEqualityTernaryTests(unittest.TestCase):
    def infer(self, expression, parameters='string currency, string fallback', extra=''):
        raw = f'''namespace N {{
 {extra}
 class Reader {{ void Run({parameters}) {{ Target({expression}); }} }}
}}'''.encode()
        codec, tree = parse_source(raw)
        kinds = {'N.Reader': 'class', 'N.Custom': 'class'}
        bindings = ReceiverBindings(kinds)
        bindings.kinds.update(kinds)
        bindings.classes.update(kinds)
        aliases = bindings.aliases(tree, raw, codec)
        method, invocation, pending = None, None, [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                name = node.child_by_field_name('name')
                if name and raw[name.start_byte:name.end_byte] == b'Run':
                    method = node
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if function and raw[function.start_byte:function.end_byte] == b'Target':
                    invocation = node
            pending.extend(node.named_children)
        return scalar_arguments(invocation, method, raw, codec, bindings, 'N.Reader', aliases)

    def test_exact_string_equality_preserves_same_branch_type(self):
        self.assertEqual(self.infer('currency == "VND" ? "PriceVND" : "PriceUSD"'), ['string'])
        self.assertEqual(self.infer('currency != fallback ? "PriceVND" : "PriceUSD"'), ['string'])
        self.assertEqual(self.infer('"VND" == currency ? 1 : 2'), ['int'])
        self.assertEqual(self.infer('currency == fallback ? "x" : null'), ['string'])

    def test_do_not_generalize_unknown_or_non_string_operator(self):
        self.assertIsNone(self.infer('currency == "VND" ? "a" : "b"', 'object currency'))
        self.assertIsNone(self.infer('currency == fallback ? "a" : "b"', 'string currency, dynamic fallback'))
        self.assertIsNone(self.infer('currency == fallback ? "a" : "b"',
                                     'Custom currency, Custom fallback', 'class Custom {}'))
        self.assertIsNone(self.infer('currency < fallback ? "a" : "b"'))
        self.assertIsNone(self.infer('currency + fallback ? "a" : "b"'))
        self.assertIsNone(self.infer('currency == fallback ? "a" : 42'))
        self.assertIsNone(self.infer('currency == fallback ? unknown : "b"'))


if __name__ == '__main__':
    unittest.main()
