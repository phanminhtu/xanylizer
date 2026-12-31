import json
from pathlib import Path
import unittest

from csharp_extension_binding import ExtensionBindings, external_class_datarow_object_arguments
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class ScopedDataRowObjectArgumentTests(unittest.TestCase):
    def infer(self, expression='start.Rows[i]["Curr"]', loop='for(int i=0;i<1;i++)',
              inner='', parameters='DataTable start, DataTable destination, DataRow supplied',
              formal='object', metadata=None, generic=False, receiver='external::System.Data.DataTable'):
        raw = f'''using System.Data;
namespace N {{
 class Reader {{
   void Run({parameters}) {{ {loop} {{ {inner} destination.Lookup({expression}); }} }}
 }}
 static class Ext {{
   public static string Lookup{'<T>' if generic else ''}(this DataTable table, {formal} id) => "";
 }}
}}'''.encode()
        codec, tree = parse_source(raw)
        fixture = Path(__file__).parent / 'tests/binding/scoped_datarow_object_extension_argument.json'
        types = {}
        for name, (kind, bases, members, indexer, *extra) in json.loads(fixture.read_text()).items():
            types[name] = kind, tuple(bases), frozenset(members), indexer, *extra
        if metadata:
            types.update(metadata)
        bindings = ReceiverBindings(['N.Reader', 'N.Ext'], external_types=types)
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
                    extensions.add_method('N.Ext', 'Lookup', ('N.Ext','Case.cs',7,1),
                                          node, raw, codec, bindings, aliases)
            if node.type == 'invocation_expression':
                invocation = node
            pending.extend(node.named_children)
        reference = ('N.Reader', receiver) if receiver else None
        return external_class_datarow_object_arguments(invocation, method, 'N.Reader', raw, codec, bindings,
                                                       aliases, extensions, {'N'}, reference)

    def test_exact_nested_external_indexer_object(self):
        self.assertEqual(self.infer(), ['object'])
        self.assertEqual(self.infer('supplied["Curr"]'), ['object'])
        self.assertEqual(self.infer('start.Rows[i][0]'), ['object'])
        self.assertIsNone(self.infer('start.Rows["bad"]["Curr"]'))
        self.assertIsNone(self.infer('start.Rows[i][true]'))
        self.assertIsNone(self.infer('start.Rows[i][1L]'))
        self.assertIsNone(self.infer('start.Rows[i][0..1]'))
        self.assertIsNone(self.infer('start.Rows[i]["Curr", "Other"]'))
        self.assertIsNone(self.infer('id: start.Rows[i]["Curr"]'))
        self.assertIsNone(self.infer('start.Rows[i]["Curr"], supplied["Curr"]'))
        self.assertIsNone(self.infer(metadata={'System.Data.DataRow': ('class', ('System.Object',), frozenset(), 'object')}))
        self.assertIsNone(self.infer(metadata={'System.Data.DataRowCollection': ('class', ('System.Object',), frozenset(), '@external::System.Data.DataRow')}))
        self.assertIsNone(self.infer(parameters='object start, DataTable destination, DataRow supplied'))

    def test_scoped_proof_requires_exact_extension_receiver_and_no_typed_shadow(self):
        self.assertIsNone(self.infer(formal='string'))
        self.assertIsNone(self.infer(generic=True))
        self.assertIsNone(self.infer(receiver='external::System.Object'))
        self.assertIsNone(self.infer(receiver='global::N.Reader'))
        self.assertIsNone(self.infer(receiver=None))
        self.assertIsNone(self.infer(loop='while(true)', expression='supplied["Curr"]'))
        self.assertIsNone(self.infer(loop='for(long i=0;i<1;i++)'))
        self.assertIsNone(self.infer(inner='string i="bad";'))
        self.assertIsNone(self.infer(inner='object start=null;'))


if __name__ == '__main__':
    unittest.main()
