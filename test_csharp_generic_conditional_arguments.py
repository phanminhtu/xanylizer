import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_scalar_binding import scalar_arguments
from csharp_syntax import parse_source


class GenericConditionalArgumentTests(unittest.TestCase):
    def infer(self, parameters, body):
        raw = f'namespace Sample {{ class Model {{}} class Reader {{ void Run({parameters}) {{ {body} }} }} }}'.encode()
        codec, tree = parse_source(raw)
        kinds = {'Sample.Model': 'class', 'Sample.Reader': 'class'}
        bindings = ReceiverBindings(kinds)
        bindings.kinds.update(kinds)
        bindings.classes.update(kinds)
        aliases = bindings.aliases(tree, raw, codec)
        pending, invocation, method = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                invocation = node
            pending.extend(node.named_children)
        return scalar_arguments(invocation, method, raw, codec, bindings, 'Sample.Reader', aliases)

    def test_object_coalesce_and_null_conditional_have_exact_reference_types(self):
        parameters = 'object first, object second'
        call = 'new Model().Load<Model>(second ?? first, second == null ? null : (string)first);'
        result = self.infer(parameters, call)
        self.assertEqual(result, ['object', 'string'])
        self.assertEqual(result.type_arguments, ['@global::Sample.Model'])
        self.assertIsNone(self.infer('dynamic first, object second', call))
        self.assertIsNone(self.infer(parameters, call.replace('null : (string)first', '1 : (string)first')))
        self.assertIsNone(self.infer(parameters, call.replace('second == null ?', 'second ?')))

    def test_lambda_empty_generic_call_requires_created_instance_and_closed_types(self):
        source = 'System.Action a = () => { new Model().Load<Model>(); };'
        result = self.infer('', source)
        self.assertEqual(result, [])
        self.assertEqual(result.type_arguments, ['@global::Sample.Model'])
        self.assertIsNone(self.infer('object captured', source.replace('Load<Model>()', 'Load<Model>(captured)')))
        self.assertIsNone(self.infer('', source.replace('Model().Load<Model>()', 'Model().Load<Missing>()')))
        self.assertIsNone(self.infer('', source.replace('new Model().', '')))


if __name__ == '__main__':
    unittest.main()
