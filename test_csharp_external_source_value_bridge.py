"""An independently declared source value can supply an exact CLR receiver."""
import unittest
from csharp_external_source_property import record_source_class_inventory
from csharp_external_property_binding import declared_external_receiver
from csharp_syntax import parse_source
from csharp_receiver_binding import ReceiverBindings


class SourceValueBridgeTests(unittest.TestCase):
    def model(self, declaration, body, row=None, own_fields=None, opaque=False):
        bound = ReceiverBindings(['Demo.Owner', 'Demo.Target'], external_types={
            'Vendor.Layout': ('class', (), frozenset(), ''),
            'System.Object': ('class', (), frozenset(), ''),
        })
        bound.add_type('Demo.Owner','class',False,None)
        bound.add_type('Demo.Target','class',False,None)
        source = ('class Target { '+declaration+' }').encode()
        codec,tree = parse_source(source)
        record_source_class_inventory(bound,'Demo.Target',tree.root_node.named_children[0],source,codec)
        if opaque:
            bound.external_source_class_names['Demo.Target']=None
        if row:
            bound.scalar_members[('Demo.Target','Layout')]=row
        source = ('class Owner { Target grid; void Run(Target target) { '+body+' } }').encode()
        codec,tree = parse_source(source)
        node=tree.root_node.named_children[0]
        record_source_class_inventory(bound,'Demo.Owner',node,source,codec)
        bound.scalar_members[('Demo.Owner','grid')]=('@global::Demo.Target',False,True,False,False,False)
        method=next(n for n in node.child_by_field_name('body').named_children if n.type=='method_declaration')
        pending=[method]; results=[]
        while pending:
            item=pending.pop();pending.extend(reversed(item.named_children))
            if item.type=='member_access_expression' and source[item.child_by_field_name('name').start_byte:item.child_by_field_name('name').end_byte]==b'Layout':
                results.append(declared_external_receiver(item,method,'Demo.Owner',source,codec,bound,{}))
        return results

    def test_source_value_exact_ordinary_roots(self):
        row=('@external::Vendor.Layout',False,True,True,False,False)
        self.assertEqual(self.model('public Vendor.Layout Layout => null;',
                         '_=target.Layout; _=grid.Layout; _=this.grid.Layout; Demo.Target local=target; _=local.Layout;',row),
                         ['Vendor.Layout']*4)

    def test_unreadable_opaque_inaccessible_or_competing_abstain(self):
        good=('@external::Vendor.Layout',False,True,True,False,False)
        for declaration,row,opaque,body in (
            ('public Vendor.Layout Layout => null;',good,True,'_=grid.Layout;'),
            ('private Vendor.Layout Layout => null;',('@external::Vendor.Layout',False,True,False,False,False),False,'_=grid.Layout;'),
            ('public static Vendor.Layout Layout => null;',('@external::Vendor.Layout',True,True,True,False,False),False,'_=grid.Layout;'),
            ('public Vendor.Layout Layout {set{}}',('@external::Vendor.Layout',False,False,True,False,False),False,'_=grid.Layout;'),
            ('public Vendor.Layout Layout => null;',good,False,'int grid=0; _=grid.Layout;'),
            ('public Vendor.Layout Layout => null;',good,False,'var alias=target; _=alias.Layout;'),
            ('public Vendor.Layout Layout => null;',good,False,'System.Action action=()=>{_=grid.Layout;};'),
        ):
            with self.subTest(declaration=declaration,body=body):
                self.assertEqual(self.model(declaration,body,row,opaque=opaque),[None])


if __name__=='__main__': unittest.main()
