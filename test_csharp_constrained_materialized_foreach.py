import json
from pathlib import Path
import unittest

from csharp_extension_binding import ExtensionBindings
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class ConstrainedMaterializedForeachTests(unittest.TestCase):
    def infer(self, parameter='IEnumerable<T> list', constraint='where T : Parent',
              initializer='list.ToList()', collection='items', prefix='', kind='var',
              imports='using System.Linq;', inner='', mutate=None, source_collision=False):
        raw = f'''using System; using System.Collections.Generic;
{imports}
namespace N {{
 class Parent {{ }}
 interface Extra {{ }}
 class Reader {{
   void Run<T>({parameter}) {constraint} {{
      {prefix}
      var items = {initializer};
      foreach ({kind} item in {collection}) {{
         {inner}
         item.Query(true);
      }}
   }}
 }}
}}'''.encode()
        codec, tree = parse_source(raw)
        fixture = Path(__file__).parent / 'tests/binding/constrained_materialized_foreach.json'
        types = {}
        for name, (kind_, bases, members, indexer, *extra) in json.loads(fixture.read_text()).items():
            types[name] = kind_, tuple(bases), frozenset(members), indexer, *extra
        if mutate:
            mutate(types)
        kinds = {'N.Parent':'class','N.Extra':'interface','N.Reader':'class'}
        bindings = ReceiverBindings(kinds, external_types=types)
        bindings.classes.update(t for t, k in kinds.items() if k == 'class')
        bindings.kinds.update(kinds)
        extensions = ExtensionBindings()
        extensions.global_scope_complete = True
        bindings.extension_bindings = extensions
        bindings.source_extension_inventory_complete = True
        if source_collision:
            extensions.methods['ToList'] = [('N', ('N.Collision','Case.cs',1,1))]
            bindings.source_extension_names.add('ToList')
        aliases = bindings.aliases(tree, raw, codec)
        method, receiver, pending = None, None, [tree.root_node]
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                fn = node.child_by_field_name('function')
                name = fn.child_by_field_name('name') if fn else None
                if name and raw[name.start_byte:name.end_byte] == b'Query':
                    receiver = fn.child_by_field_name('expression')
            pending.extend(node.named_children)
        return bindings.constrained_method_receiver_reference(receiver, method, 'N.Reader', raw, codec, aliases)

    def test_exact_open_slot_and_materialized_list(self):
        effective = ('N.Reader','global::N.Parent')
        self.assertEqual(self.infer(), effective)
        self.assertEqual(self.infer(collection='list.ToList()'), effective)
        self.assertIsNone(self.infer(parameter='List<T> list'))
        self.assertIsNone(self.infer(parameter='IEnumerable<Parent> list'))
        self.assertIsNone(self.infer(constraint='where T : Parent, Extra'))
        self.assertIsNone(self.infer(constraint='where T : Extra'))
        self.assertIsNone(self.infer(initializer='list.ToList(1)'))
        self.assertIsNone(self.infer(initializer='list.ToList<T>()'))
        self.assertIsNone(self.infer(collection='list'))
        self.assertIsNone(self.infer(kind='T'))
        self.assertIsNone(self.infer(prefix='object items=null;'))
        self.assertIsNone(self.infer(prefix='object item=null;'))
        self.assertIsNone(self.infer(inner='object item=null;'))

    def test_metadata_candidate_and_enumerator_proofs_are_required(self):
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        iterator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        self.assertIsNone(self.infer(imports=''))
        self.assertIsNone(self.infer(imports='using System.Linq; using ExCSS;'))
        self.assertIsNone(self.infer(source_collision=True))
        self.assertIsNone(self.infer(mutate=lambda t: t.__setitem__('System.Object', t['System.Object'][:26])))
        self.assertIsNone(self.infer(mutate=lambda t: t.__setitem__(list_name,t[list_name][:7])))
        self.assertIsNone(self.infer(mutate=lambda t: t.__setitem__(enumerable,t[enumerable][:13])))
        self.assertIsNone(self.infer(mutate=lambda t: t.__setitem__(iterator,t[iterator][:8]+({'Current':1},))))


if __name__ == '__main__':
    unittest.main()
