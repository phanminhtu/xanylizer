import json
from pathlib import Path
import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class StaticFieldOutTests(unittest.TestCase):
    def proof(self, source, missing_metadata=False):
        raw = source.encode()
        codec, tree = parse_source(raw)
        path = Path(__file__).parent / 'tests/binding/static_field_lambda_out.json'
        metadata = json.loads(path.read_text())
        external = {name: (kind, tuple(bases), frozenset(members), indexer, *extra)
                    for name, (kind, bases, members, indexer, *extra) in metadata.items()}
        if missing_metadata:
            external['System.Reflection.CustomAttributeTypedArgument'] = (
                'struct', ('System.ValueType',), frozenset({'Value'}), '', {})
        bindings = ReceiverBindings(['N.Formatter'], external_types=external)
        bindings.classes.add('N.Formatter')
        bindings.kinds['N.Formatter'] = 'class'
        bindings.method_returns['N.Formatter', 'Read'] = None
        aliases = bindings.aliases(tree, raw, codec)
        pending = [tree.root_node]
        while pending:
            node = pending.pop()
            function = node.child_by_field_name('function') if node.type == 'invocation_expression' else None
            if function and raw[function.start_byte:function.end_byte] == b'Read':
                field = node.parent
                while field.type != 'variable_declarator':
                    field = field.parent
                return bindings.field_static_out_arguments(node, field, 'N.Formatter', raw, codec, aliases)
            pending.extend(node.named_children)

    def test_static_field_out_requires_exact_delegate_getter_and_unshadowed_method(self):
        source = """using System; using System.Collections.Generic; using System.Reflection;
namespace N { class Formatter {
    static Dictionary<string,Action<Formatter,int,string,CustomAttributeNamedArgument>> rules = new() {
        ["config"] = static (form, band, name, e) => { Read(e.TypedValue.Value, out int number); }
    };
} }"""
        proof = self.proof(source)
        self.assertEqual(proof, ['object', 'int'])
        self.assertEqual(proof.modes, ['', 'out'])
        self.assertIsNone(self.proof(source.replace('static (form', '(form')))
        self.assertIsNone(self.proof(source.replace('out int number', 'out var number')))
        self.assertIsNone(self.proof(source.replace('{ Read(', '{ int Read = 0; Read(')))
        self.assertIsNone(self.proof(source.replace('e.TypedValue.Value', 'name')))
        self.assertIsNone(self.proof(source, missing_metadata=True))


if __name__ == '__main__':
    unittest.main()
