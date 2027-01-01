"""Complete source declaration and lexical receiver guards, no .NET required."""
import unittest

from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source
from csharp_external_source_property import record_source_class_inventory, source_external_property_owner


class ExternalSourcePropertyTests(unittest.TestCase):
    def bindings(self):
        bound=ReceiverBindings(['Demo.Child','Demo.Parent'],external_types={
            'Vendor.Widget':('class',('System.Object',),frozenset({'Name'}),''),
            'System.Object':('class',(),frozenset(),'')})
        bound.add_type('Demo.Parent','class',True,('Demo.Parent','external::Vendor.Widget'))
        bound.add_type('Demo.Child','class',True,('Demo.Child','global::Demo.Parent'))
        return bound

    def record(self,bound,owner,text):
        raw=text.encode()
        codec,tree=parse_source(raw)
        record_source_class_inventory(bound,owner,tree.root_node.named_children[0],raw,codec)

    def uses(self,bound,text):
        raw=text.encode()
        codec,tree=parse_source(raw)
        node=tree.root_node.named_children[0]
        record_source_class_inventory(bound,'Demo.Child',node,raw,codec)
        method=next(n for n in node.child_by_field_name('body').named_children if n.type=='method_declaration')
        pending=[method]; values=[]
        while pending:
            n=pending.pop()
            pending.extend(reversed(n.named_children))
            if n.type!='member_access_expression':
                continue
            name=n.child_by_field_name('name')
            if raw[name.start_byte:name.end_byte] != b'Name':
                continue
            receiver=n.child_by_field_name('expression')
            values.append(source_external_property_owner(receiver,method,'Demo.Child',raw,codec,bound,{},'Name'))
        return values

    def test_this_base_parameter_explicit_local_only(self):
        bound=self.bindings()
        self.record(bound,'Demo.Parent','class Parent : Widget {}')
        uses=self.uses(bound,'''class Child:Parent {
            void Run(Parent other) {
                this.Name = "a";
                base.Name = "b";
                other.Name = "c";
                Parent local = other;
                local.Name = "d";
                var inferred = other;
                inferred.Name = "e";
            }
        }''')
        self.assertEqual(uses,['Vendor.Widget']*4+[None])

    def test_complete_partial_names_block_source_hiding_but_base_skips_own(self):
        bound=self.bindings()
        self.record(bound,'Demo.Parent','class Parent : Widget {}')
        self.record(bound,'Demo.Child','partial class Child { private new string Name {get;set;} }')
        self.assertEqual(self.uses(bound,'partial class Child:Parent { void Run(){ this.Name = "x"; base.Name = "y"; } }'),
                         [None,'Vendor.Widget'])
        for body in ('private int Name;', 'public event System.Action Name;', 'public void Name() {}',
                     'public class Name {}','public event System.Action Name { add{} remove{} }'):
            with self.subTest(body=body):
                bound=self.bindings()
                self.record(bound,'Demo.Parent','class Parent : Widget { '+body+' }')
                self.assertEqual(self.uses(bound,'class Child:Parent { void Run(){ this.Name = "x"; base.Name = "y"; } }'),
                                 [None,None])

    def test_incomplete_scope_and_primary_constructor_abstain(self):
        bound=self.bindings()
        self.record(bound,'Demo.Parent','class Parent : Widget {}')
        self.record(bound,'Demo.Child','class Child(int x) : Parent {}')
        self.assertEqual(self.uses(bound,'class Child:Parent { void Run(){ this.Name = "x"; base.Name = "y"; } }'),
                         [None,None])
        bound=self.bindings()
        self.record(bound,'Demo.Parent','class Parent : Widget {}')
        self.assertEqual(self.uses(bound,'class Child:Parent { static void Run(){ this.Name = "x"; } }'),[None])
        bound=self.bindings()
        self.record(bound,'Demo.Parent','class Parent : Widget {}')
        self.assertEqual(self.uses(bound,'class Child:Parent { void Run(){ System.Action a = () => this.Name = "x"; } }'),[None])
        bound=self.bindings()
        self.record(bound,'Demo.Parent',r'class Parent : Widget { private int N\u0061me; }')
        self.assertEqual(self.uses(bound,'class Child:Parent { void Run(){ this.Name = "x"; base.Name = "y"; } }'),
                         [None,None])
        bound=self.bindings()
        self.record(bound,'Demo.Parent','class Parent : Widget {}')
        bound.incomplete_type_bases.add('Demo.Parent')
        self.assertEqual(self.uses(bound,'class Child:Parent { void Run(){ this.Name = "x"; base.Name = "y"; } }'),
                         [None,None])


if __name__=='__main__':unittest.main()
