"""Exact floating arithmetic and explicitly declared static extension arguments."""
import json
from pathlib import Path
import runpy
import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class StaticExtensionNumericTests(unittest.TestCase):
    def test_numeric_overload_guards(self):
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/static_extension_overload_floating_arithmetic_guards.cs.fixture'), 3)

    def test_struct_static_getter_requires_exact_slot_and_unshadowed_type(self):
        path = Path(__file__).parent / 'tests/binding/static_extension_overload_floating_arithmetic.json'
        types = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                 for name, (kind, bases, members, indexer, *rest) in json.loads(path.read_text()).items()}
        def prove(source, metadata):
            raw = source.encode()
            codec, tree = parse_source(raw)
            bindings=ReceiverBindings(['N.C'], external_types=metadata)
            bindings.kinds['N.C']='class'; bindings.classes.add('N.C')
            aliases=bindings.aliases(tree,raw,codec)
            pending=[tree.root_node]; method=access=None
            while pending:
                node=pending.pop()
                if node.type=='method_declaration':method=node
                if node.type=='member_access_expression':access=node
                pending.extend(node.named_children)
            return bindings.static_external_member_value(access,method,'N.C',raw,codec,aliases)
        source='using System.Drawing; namespace N { class C { void M() { var a = Color.Black; } } }'
        self.assertEqual(prove(source,types),'@external::System.Drawing.Color')
        modified=dict(types);modified['System.Drawing.Color']=modified['System.Drawing.Color'][:21]
        self.assertIsNone(prove(source,modified))
        self.assertIsNone(prove(source.replace('void M()', 'void M(object Color)'),types))
        self.assertIsNone(prove(source.replace('var a =', 'object Color = null; var a ='),types))


if __name__=='__main__':
    unittest.main()
