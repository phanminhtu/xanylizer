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
        method=next(n for n in node.child_by_field_name('body').named_children if n.type=='method_declaration' and raw[n.child_by_field_name('name').start_byte:n.child_by_field_name('name').end_byte]==b'Run')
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

    def test_this_base_parameter_explicit_and_inferred_local(self):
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
        self.assertEqual(uses,['Vendor.Widget']*5)

    def test_direct_source_field_getter_and_inherited_declaration(self):
        bound=self.bindings()
        self.record(bound,'Demo.Parent','class Parent : Widget { protected Child inherited; }')
        for owner,name in (('Demo.Child','field'),('Demo.Child','Property'),('Demo.Parent','inherited')):
            bound.scalar_members[(owner,name)]=('@global::Demo.Child',False,True,False,False,True)
        uses=self.uses(bound,'''partial class Child:Parent {
            Child field;
            Child Property => field;
            void Run() {
                field.Name = "a";
                this.field.Name = "b";
                Property.Name = "c";
                this.Property.Name = "d";
                inherited.Name = "e";
                this.inherited.Name = "f";
                var alias = this.field; alias.Name = "g";
            }
        }''')
        self.assertEqual(uses,['Vendor.Widget']*7)

    def test_source_member_receiver_hiding_and_readability_guards(self):
        def resolve(extra, parent_extra='', body='field.Name = "x";', row=None):
            bound=self.bindings()
            self.record(bound,'Demo.Parent','class Parent:Widget {'+parent_extra+'}')
            if parent_extra:
                bound.scalar_members[('Demo.Parent','field')]=('@global::Demo.Parent',False,True,False,False,True)
            if row is not None:
                bound.scalar_members[('Demo.Child','field')]=row
            return self.uses(bound,'class Child:Parent { '+extra+' void Run(){ '+body+' } }')
        ordinary=('@global::Demo.Parent',False,True,True,False,False)
        self.assertEqual(resolve('Child field;',row=ordinary),['Vendor.Widget'])
        self.assertEqual(resolve('Child field;',body='int field=0; _=field.Name;',row=ordinary),[None])
        self.assertEqual(resolve('Child field;',body='var alias=Get(); _=alias.Name;',row=ordinary),[None])
        self.assertEqual(resolve('Child field;',body='other.field.Name="x";',row=ordinary),[None])
        self.assertEqual(resolve('Child field {set{}}',row=('@global::Demo.Parent',False,False,True,False,False)),[None])
        self.assertEqual(resolve('static Child field;',row=('@global::Demo.Parent',True,True,True,False,False)),[None])
        self.assertEqual(resolve('private void field() {}', parent_extra='protected Child field;'),[None])
        self.assertEqual(resolve('Child field;',parent_extra='protected Child field;'),[None])

    def test_documentation_comments_are_not_declarations_or_shadow_proofs(self):
        bound=self.bindings()
        self.record(bound,'Demo.Parent',"""class Parent : Widget {
            /// <summary>Parent method.</summary>
            void Other() {}
        }""")
        self.record(bound,'Demo.Child',"""partial class Child {
            /// <summary>Designer field.</summary>
            Child field;
        }""")
        bound.scalar_members[('Demo.Child','field')]=('@global::Demo.Child',False,True,True,False,False)
        self.assertEqual(self.uses(bound,"""partial class Child:Parent {
            /// <summary>Initialization.</summary>
            void Run() { this.field.Name = "x"; this.Name = "y"; }
        }"""),['Vendor.Widget']*2)
        self.record(bound,'Demo.Child',"""partial class Child {
            /// <summary>Actual hidden member.</summary>
            private new string Name;
        }""")
        self.assertEqual(self.uses(bound,'partial class Child:Parent { void Run(){ this.field.Name = "x"; this.Name = "y"; } }'),
                         [None,None])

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

    def test_unqualified_method_source_shadow_and_implicit_this(self):
        def resolve(body, parent_body='', extra='', static=''):
            bound=self.bindings()
            self.record(bound,'Demo.Parent','class Parent:Widget {'+parent_body+'}')
            raw=f'class Child:Parent {{ {extra} {static} void Run() {{ {body} }} }}'.encode()
            codec,tree=parse_source(raw)
            node=tree.root_node.named_children[0]
            record_source_class_inventory(bound,'Demo.Child',node,raw,codec)
            method=next(n for n in node.child_by_field_name('body').named_children
                        if n.type=='method_declaration' and raw[n.child_by_field_name('name').start_byte:n.child_by_field_name('name').end_byte]==b'Run')
            pending=[method]
            while pending:
                n=pending.pop()
                if n.type=='invocation_expression':
                    fn=n.child_by_field_name('function')
                    if fn.type=='identifier' and raw[fn.start_byte:fn.end_byte]==b'Visit':
                        return source_external_property_owner(fn,method,'Demo.Child',raw,codec,bound,{},'Visit',implicit_this=True)
                pending.extend(n.named_children)
        self.assertEqual(resolve('Visit();'),'Vendor.Widget')
        for kwargs in ({'parent_body':'private void Visit() {}'}, {'extra':'public void Visit() {}'}, {'static':'static'}):
            self.assertIsNone(resolve('Visit();',**kwargs))
        self.assertIsNone(resolve('System.Action Visit = () => {}; Visit();'))
        self.assertIsNone(resolve('void Visit() {} Visit();'))
        self.assertIsNone(resolve('System.Action f = () => Visit();'))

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
