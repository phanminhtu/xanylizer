import unittest

from csharp_extension_binding import primitive_receiver
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class StringPathReceiverTests(unittest.TestCase):
    def infer(self, expression, parameters='', metadata=True, prefix='using System.IO;', fields=''):
        raw = f'{prefix} class Reader {{ {fields} void Run({parameters}) {{ ({expression}).Check(); }} }}'.encode()
        codec, tree = parse_source(raw)
        path = ('class', ('System.Object',), frozenset({'GetPathRoot'}), '',
                {}, {}, (), (None, ()), {}, None, None, {}, frozenset(),
                None, None, frozenset(), None, None, {}, None, {}, {}, None,
                {'GetPathRoot(string)': 'string'})
        external = {'System.IO.Path': path if metadata else path[:4],
                    'System.Object': ('class', (), frozenset(), '')}
        bindings = ReceiverBindings(['Reader'], external_types=external)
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

    def test_split_requires_sealed_string_char_and_integer_index(self):
        self.assertEqual(self.infer("text.Split('-')[0]", 'string text'), 'string')
        self.assertEqual(self.infer('text.Split(sep)[i]', 'string text, char sep, int i'), 'string')
        self.assertIsNone(self.infer("text.Split('-')[0]", 'object text'))
        self.assertIsNone(self.infer("text.Split(sep)[0]", 'string text, object sep'))
        self.assertIsNone(self.infer("text.Split(separator: '-')[0]", 'string text'))
        self.assertIsNone(self.infer("text.Split('-')[0..1]", 'string text'))
        self.assertIsNone(self.infer("text.Split('-')[i]", 'string text, object i'))
        self.assertIsNone(self.infer("text.Split('-', '-')[i]", 'string text, int i'))

    def test_path_root_and_conditional_trim_require_exact_proof(self):
        expr = "Path.GetPathRoot(path)?.Trim('a', 'b')"
        self.assertEqual(self.infer(expr, 'string path'), 'string')
        self.assertIsNone(self.infer(expr, 'string path', metadata=False))
        self.assertIsNone(self.infer(expr, 'object path'))
        self.assertIsNone(self.infer(expr, 'string path, object Path'))
        self.assertIsNone(self.infer(expr, 'string path', prefix=''))
        self.assertIsNone(self.infer(expr, 'string path', prefix='using System.IO; using static System.Math;'))
        self.assertIsNone(self.infer("Path.GetPathRoot(path: path)?.Trim('a')", 'string path'))
        self.assertIsNone(self.infer("Path.GetPathRoot(path)?.Trim(chars)", 'string path, object chars'))
        self.assertEqual(self.infer("path?.Trim('a', 'b')", 'string path'), 'string')
        self.assertIsNone(self.infer("path?.Trim('a', 'b')", 'object path'))


if __name__ == '__main__':
    unittest.main()
