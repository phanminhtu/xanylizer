"""Exact CLI interface cast receiver, not inferred dynamic or nominal runtime type."""
from copy import deepcopy
import unittest
from csharp_external_method_binding import bind_external_invocation
from csharp_external_source_property import record_source_class_inventory
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class Catalog:
    catalog = {'QualifierHierarchy': {'Format':'ExternalClassHierarchy/v1','Names':['Example'],
                'Owners':{'System.Object':{'Base':None,'DeclaredNames':[]}}}}
    rows = [{'MetadataOwner':'Example.Interface','MetadataName':'Init','Kind':'Method',
             'Attribution':'exact','RequiredParameters':True,'ReturnType':'System.Void',
             'ParameterTypes':[], 'IsStatic':False,'MetadataToken':0x06000001}]
    def members(self, owner,name):
        return tuple(r for r in self.rows if r['MetadataOwner']==owner and r['MetadataName']==name)


class InterfaceCastTests(unittest.TestCase):
    def bind(self, body, params='object item', prefix='', bases=(), mutate=None, source_types=(), generic=''):
        raw=f'{prefix} class C {{ void Run{generic}({params}) {{ {body} }} }}'.encode()
        codec,tree=parse_source(raw)
        obj=('class',(),frozenset())+(None,)*12+(frozenset(),)
        bindings=ReceiverBindings(['C',*source_types],external_types={
            'Example.Interface':('interface',tuple(bases),frozenset({'Init'})),
            'System.Object':obj})
        bindings.classes.add('C')
        bindings.external_qualifier_namespaces=set()
        aliases=bindings.aliases(tree,raw,codec)
        stack=[tree.root_node]; method=call=None
        while stack:
            n=stack.pop()
            if n.type=='class_declaration':
                record_source_class_inventory(bindings,'C',n,raw,codec)
            if n.type=='method_declaration':
                method=n
            if n.type=='invocation_expression' and b'.Init(' in raw[n.start_byte:n.end_byte]:
                call=n
            stack.extend(n.named_children)
        catalog=Catalog()
        if mutate:
            catalog.rows=deepcopy(catalog.rows)
            mutate(catalog.rows)
        return bind_external_invocation(call,method,'C',raw,codec,bindings,aliases,catalog)

    def test_exact(self):
        for expression in ('((Example.Interface)(item)).Init();',
                           '((global::Example.Interface)item).Init();'):
            self.assertEqual(self.bind(expression)['MetadataToken'],0x06000001)
        self.assertEqual(self.bind('((global::Example.Interface)item).Init();',
                                   prefix='using Example = Other;')['MetadataToken'],0x06000001)
        self.assertIsNone(self.bind('((Example.Interface)item).Init();',prefix='using Example = Other;'))

    def test_abstentions(self):
        expression='((Example.Interface)item).Init();'
        for case in ('((Example.Interface)Create()).Init();',
                     '((Example.Interface)item).Init(1);',
                     '((Example.Interface)item).Init<string>();',
                     '((Interface)item).Init();',
                     '((Example.Interface)unknown).Init();'):
            with self.subTest(case=case):
                self.assertIsNone(self.bind(case))
        self.assertIsNone(self.bind(expression,params='dynamic item'))
        self.assertIsNone(self.bind(expression,bases=('Example.Parent',)))
        self.assertIsNone(self.bind(expression,source_types=('C+Example',)))
        self.assertIsNone(self.bind(expression,generic='<Example>'))
        for key,value in (('RequiredParameters',False),('IsStatic',True),('ReturnType','System.Int32'),
                          ('Attribution','candidate')):
            with self.subTest(key=key):
                self.assertIsNone(self.bind(expression, mutate=lambda rows:rows[0].update({key:value})))
        self.assertIsNone(self.bind(expression,mutate=lambda rows:rows.append(deepcopy(rows[0]))))


if __name__=='__main__':
    unittest.main()
