import json
from pathlib import Path
import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_scalar_binding import scalar_arguments
from csharp_syntax import parse_source


class NominalOverloadArgumentTests(unittest.TestCase):
    def parse_case(self, source, metadata=None):
        raw = source.encode()
        codec, tree = parse_source(raw)
        kinds = {'Sample.Model': 'class', 'Sample.Reader': 'class', 'Sample.IExtra': 'interface'}
        bindings = ReceiverBindings(kinds, external_types=metadata)
        bindings.kinds.update(kinds)
        bindings.classes.update(t for t, k in kinds.items() if k == 'class')
        aliases = bindings.aliases(tree, raw, codec)
        pending, call, method = [tree.root_node], None, None
        while pending:
            node = pending.pop()
            if node.type == 'method_declaration':
                method = node
            if node.type == 'invocation_expression':
                call = node
            pending.extend(node.named_children)
        return bindings, method, call, raw, codec, aliases

    def infer(self, source, ambiguous=False):
        path = Path(__file__).parent / 'tests/binding/external_nominal_overload_arguments.json'
        types = {name: (kind, tuple(bases), frozenset(members), indexer, *extra)
                 for name, (kind, bases, members, indexer, *extra) in json.loads(path.read_text()).items()}
        if ambiguous:
            name = 'System.Data.DataRowCollection'
            types[name] = types[name][:6] + ((('int',), ('int',)),)
        bindings, method, call, raw, codec, aliases = self.parse_case(source, types)
        return scalar_arguments(call, method, raw, codec, bindings, 'Sample.Reader', aliases)

    def test_external_loop_arguments_require_exact_nominal_indexer_and_scoped_value(self):
        source = """using System.Data; namespace Sample { class Reader {
            void Run(DataTable table, bool child) {
                for (int i = 0; i < 2; i++) Fill(table.Rows[i], child);
            }
        } }"""
        self.assertEqual(self.infer(source), ['@external::System.Data.DataRow', 'bool'])
        self.assertIsNone(self.infer(source, ambiguous=True))
        self.assertIsNone(self.infer(source.replace('DataTable table', 'object table')))
        self.assertIsNone(self.infer(source.replace('table.Rows[i]', 'table.Rows["x"]')))
        self.assertIsNone(self.infer(source.replace('bool child', 'dynamic child')))
        self.assertIsNone(self.infer(source.replace('table.Rows[i], child', 'child')))

    def test_open_caller_identity_requires_same_owner_and_entailed_constraints(self):
        from csharp_scalar_binding import ScalarArguments, ScalarSignature, exact_open_caller_identity
        constraint = (0, '@global::Sample.Model', False)
        args = ScalarArguments(['@external::System.Data.DataTable', 'bool'], [None, None], ('!caller',))
        args.caller_generic_owner = 'Sample.Reader'
        args.caller_generic_constraint = constraint
        exact = ScalarSignature(list(args), ['table', 'child'], [False, True], 1, constraints=[constraint])
        other = ScalarSignature(['object', 'string'], ['value', 'column'], [False, True], 1, constraints=[constraint])
        def select(rows, owner='Sample.Reader'):
            return exact_open_caller_identity(args, list(rows), rows, owner)
        self.assertEqual(select({1: exact, 2: other}), 1)
        self.assertIsNone(select({1: exact, 2: None}))
        self.assertIsNone(select({1: exact, 2: exact}))
        self.assertIsNone(select({1: exact, 2: other}, 'Sample.Other'))
        unsupported = ScalarSignature(list(other), other.names, other.optional, 1,
                                      constraints=[(0, '@global::Sample.Other', False)])
        self.assertIsNone(select({1: exact, 2: unsupported}))
        needs_constructor = ScalarSignature(list(exact), exact.names, exact.optional, 1,
                                            constraints=[(0, constraint[1], True)])
        self.assertIsNone(select({1: needs_constructor, 2: other}))
        self.assertIsNone(select({2: other}))

    def constrained(self, constraint, body, params=''):
        source = f"""namespace Sample {{ class Model {{}} interface IExtra {{}} class Reader {{
            void Run<T>({params}) {constraint} {{ {body} }}
        }} }}"""
        bindings, method, call, raw, codec, aliases = self.parse_case(source)
        receiver = call.child_by_field_name('function').child_by_field_name('expression')
        return bindings.constrained_method_receiver_reference(receiver, method, 'Sample.Reader', raw, codec, aliases)

    def test_type_parameter_method_lookup_requires_unique_known_class_constraint(self):
        self.assertEqual(self.constrained('where T : Model', 'T item = default; item.Fill();'),
                         ('Sample.Reader', 'global::Sample.Model'))
        self.assertEqual(self.constrained('where T : Model', 'item.Fill();', 'T item'),
                         ('Sample.Reader', 'global::Sample.Model'))
        self.assertIsNone(self.constrained('', 'T item = default; item.Fill();'))
        self.assertIsNone(self.constrained('where T : Model, IExtra', 'T item = default; item.Fill();'))
        self.assertIsNone(self.constrained('where T : IExtra', 'T item = default; item.Fill();'))
        self.assertIsNone(self.constrained('where T : Model', 'object item = null; item.Fill();'))
        self.assertIsNone(self.constrained('where T : Model', 'item.Fill(); T item = default;'))
        self.assertIsNone(self.constrained('where T : Model', 'T item = default; System.Action a = () => item.Fill();'))


if __name__ == '__main__':
    unittest.main()
