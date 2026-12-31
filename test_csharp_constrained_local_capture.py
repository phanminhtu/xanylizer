import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class ConstrainedLocalCaptureTests(unittest.TestCase):
    def infer(self, declaration='var parameters = new List<Uri>();', local='void Append(T item, bool flag)',
              body='item.Query(flag, parameters);', constraint='where T : Parent',
              after='', outer_params='', metadata=True, alias=False):
        raw = f'''using System; using System.Collections.Generic;
namespace N {{
 class Parent {{ }}
 interface Extra {{ }}
 class Reader {{
   void Run<T>({outer_params}) {constraint} {{
     {declaration}
     {local} {{ {body} }}
     {after}
   }}
 }}
}}'''.encode()
        codec, tree = parse_source(raw)
        kinds = {'N.Parent': 'class', 'N.Extra': 'interface', 'N.Reader': 'class'}
        external = {'System.Object': ('class', (), frozenset(), ''),
                    'System.Uri': ('class', ('System.Object',), frozenset(), '')}
        if metadata:
            external['System.Collections.Generic.List\x601'] = ('class', ('System.Object',), frozenset(), '')
        bindings = ReceiverBindings(kinds, external_types=external)
        bindings.kinds.update(kinds)
        bindings.classes.update(t for t, k in kinds.items() if k == 'class')
        if alias:
            bindings.simple_type_names.add('var')
        aliases = bindings.aliases(tree, raw, codec)
        method, invocation, pending = None, None, [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'local_function_statement':
                method = node
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                name = function.child_by_field_name('name') if function else None
                if name and raw[name.start_byte:name.end_byte] == b'Query':
                    invocation = node
            pending.extend(node.named_children)
        receiver = invocation.child_by_field_name('function').child_by_field_name('expression')
        return (bindings.constrained_method_receiver_reference(receiver, method, 'N.Reader', raw, codec, aliases),
                bindings.constrained_local_function_arguments(invocation, method, 'N.Reader', raw, codec, aliases))

    def test_outer_slot_and_closed_lexical_list_capture(self):
        result = (('N.Reader', 'global::N.Parent'),
                  ['bool', '@external::System.Collections.Generic.List\x601<external::System.Uri>'])
        self.assertEqual(self.infer(), result)
        self.assertEqual(self.infer(declaration='List<Uri> parameters = null;'), result)
        self.assertIsNone(self.infer(declaration='var parameters = new object();')[1])
        self.assertIsNone(self.infer(declaration='var parameters = GetList();')[1])
        self.assertIsNone(self.infer(metadata=False)[1])
        self.assertIsNone(self.infer(alias=True)[1])
        self.assertIsNone(self.infer(local='static void Append(T item, bool flag)')[1])
        self.assertIsNone(self.infer(local='void Append(T item, int flag)')[1])
        self.assertIsNone(self.infer(body='item.Query(flag, parameters); object parameters = null;')[1])
        self.assertIsNone(self.infer(declaration='var parameters = new List<Uri>(); object parameters = null;')[1])
        self.assertIsNone(self.infer(declaration='', after='var parameters = new List<Uri>();')[1])
        self.assertIsNone(self.infer(declaration='', outer_params='List<Uri> parameters')[1])
        self.assertIsNone(self.infer(body='item.Query(flag, parameters: parameters);')[1])

    def test_shadowed_or_more_constrained_type_slot_is_not_an_effective_receiver(self):
        for opts in (
                {'local':'void Append<T>(T item, bool flag)'},
                {'local':'void Append(object item, bool flag)'},
                {'constraint':'where T : Parent, Extra'},
                {'constraint':'where T : Extra'},
                {'body':'item.Query(flag, parameters); object item = null;'},
                {'body':'Action nested = () => item.Query(flag, parameters);'}):
            with self.subTest(opts=opts):
                self.assertEqual(self.infer(**opts), (None, None))


if __name__ == '__main__':
    unittest.main()
