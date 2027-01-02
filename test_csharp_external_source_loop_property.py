"""Source-to-CLR property receiver in exact ordinary outer loop scopes."""
import unittest
from csharp_external_source_property import record_source_class_inventory, source_external_property_owner
from csharp_syntax import parse_source
import test_csharp_external_source_property as helpers


class SourceLoopPropertyTests(unittest.TestCase):
    def resolve(self, content):
        helper=helpers.ExternalSourcePropertyTests()
        bound=helper.bindings()
        helper.record(bound,'Demo.Parent','class Parent : Widget {}')
        raw=f'class Child:Parent {{ Parent field; void Run(Parent param,int[] values) {{ {content} }} }}'.encode()
        codec,tree=parse_source(raw); node=tree.root_node.named_children[0]
        record_source_class_inventory(bound,'Demo.Child',node,raw,codec)
        bound.scalar_members[('Demo.Child','field')]=('@global::Demo.Parent',False,True,False,False,False)
        method=next(n for n in node.child_by_field_name('body').named_children if n.type=='method_declaration')
        pending=[method];result=[]
        while pending:
            n=pending.pop();pending.extend(reversed(n.named_children))
            if n.type=='member_access_expression' and raw[n.child_by_field_name('name').start_byte:n.child_by_field_name('name').end_byte]==b'Name':
                result.append(source_external_property_owner(n.child_by_field_name('expression'),method,'Demo.Child',raw,codec,bound,{},'Name',allow_outer_loop=True,allow_foreach_header=True))
        return result

    def test_ordinary_fields_parameters_locals_and_header(self):
        for content in (
            'for(int i=0;i<1;i++) _=field.Name;',
            'foreach(var i in values) _=field.Name;',
            'foreach(var i in values) _=param.Name;',
            'Parent local=param;for(int i=0;i<1;i++) _=local.Name;',
            'foreach(var i in field.Name) {}',
        ):
            with self.subTest(content=content):self.assertEqual(self.resolve(content),['Vendor.Widget'])

    def test_unknown_or_shadowed_scopes_abstain(self):
        for content in (
            'foreach(var field in values) _=field.Name;',
            'for(int field=0;field<1;field++) _=field.Name;',
            'foreach(var i in values) { System.Action cb=()=>{_=field.Name;}; }',
            'foreach(var (a,b) in values) _=field.Name;',
            'for(int i=0;i<field.Name;i++) {}',
        ):
            with self.subTest(content=content):self.assertEqual(self.resolve(content),[None])


if __name__=='__main__':unittest.main()
