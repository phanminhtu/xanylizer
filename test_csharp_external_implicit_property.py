"""Unqualified inherited properties only in ordinary chain receiver roles."""
import unittest
from csharp_external_implicit_property import implicit_property_owner
from csharp_external_source_property import record_source_class_inventory
from csharp_syntax import parse_source
import test_csharp_external_source_property as helpers


class ImplicitPropertyTests(unittest.TestCase):
    def resolve(self,content,*,parent_extra='',prefix='',static=False,unknown=False,source_type_collision=False):
        helper=helpers.ExternalSourcePropertyTests(); bound=helper.bindings()
        helper.record(bound,'Demo.Parent','class Parent : Widget {'+parent_extra+'}')
        if unknown:
            bound.external_source_class_names['Demo.Parent']=None
        if source_type_collision:
            bound.simple_type_names.add('Name')
        raw=(prefix+' class Child:Parent { '+('static ' if static else '')+'void Run(int[] values) { '+content+' } }').encode()
        codec,tree=parse_source(raw); node=next(c for c in tree.root_node.named_children if c.type=='class_declaration')
        record_source_class_inventory(bound,'Demo.Child',node,raw,codec)
        aliases=bound.aliases(tree,raw,codec)
        method=next(n for n in node.child_by_field_name('body').named_children if n.type=='method_declaration')
        pending=[method]; result=[]
        while pending:
            n=pending.pop();pending.extend(reversed(n.named_children))
            if n.type=='identifier' and raw[n.start_byte:n.end_byte]==b'Name':
                result.append(implicit_property_owner(n,method,'Demo.Child',raw,codec,bound,aliases,'Name'))
        return result

    def test_chain_receiver_and_ordinary_loop(self):
        for content in ('_=Name.Length;','_=Name[0];','for(int i=0;i<1;i++) _=Name.Length;','foreach(var i in values) _=Name.Length;'):
            with self.subTest(content=content):self.assertEqual(self.resolve(content),['Vendor.Widget'])

    def test_standalone_type_shadows_opaque_scopes(self):
        for content,kwargs in (
            ('_=Name;',{}),('Name();',{}),('int Name=0;_=Name.Length;',{}),
            ('_=Name.Length;',{'parent_extra':'int Name;'}),('_=Name.Length;',{'unknown':True}),
            ('_=Name.Length;',{'source_type_collision':True}),('_=Name.Length;',{'static':True}),
            ('_=Name.Length;',{'prefix':'using Name = Vendor.Widget;'}),
            ('System.Action fn=()=>{_=Name.Length;};',{}),
            ('_=new Other { Name=1 };',{}),
        ):
            with self.subTest(content=content,kwargs=kwargs):self.assertTrue(all(x is None for x in self.resolve(content,**kwargs)))


if __name__=='__main__':unittest.main()
