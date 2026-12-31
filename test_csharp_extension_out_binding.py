import unittest

from csharp_extension_binding import ExtensionBindings
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class ExtensionOutBindingTests(unittest.TestCase):
    def inferred(self, source, declarations, types=('C', 'Result', 'Other', 'Extensions')):
        raw = source.encode()
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(types)
        bindings.classes.update(types)
        bindings.kinds.update((t, 'class') for t in types)
        aliases = bindings.aliases(tree, raw, codec)
        extensions = ExtensionBindings()
        pending, call, output, reader = [tree.root_node], None, None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                name = node.child_by_field_name('name')
                spelling = raw[name.start_byte:name.end_byte].decode(codec)
                if spelling == 'Read':
                    owner = declarations.get(node.start_point.row, 'Extensions')
                    extensions.add_method(owner, spelling, (owner, 'Case.cs', node.start_point.row + 1, 1),
                                          node, raw, codec, bindings, aliases)
                elif spelling == 'Run':
                    reader = node
            if node.type == 'invocation_expression':
                call = node
            if node.type == 'declaration_expression':
                output = node
            pending.extend(node.named_children)
        bindings.extension_bindings = extensions
        return bindings.inferred_out_value(call, output, reader, 'C', raw, codec, aliases)

    def test_explicit_extension_out_var_requires_unique_proved_receiver_and_method_group(self):
        source = """class Result {}
class Other {}
static class Extensions {
    public static bool Read<T>(this string text, out T result) { result = default; return true; }
}
class C {
    void Run(string text) { text.Read<Result>(out var result); }
}"""
        self.assertEqual(self.inferred(source, {}), '@global::Result')
        cases = {
            'different out slot': source.replace(
                '}\nclass C', '    public static bool Read<T>(this string text, out Other result) { result = default; return true; }\n}\nclass C'),
            'equal duplicate': source.replace(
                '}\nclass C', '    public static bool Read<T>(this string text, out T item) { item = default; return true; }\n}\nclass C'),
            'unsupported constraint': source.replace('out T result)', 'out T result) where T : struct'),
            'shadowed receiver': source.replace('void Run(string text)', 'void Run(object text)'),
            'shadowed receiver in nested block': source.replace(
                'void Run(string text) { text.Read<Result>(out var result); }',
                'string text; void Run() { { object text = null; text.Read<Result>(out var result); } }'),
            'no explicit generic argument': source.replace('Read<Result>(out', 'Read(out'),
            'unknown explicit type': source.replace('Read<Result>(out', 'Read<Missing>(out'),
            'named output': source.replace('(out var result)', '(result: out var result)'),
            'var is explicit alias': 'using var = Other;\n' + source,
        }
        for case, text in cases.items():
            with self.subTest(case=case):
                self.assertIsNone(self.inferred(text, {}))
        self.assertIsNone(self.inferred(source, {3: 'Hidden.Extensions'}))
        self.assertEqual(self.inferred(source.replace('out T result)', 'out Other result)'), {}), '@global::Other')


if __name__ == '__main__':
    unittest.main()
