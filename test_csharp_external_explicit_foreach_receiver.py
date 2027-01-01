"""Static explicit foreach receiver types independent of collection shapes."""
import unittest

from csharp_external_foreach_receiver import exact_explicit_foreach_value
from csharp_external_property_binding import declared_external_receiver
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class ExplicitForeachReceiverTests(unittest.TestCase):
    def resolve(self,body,params='System.Collections.IEnumerable values, System.Collections.IEnumerable other'):
        raw=('namespace Sample { class C { void Run('+params+'){ '+body+' } } }').encode()
        codec,tree=parse_source(raw)
        metadata={
            'System.Object':('class',(),frozenset(),''),
            'Vendor.Widget':('class',('System.Object',),frozenset(),''),
            'System.Collections.IEnumerable':('interface',(),frozenset(),''),
        }
        bindings=ReceiverBindings(['Sample.C'],external_types=metadata)
        bindings.classes.add('Sample.C')
        aliases=bindings.aliases(tree,raw,codec)
        pending=[tree.root_node];result=[]
        while pending:
            item=pending.pop()
            if item.type=='member_access_expression':
                name=item.child_by_field_name('name')
                if name and raw[name.start_byte:name.end_byte]==b'Name':
                    receiver=item.child_by_field_name('expression')
                    method=item.parent
                    while method and method.type!='method_declaration':method=method.parent
                    value=exact_explicit_foreach_value(receiver,method,'Sample.C',raw,codec,bindings,aliases)
                    direct=declared_external_receiver(receiver,method,'Sample.C',raw,codec,bindings,aliases,allow_inferred=False)
                    result.append((value,direct))
            pending.extend(reversed(item.named_children))
        return result

    def test_explicit_static_type_non_generic_and_opaque_collection_shapes(self):
        for source in ('values','GetValues()','holder.Items','unknown'):
            with self.subTest(source=source):
                self.assertEqual(self.resolve(f'foreach(Vendor.Widget x in {source}) x.Name="x";'),
                                 [('@external::Vendor.Widget','Vendor.Widget')])
        self.assertEqual(self.resolve('foreach(Vendor.Widget outer in values) { foreach(Vendor.Widget inner in other) inner.Name="x"; }'),
                         [('@external::Vendor.Widget','Vendor.Widget')])
        self.assertEqual(self.resolve('foreach(Vendor.Widget outer in values) { foreach(Vendor.Widget inner in outer.Name) inner.Name="x"; }'),
                         [('@external::Vendor.Widget','Vendor.Widget')]*2)

    def test_mutation_shadow_and_opaque_scopes_abstain(self):
        for body in (
                'foreach(var x in values) x.Name="x";',
                'foreach(ref Vendor.Widget x in values) x.Name="x";',
                'await foreach(Vendor.Widget x in values) x.Name="x";',
                'foreach(Vendor.Widget x in values) { Mutate(ref x); x.Name="x"; }',
                'foreach(Vendor.Widget x in values) { x=null; x.Name="x"; }',
                'foreach(Vendor.Widget x in values) { System.Action a=()=>x.Name="x"; }',
                'foreach(Vendor.Widget x in values) { { Vendor.Widget x=null; x.Name="x"; } }',
                'foreach(Vendor.Widget x in values) { foreach(Vendor.Widget x in other) x.Name="x"; }',
                'foreach(Vendor.Widget x in values) { for(int i=0;i<1;i++) x.Name="x"; }',
                'foreach(Vendor.Widget x in x.Name) {}',
                'foreach(Vendor.Widget x in values) {} x.Name="x";',
                'foreach(Missing.Widget x in values) x.Name="x";'):
            with self.subTest(body=body):
                self.assertEqual(self.resolve(body),[(None,None)])

    def test_collection_reassignment_does_not_change_explicit_receiver_type(self):
        self.assertEqual(self.resolve('foreach(Vendor.Widget x in values) { values=other; x.Name="x"; }'),
                         [('@external::Vendor.Widget','Vendor.Widget')])


if __name__=='__main__':unittest.main()
