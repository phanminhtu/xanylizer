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

    def test_target_typed_interpolation_does_not_disprove_nominal_overload(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/interpolated_scalar_nominal_guard.cs.fixture'), 4)

    def test_user_defined_external_conversion_and_params_remain_unproved(self):
        from csharp_scalar_binding import ScalarSignature, select_overload
        def entry(kind, base=None, implicit=False):
            return (kind, (base,) if base else (), frozenset(), '', {}, {}, (), (None, ()),
                    {}, None, None, {}, frozenset(), None, implicit, frozenset())
        data = {'System.String': entry('class', 'System.Object'),
                'System.Object': entry('class'),
                'Example.Convertible': entry('class', 'System.Object', True)}
        bindings = ReceiverBindings([], external_types=data)
        value = ScalarSignature(['object'], ['value'], [False])
        converted = ScalarSignature(['@external::Example.Convertible'], ['value'], [False])
        params = ScalarSignature(['@external::Example.Convertible[]'], ['values'], [True], params=True)
        for competitor in (converted, params):
            self.assertIsNone(select_overload(['string'], [0, 1], {0: value, 1: competitor},
                                             require_scalar=True, bindings=bindings))
        # An ordinary string->object reference conversion is still not a
        # license to choose over a missing or incomplete external formal.
        self.assertIsNone(select_overload(['string'], [0, 1], {0: value, 1: None},
                                         require_scalar=True, bindings=bindings))

    def test_typed_nearest_object_conversions_and_scoped_resource_guards(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/typed_nearest_object_using_guards.cs.fixture'), 10)

    def test_private_nominal_lookup_requires_own_lexical_scope_and_exact_group(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/private_lexical_nominal_guards.cs.fixture'), 8)

    def test_nominal_tuple_receiver_requires_exact_closed_inherited_slot(self):
        import runpy
        root = Path(__file__).resolve().parent
        run_case = runpy.run_path(str(root / 'tools' / 'test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/nominal_tuple_inherited_generic_guards.cs.fixture'), 10)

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


    def test_switch_params_array_requires_earlier_explicit_same_section_vector(self):
        metadata = {'System.Text.StringBuilder': ('class', ('System.Object',), frozenset(), ''),
                    'System.Object': ('class', (), frozenset(), '')}
        template = """using System.Text; namespace Sample { class Reader {
            void Run(Reader receiver, int mode) { switch (mode) { BODY } }
        } }"""
        def infer(body):
            bindings, method, call, raw, codec, aliases = self.parse_case(template.replace('BODY', body), metadata)
            return scalar_arguments(call, method, raw, codec, bindings, 'Sample.Reader', aliases)
        call = 'receiver.Fill<int>("query", values);'
        positive = 'case 0: StringBuilder[] values = {}; ' + call + ' break;'
        args = infer(positive)
        self.assertEqual(args, ['string', '@external::System.Text.StringBuilder[]'])
        self.assertTrue(args.switch_params_array)
        from csharp_scalar_binding import ScalarSignature, select_overload
        bindings = ReceiverBindings((), external_types=metadata)
        exact = ScalarSignature(list(args), ['query', 'parameters'], [False, True], generic_arity=1, params=True)
        self.assertEqual(select_overload(args, [1], {1: exact}, bindings=bindings), 1)
        nonparams = ScalarSignature(list(args), ['query', 'parameters'], [False, False], generic_arity=1)
        self.assertIsNone(select_overload(args, [1], {1: nonparams}, bindings=bindings))
        for body in (
            'case 0: ' + call + ' StringBuilder[] values = {}; break;',
            'case 0: StringBuilder[] values = {}; break; case 1: ' + call + ' break;',
            positive.replace('StringBuilder[]', 'var'),
            positive.replace('StringBuilder[]', 'MissingType[]'),
            positive.replace('StringBuilder[]', 'StringBuilder[][]'),
            positive.replace('StringBuilder[]', 'StringBuilder[,]'),
            positive.replace('StringBuilder[] values = {}', 'StringBuilder[] values'),
            positive.replace('("query", values)', '("query", parameters: values)'),
            positive.replace('("query", values)', '("query", ref values)'),
            positive.replace('Fill<int>', 'Fill'),
            positive.replace(call, 'System.Action action = () => ' + call),
        ):
            with self.subTest(body=body):
                self.assertIsNone(infer(body))

    def test_open_caller_inherited_single_argument_requires_exact_closed_receiver_path(self):
        from csharp_scalar_binding import ScalarArguments, ScalarSignature, select_open_caller_single_argument
        kinds = {name: 'class' for name in ('N.Base', 'N.Source', 'N.Derived', 'N.Unrelated', 'N.Filter')}
        bindings = ReceiverBindings(kinds)
        bindings.kinds.update(kinds)
        bindings.classes.update(kinds)
        bindings.base_types.update(('N.Derived', 'N.Source'))
        bindings.bases.update({'N.Derived': ('N.Derived', 'global::N.Source'),
                               'N.Source': ('N.Source', 'global::N.Base')})
        args = ScalarArguments(['@global::N.Filter'], [None], ('!caller',))
        args.caller_generic_target = 'N.Derived'
        args.caller_generic_constraint = (0, 'class', False)
        signature = ScalarSignature(list(args), ['filter'], [True], generic_arity=1,
                                    constraints=[args.caller_generic_constraint])
        receiver = ('N.Derived', 'global::N.Derived')
        def choose(declaring='N.Source', ref=receiver, rows=None):
            rows = rows if rows is not None else {1: signature}
            return select_open_caller_single_argument(args, list(rows), rows, declaring, bindings, ref)
        self.assertEqual(choose(), 1)
        self.assertIsNone(choose(ref=None))
        self.assertIsNone(choose(ref=('N.Unrelated', 'global::N.Unrelated')))
        self.assertIsNone(choose('N.Unrelated'))
        self.assertIsNone(choose(rows={1: signature, 2: None}))
        self.assertIsNone(choose(rows={1: signature, 2: signature}))
        bindings.incomplete_type_bases.add('N.Base')
        self.assertIsNone(choose())
        bindings.incomplete_type_bases.clear()
        bindings.type_parameters['N.Base'] = ('T',)
        self.assertIsNone(choose())
        bindings.type_parameters.clear()
        bindings.bases['N.Source'] = ('N.Source', 'global::N.Unknown')
        self.assertIsNone(choose())


    def test_inferred_class_slot_method_generic_requires_exact_own_group_and_scope(self):
        import runpy
        root = Path(__file__).parent
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.assertEqual(run_case(root / 'tests/python-binding/inferred_class_slot_method_generic_guards.cs.fixture'), 6)


if __name__ == '__main__':
    unittest.main()
