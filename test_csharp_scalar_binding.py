import unittest

from csharp_scalar_binding import scalar_arguments, scalar_signature, select_overload
from csharp_syntax import parse_source


class ScalarBindingTests(unittest.TestCase):
    def test_signatures_and_arguments(self):
        raw = b'''class A {
            void F(long x) {} void F(float x) {}
            void Generic<T>(T x) {} static void Static(int x) {}
            void Optional(int x = 1) {} void Ref(ref int x) {}
            void Run(int parameter) { this.F(1); this.F((float)parameter); this.F(x: 1); }
        }'''
        codec, tree = parse_source(raw)
        methods, calls, pending = [], [], [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                methods.append(node)
            if node.type == 'invocation_expression':
                calls.append(node)
            pending.extend(reversed(node.named_children))
        signatures = [scalar_signature(m, raw, codec) for m in methods]
        self.assertEqual(signatures[:6], [['long'], ['float'], None, None, None, None])
        arguments = [scalar_arguments(c, methods[-1], raw, codec) for c in calls]
        self.assertEqual(arguments, [['int'], ['float'], None])
        self.assertEqual(select_overload(arguments[0], [0, 1], {0: signatures[0], 1: signatures[1]}), 0)
        self.assertEqual(select_overload(arguments[1], [0, 1], {0: signatures[0], 1: signatures[1]}), 1)
        self.assertIsNone(select_overload(arguments[2], [0, 1], {0: signatures[0], 1: signatures[1]}))

    def test_ambiguous_or_unsupported_groups_are_skipped(self):
        self.assertIsNone(select_overload(['int'], [0, 1], {0: ['float'], 1: ['decimal']}))
        self.assertIsNone(select_overload(['int'], [0, 1], {0: ['int'], 1: None}))
        self.assertIsNone(select_overload(['int'], [], {}))
