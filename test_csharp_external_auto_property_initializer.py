"""Exact static property qualifier in a direct ordinary auto-property initializer."""
import unittest
from csharp_syntax import parse_source
from csharp_external_method_binding import direct_auto_property_initializer


class AutoPropertyInitializerTests(unittest.TestCase):
    def shape(self, declaration):
        raw=f'class C {{ {declaration} }}'.encode()
        _,tree=parse_source(raw)
        prop=tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        pending=[prop]
        while pending:
            node=pending.pop()
            if node.type=='member_access_expression' and node.child_by_field_name('name') and raw[node.child_by_field_name('name').start_byte:node.child_by_field_name('name').end_byte]==b'Now':
                return direct_auto_property_initializer(node.child_by_field_name('expression'),prop)
            pending.extend(node.named_children)
        return False

    def test_whole_direct_auto_property_initializers(self):
        for declaration in (
            'public DateTime Date {get;set;}=DateTime.Now;',
            'public DateTime Date {get;private set;}=DateTime.Now;',
            'public static DateTime Date {get;}=DateTime.Now;',
            'public DateTime Date {get;init;}=DateTime.Now;',
        ):
            with self.subTest(declaration=declaration):
                self.assertTrue(self.shape(declaration))

    def test_other_contexts_abstain(self):
        for declaration in (
            'public DateTime Date => DateTime.Now;',
            'public DateTime Date { get { return DateTime.Now; } }',
            'public DateTime Date {get;set;}=(DateTime.Now);',
            'public int Date {get;set;}=DateTime.Now.Day;',
            'public DateTime Date {get;set;}=Helper(DateTime.Now);',
            'public object Date {get;set;}=new System.Func<DateTime>(()=>DateTime.Now);',
            'public DateTime Date=DateTime.Now;',
        ):
            with self.subTest(declaration=declaration):
                self.assertFalse(self.shape(declaration))


if __name__=='__main__': unittest.main()
