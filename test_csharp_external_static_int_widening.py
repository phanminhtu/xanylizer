"""Narrow exact static small integral widening, never overload ranking."""
from copy import deepcopy
import unittest
from csharp_external_method_binding import bind_unique_static_int_widening, bind_external_scalar_method
import test_csharp_external_method_binding as method_tests
from test_csharp_external_catalog import fixture


class StaticIntWideningTests(unittest.TestCase):
    def test_unique_and_competing(self):
        catalog=method_tests.ExternalMethodBindingTests().make_catalog(data=fixture(static=True))
        rows=catalog.members('Example.Thing','Read')
        kwargs=(catalog,'Example.Thing','Read')
        for value in ('Byte','SByte','Int16','UInt16'):
            row=bind_unique_static_int_widening(*kwargs,('System.'+value,),rows)
            self.assertEqual(row['MetadataToken'],0x06000002)
        for value in ('Int32','Int64','UInt32','UInt64','Double','Single','String','Object','Char'):
            self.assertIsNone(bind_unique_static_int_widening(*kwargs,('System.'+value,),rows))
        for field,value in [('RequiredParameters',False),('Attribution','unverified'),
                            ('IsStatic',False),('MetadataOwner','Example.Other'),
                            ('MetadataName','Other'),('Kind','Property')]:
            changed=deepcopy(rows)
            changed[1][field]=value
            self.assertIsNone(bind_unique_static_int_widening(*kwargs,('System.Byte',),changed))
        for parameter in ('System.Int16','System.Int64','System.Object','System.Byte','System.String'):
            competing=deepcopy(rows[1])
            competing['ParameterTypes']=[parameter]
            self.assertIsNone(bind_unique_static_int_widening(*kwargs,('System.Byte',),rows+(competing,)))
        # Identity route remains independent.
        self.assertEqual(bind_external_scalar_method(*kwargs,('System.Int32',),static=True,proven_rows=rows)
                         ['MetadataToken'],0x06000002)

    def test_explicit_typed_value_and_qualifier(self):
        from csharp_external_method_binding import bind_external_invocation
        from csharp_receiver_binding import ReceiverBindings
        from csharp_syntax import parse_source
        catalog=method_tests.ExternalMethodBindingTests().make_catalog(data=fixture(static=True))
        def bind(body, prefix='using Example;', params='byte value'):
            raw=f'{prefix} class C {{ void Run({params}) {{ {body} }} }}'.encode()
            codec,tree=parse_source(raw)
            obj=('class',(),frozenset())+(None,)*12+(frozenset(),)
            bindings=ReceiverBindings(['C'],external_types={
                'Example.Thing':('class',(),frozenset({'Read'})), 'System.Int32':('struct',(),frozenset()),
                'System.Byte':('struct',(),frozenset()), 'System.Object':obj})
            bindings.classes.add('C')
            aliases=bindings.aliases(tree,raw,codec)
            pending=[tree.root_node]; call=method=None
            while pending:
                node=pending.pop()
                if node.type=='method_declaration': method=node
                if node.type=='invocation_expression' and b'Read' in raw[node.start_byte:node.end_byte]:
                    call=node
                pending.extend(node.named_children)
            return bind_external_invocation(call,method,'C',raw,codec,bindings,aliases,catalog)
        for body in ('Thing.Read(value);','Thing.Read((byte)1);',
                     'byte local=value; Thing.Read(local);'):
            with self.subTest(body=body):
                self.assertEqual(bind(body)['MetadataToken'],0x06000002)
        for body in ('Thing.Read((long)value);','Thing.Read(value+1L);',
                     'Thing.Read(unchecked((byte)300));','Thing.Read(arg: value);',
                     'Thing.Read(ref value);'):
            with self.subTest(body=body):
                self.assertIsNone(bind(body))
        self.assertIsNone(bind('Thing.Read(value);','using Thing = Example.Thing;'))


if __name__=='__main__':
    unittest.main()
