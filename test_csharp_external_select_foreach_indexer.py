import json
from pathlib import Path
import unittest

from csharp_extension_binding import primitive_receiver
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class ExternalSelectForeachIndexerTests(unittest.TestCase):
    def infer(self, select='table.Select("x")', key='"x"', parameter='DataTable table',
              inner='', metadata=None, collection='rows', prefix='', var_type='var'):
        raw = f'''using System.Data;
namespace N {{
 class Reader {{
   void Run({parameter}) {{
     {prefix}
     {var_type} rows = {select};
     foreach (var item in {collection}) {{
       {inner}
       item[{key}].Check();
     }}
   }}
 }}
}}'''.encode()
        codec, tree = parse_source(raw)
        file = Path(__file__).parent / 'tests/binding/external_select_foreach_indexer.json'
        types = {}
        for name, (kind, bases, members, indexer, *extra) in json.loads(file.read_text()).items():
            types[name] = kind, tuple(bases), frozenset(members), indexer, *extra
        if metadata:
            types.update(metadata)
        bindings = ReceiverBindings(['N.Reader'], external_types=types)
        aliases = bindings.aliases(tree, raw, codec)
        method, receiver, pending = None, None, [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                function = node.child_by_field_name('function')
                if function and raw[function.start_byte:function.end_byte].endswith(b'.Check'):
                    receiver = function.child_by_field_name('expression')
            pending.extend(node.named_children)
        return primitive_receiver(receiver, method, 'N.Reader', raw, codec, bindings, aliases)

    def test_exact_vector_and_string_or_integer_index(self):
        self.assertEqual(self.infer(), 'object')
        self.assertEqual(self.infer(key='0'), 'object')
        self.assertEqual(self.infer(collection='table.Select("x")'), 'object')
        self.assertIsNone(self.infer(select='table.Select(1)'))
        self.assertIsNone(self.infer(select='table.Other("x")'))
        self.assertIsNone(self.infer(select='table.Select(filter: "x")'))
        self.assertIsNone(self.infer(parameter='object table'))
        self.assertIsNone(self.infer(key='true'))
        self.assertIsNone(self.infer(key='1L'))
        self.assertIsNone(self.infer(key='0,0'))
        self.assertIsNone(self.infer(key='0..1'))
        self.assertIsNone(self.infer(key='ref index', parameter='DataTable table, int index'))
        self.assertIsNone(self.infer(metadata={'System.Data.DataRow': ('class', ('System.Object',), frozenset(), 'object')}))
        self.assertIsNone(self.infer(metadata={'System.Data.DataTable': ('class', ('System.Object',), frozenset({'Select'}), '')}))

    def test_malformed_scope_and_alias_do_not_infer_foreach_element(self):
        self.assertIsNone(self.infer(inner='object item = null;'))
        self.assertIsNone(self.infer(inner='string item = "";'))
        self.assertIsNone(self.infer(inner='object item = null;', key='0'))
        self.assertIsNone(self.infer(prefix='using var item = table;'))
        self.assertIsNone(self.infer(prefix='object item = null;'))
        self.assertIsNone(self.infer(parameter='DataTable table, object item'))
        self.assertIsNone(self.infer(prefix='object rows = null;'))


if __name__ == '__main__':
    unittest.main()
