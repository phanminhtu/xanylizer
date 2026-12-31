import json
from pathlib import Path
import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_scalar_binding import scalar_arguments
from csharp_syntax import parse_source


class SwitchPatternNominalGetterTests(unittest.TestCase):
    def infer(self, statements, missing_getter=False):
        source = f"""using System.Linq.Expressions;
        namespace N {{ class Visitor {{ void Run(Expression input) {{ {statements} }} }} }}"""
        raw = source.encode()
        codec, tree = parse_source(raw)
        path = Path(__file__).parent / 'tests/binding/switch_pattern_nominal_getter.json'
        external = {name: (kind, tuple(bases), frozenset(members), indexer, *extra)
                    for name, (kind, bases, members, indexer, *extra) in json.loads(path.read_text()).items()}
        if missing_getter:
            name = 'System.Linq.Expressions.MemberExpression'
            external[name] = external[name][:4] + ({},)
        bindings = ReceiverBindings(['N.Visitor'], external_types=external)
        bindings.classes.add('N.Visitor')
        bindings.kinds['N.Visitor'] = 'class'
        aliases = bindings.aliases(tree, raw, codec)
        pending, method, call = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                call = node
            pending.extend(node.named_children)
        return scalar_arguments(call, method, raw, codec, bindings, 'N.Visitor', aliases)

    def test_switch_nominal_getter_requires_direct_scoped_pattern_and_known_metadata(self):
        source = 'switch (input) { case MemberExpression member: F(member.Expression); break; }'
        self.assertEqual(self.infer(source), ['@external::System.Linq.Expressions.Expression'])
        self.assertIsNone(self.infer(source, missing_getter=True))
        self.assertIsNone(self.infer(
            'switch (input) { case MemberExpression member: break; default: F(member.Expression); break; }'))
        self.assertIsNone(self.infer(
            'switch (input) { case null: /* another label */ case MemberExpression member: F(member.Expression); break; }'))
        self.assertIsNone(self.infer(
            'switch (input) { case MemberExpression member when true: F(member.Expression); break; }'))
        self.assertIsNone(self.infer(
            'switch (input) { case MemberExpression member: { object member = null; F(member.Expression); } break; }'))
        self.assertIsNone(self.infer(
            'switch (input) { case MemberExpression member: break; } F(member.Expression);'))


if __name__ == '__main__':
    unittest.main()
