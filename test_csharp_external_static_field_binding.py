"""Exact static initializer scope and ancestry proof."""
import test_csharp_external_method_binding as method_tests
from csharp_external_method_binding import bind_external_invocation, record_qualifier_namespaces
from csharp_external_source_property import record_source_class_inventory
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source
from test_csharp_external_catalog import fixture
import unittest


class StaticFieldTests(unittest.TestCase):
    def bind(self, source, *, graph=True, incomplete=False):
        raw = source.encode()
        codec, tree = parse_source(raw)
        bindings = ReceiverBindings(['Outer', 'Outer+Inner'], external_types={
            'Example.Thing': ('class', (), frozenset({'Read'})),
            'System.Int32': ('struct', (), frozenset()),
            'System.Object': ('class', (), frozenset()),
        })
        bindings.classes.update(('Outer','Outer+Inner'))
        bindings.external_qualifier_namespaces = set()
        aliases = bindings.aliases(tree, raw, codec)
        todo = [tree.root_node]
        calls=[]
        while todo:
            n = todo.pop()
            if n.type in ('namespace_declaration','file_scoped_namespace_declaration'):
                record_qualifier_namespaces(bindings,n,raw,codec)
            if n.type == 'class_declaration':
                name=n.child_by_field_name('name')
                owner='Outer+Inner' if raw[name.start_byte:name.end_byte] == b'Inner' else 'Outer'
                if any(c.type == 'base_list' for c in n.named_children):
                    bindings.base_types.add(owner)
                if any(c.type == 'type_parameter_list' for c in n.named_children):
                    bindings.type_parameters[owner] = ('T',)
                record_source_class_inventory(bindings,owner,n,raw,codec)
            if n.type=='invocation_expression':
                calls.append(n)
            todo.extend(n.named_children)
        catalog=method_tests.ExternalMethodBindingTests().make_catalog(data=fixture(static=True))
        catalog.catalog = {'QualifierHierarchy': {'Format':'ExternalClassHierarchy/v1','Names':['Thing'],
             'Owners': {'System.Object': {'Base':None,'DeclaredNames':[]}}}} if graph else {}
        if incomplete:
            bindings.external_source_class_names['Outer']=None
        results=[]
        for call in calls:
            field=call.parent
            while field and field.type!='variable_declarator':
                field=field.parent
            if field:
                results.append(bind_external_invocation(call,field,'Outer+Inner',raw,codec,bindings,aliases,catalog))
        return results

    def test_exact_nested_static(self):
        rows=self.bind('using Example; class Outer { class Inner { static int a=Thing.Read(((int)(byte)12)); }}')
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['MetadataToken'],0x06000002)

    def test_abstentions(self):
        for prefix, outer, inner, init in [
            ('using Example;', '', '', 'int a=Thing.Read(1);'),
            ('using Example;', 'int Thing;', '', 'static int a=Thing.Read(1);'),
            ('using Example;', '', 'int Thing;', 'static int a=Thing.Read(1);'),
            ('using Thing = Example.Thing;', '', '', 'static int a=Thing.Read(1);'),
            ('using Example; using static Example.Thing;', '', '', 'static int a=Thing.Read(1);'),
            ('using Example;', '', '', 'static int a=Thing.Read(1L);'),
            ('using Example;', '', '', 'static int a=Thing.Read(n);'),
            ('using Example;', '', '', 'static int a=1+Thing.Read(1);'),
            ('using Example;', '', '', 'static int a=Thing.Read(unchecked((byte)300));'),
            ('using Example; namespace Thing {}', '', '', 'static int a=Thing.Read(1);'),
        ]:
            src=f'{prefix} class Outer {{ {outer} class Inner {{ {inner} {init} }} }}'
            with self.subTest(src=src):
                self.assertTrue(self.bind(src))
                self.assertTrue(all(x is None for x in self.bind(src)))
        src='using Example; class Outer { class Inner { static int a=Thing.Read(1); }}'
        self.assertEqual(self.bind(src,graph=False),[None])
        self.assertEqual(self.bind(src,incomplete=True),[None])
        self.assertEqual(self.bind(src.replace('Outer {','Outer : Other {')),[None])
        self.assertEqual(self.bind(src.replace('Outer {','Outer<T> {')),[None])


if __name__=='__main__':
    unittest.main()
