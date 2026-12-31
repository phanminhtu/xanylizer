import json
from pathlib import Path
import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class EnumDictionaryDelegateTests(unittest.TestCase):
    def parameters(self, key='Kind.Number', bad_indexer=False, extra='', static=True):
        modifier = 'static' if static else ''
        raw = f"""using System; using System.Collections.Generic;
namespace Sample {{
    enum Kind {{ Number }}
    enum Other {{ Number }}
    class Reader {{
        {extra}
        private {modifier} Dictionary<Kind,Func<object,object>> converters = new() {{
            [{key}] = static value => value
        }};
    }}
}}""".encode()
        codec, tree = parse_source(raw)
        path = Path(__file__).parent / 'tests/binding/extension_enum_dictionary_delegate.json'
        external = {name: (kind, tuple(bases), frozenset(members), indexer, *extra)
                    for name, (kind, bases, members, indexer, *extra) in json.loads(path.read_text()).items()}
        dictionary = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        if bad_indexer:
            external[dictionary] = external[dictionary][:10] + ((1, 0),)
        bindings = ReceiverBindings(['Sample.Reader', 'Sample.Kind', 'Sample.Other'], external_types=external)
        bindings.classes.add('Sample.Reader')
        bindings.kinds.update({'Sample.Reader': 'class', 'Sample.Kind': 'enum', 'Sample.Other': 'enum'})
        bindings.enum_members.update({'Sample.Kind': frozenset({'Number'}), 'Sample.Other': frozenset({'Number'})})
        if extra:
            bindings.scalar_members['Sample.Reader', 'Kind'] = ('@global::Sample.Other', True, True, False, False, False)
        aliases = bindings.aliases(tree, raw, codec)
        pending, field, expression = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'lambda_expression':
                expression = node
                field = node.parent
                while field.type != 'variable_declarator':
                    field = field.parent
                break
            pending.extend(node.named_children)
        return bindings.field_delegate_parameters(field, expression, 'Sample.Reader', raw, codec, aliases)

    def test_enum_key_requires_exact_static_constant_and_cli_dictionary_accessor(self):
        self.assertEqual(self.parameters(), {'value': ('Sample.Reader', '#object')})
        self.assertIsNone(self.parameters(key='Other.Number'))
        self.assertIsNone(self.parameters(key='(Kind)0'))
        self.assertIsNone(self.parameters(bad_indexer=True))
        self.assertIsNone(self.parameters(extra='static Other Kind;'))
        self.assertIsNone(self.parameters(static=False))


if __name__ == '__main__':
    unittest.main()
