import unittest

from csharp_extension_binding import ExtensionBindings, external_class_for_offset_arguments
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class ExternalClassForOffsetTests(unittest.TestCase):
    def infer(self, expression='i+1', loop='for(int i=0;i<1;i++)', prefix='',
              formal='int', receiver='external::System.Uri', generic=False, metadata=True):
        raw = f'''using System;
namespace N {{
 class Reader {{
   void Run(Uri uri) {{ {prefix} {loop} {{ uri.Match({expression}); }} }}
 }}
 static class Ext {{
   public static int Match{'<T>' if generic else ''}(this Uri value, {formal} ordinal) => 1;
 }}
}}'''.encode()
        codec, tree = parse_source(raw)
        external = {'System.Object': ('class', (), frozenset(), '')}
        if metadata:
            external['System.Uri'] = ('class', ('System.Object',), frozenset(), '')
        bindings = ReceiverBindings(['N.Reader', 'N.Ext'], external_types=external)
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        method, invocation, pending = None, None, [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                name = node.child_by_field_name('name')
                if raw[name.start_byte:name.end_byte] == b'Run':
                    method = node
                else:
                    extensions.add_method('N.Ext', 'Match', ('N.Ext', 'Case.cs', 7, 1),
                                          node, raw, codec, bindings, aliases)
            if node.type == 'invocation_expression':
                invocation = node
            pending.extend(node.named_children)
        ref = ('N.Reader', receiver) if receiver else None
        return external_class_for_offset_arguments(invocation, method, 'N.Reader', raw, codec,
                                                   bindings, aliases, extensions, {'N'}, ref)

    def test_loop_offset_requires_declared_int_key_and_literal_int(self):
        self.assertEqual(self.infer(), ['int'])
        self.assertEqual(self.infer('1+i'), ['int'])
        self.assertIsNone(self.infer('i+1L'))
        self.assertIsNone(self.infer('i+1U'))
        self.assertIsNone(self.infer('i+"x"'))
        self.assertIsNone(self.infer('i+i'))
        self.assertIsNone(self.infer('i-1'))
        self.assertIsNone(self.infer('ordinal: i+1'))
        self.assertIsNone(self.infer('i+1, i+1'))
        self.assertIsNone(self.infer(loop='for(long i=0;i<1;i++)'))
        self.assertIsNone(self.infer(loop='for(var i=0;i<1;i++)'))
        self.assertIsNone(self.infer(loop='while(true)', prefix='int i=0;'))
        self.assertIsNone(self.infer(loop='for(int j=0;j<1;j++)', prefix='int i=0;'))

    def test_loop_offset_stays_with_exact_external_class_extension_shape(self):
        self.assertIsNone(self.infer(formal='string'))
        self.assertIsNone(self.infer(generic=True))
        self.assertIsNone(self.infer(receiver='external::System.Object'))
        self.assertIsNone(self.infer(receiver='global::N.Reader'))
        self.assertIsNone(self.infer(receiver=None))
        self.assertIsNone(self.infer(metadata=False))


if __name__ == '__main__':
    unittest.main()
