"""Exact enum constants and only provably unambiguous byte literal narrowing."""
from copy import deepcopy
import unittest
from csharp_external_constructor_enum import bind_enum_constructor_rows
from csharp_external_constructor_binding import bind_external_constructor
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source,source_position


def domain(name,token,members):
    return {'TypeIdentity':{'MetadataOwner':name,'MetadataToken':token,'TypeKind':'enum','Attribution':'exact'},
            'Members':[{'Name':member,'MetadataToken':0x04000000+i+1} for i,member in enumerate(members)]}


class Catalog:
    catalog={'ConstructorEnumTypes':['Example.Style','Example.Unit']}
    def __init__(self):
        self.domains={'Example.Style':domain('Example.Style',0x02000001,['Bold','Regular']),
                      'Example.Unit':domain('Example.Unit',0x02000002,['Point'])}
        self.rows=[self.make(1,['System.String','System.Single','Example.Style','Example.Unit','System.Byte']),
                   self.make(2,['Example.Family','System.Single','Example.Style','Example.Unit','System.Byte'])]
    def make(self,token,args):
        return {'MetadataOwner':'Example.Font','MetadataName':'.ctor','Kind':'Method','Attribution':'exact',
                'Constructor':True,'RequiredParameters':True,'IsStatic':False,'ReturnType':'System.Void',
                'MetadataToken':0x06000000|token,'ParameterTypes':args,
                'NominalParameters':[i for i,n in enumerate(args) if n.startswith('Example.')],
                'ConstructorEnumParameters':[dict(self.domains[n],Index=i) for i,n in enumerate(args) if n in self.domains]}
    def members(self,owner,name):
        return tuple(r for r in self.rows if r['MetadataOwner']==owner and r['MetadataName']==name)


class ConstructorEnumTests(unittest.TestCase):
    def test_identity_and_constant_conversion(self):
        catalog=Catalog()
        actual=['System.String','System.Single','Example.Style','Example.Unit','System.Int32']
        values=[None]*4+[0]
        def bind():
            return bind_enum_constructor_rows(catalog.rows,'Example.Font',actual,values,catalog.domains)
        self.assertEqual(bind()['MetadataToken'],0x06000001)
        values[-1]=None
        self.assertIsNone(bind())
        actual[-1]='System.Byte'
        self.assertEqual(bind()['MetadataToken'],0x06000001)
        actual[-1]='System.Int32'; values[-1]=0
        competing=catalog.make(3,['System.String','System.Single','Example.Style','Example.Unit','System.Int32'])
        catalog.rows.append(competing)
        self.assertEqual(bind()['MetadataToken'],0x06000003)
        actual[-1]='System.Byte'
        self.assertEqual(bind()['MetadataToken'],0x06000001)
        # Same-arity competitor with a different converted formal is
        # conservatively blocking even when another identity favors row 1.
        catalog.rows[2]['ParameterTypes'][0]='Example.Family'
        catalog.rows[2]['NominalParameters'].insert(0,0)
        actual[-1]='System.Int32'
        self.assertIsNone(bind())

    def test_unknown_formal_and_competition_abstain(self):
        catalog=Catalog()
        actual=['System.String','System.Single','Example.Style','Example.Unit','System.Byte']
        for key,value in [('RequiredParameters',False),('Attribution','unknown'),('IsStatic',True)]:
            changed=deepcopy(catalog.rows)
            changed[1][key]=value
            self.assertIsNone(bind_enum_constructor_rows(changed,'Example.Font',actual,[None]*5,catalog.domains))
        changed=deepcopy(catalog.rows)
        changed[1]['ConstructorEnumParameters'].pop()
        self.assertIsNone(bind_enum_constructor_rows(changed,'Example.Font',actual,[None]*5,catalog.domains))
        duplicate=deepcopy(catalog.rows)
        duplicate.append(deepcopy(duplicate[0]))
        self.assertIsNone(bind_enum_constructor_rows(duplicate,'Example.Font',actual,[None]*5,catalog.domains))

    def bind(self,expr,prefix='using Example;',params=''):
        raw=f'{prefix} class C {{ void M({params}) {{ var x={expr}; }} }}'.encode()
        codec,tree=parse_source(raw)
        obj=('class',(),frozenset())+(None,)*12+(frozenset(),)
        bindings=ReceiverBindings(['C'],external_types={
            'System.Object':obj,'System.Byte':('struct',(),frozenset()),
            'Example.Font':('class',(),frozenset()),'Example.Family':('class',(),frozenset()),
            'Example.Style':('struct',('System.Enum',),frozenset({'Bold','Regular'})),
            'Example.Unit':('struct',('System.Enum',),frozenset({'Point'}))})
        bindings.classes.add('C')
        aliases=bindings.aliases(tree,raw,codec)
        stack=[tree.root_node]; method=creation=None
        while stack:
            node=stack.pop()
            if node.type=='method_declaration':method=node
            if node.type=='object_creation_expression':creation=node
            stack.extend(node.named_children)
        bound=bind_external_constructor(creation,method,'C',raw,codec,bindings,aliases,Catalog())
        if bound:
            row,anchor=bound
            self.assertEqual(raw[anchor.start_byte:anchor.end_byte],b'new')
            return row
        return None

    def test_source_exact_and_negative_qualifiers(self):
        for expr in ('new Font("x",9F,Style.Bold,Unit.Point,0)',
                     'new Font("x",9F,Style.Bold,Unit.Point,((byte)(0)))',
                     'new Font("x",9F,global::Example.Style.Bold,global::Example.Unit.Point,0)'):
            with self.subTest(expr=expr):
                self.assertEqual(self.bind(expr)['MetadataToken'],0x06000001)
        for expr in ('new Font("x",9F,Style.Unknown,Unit.Point,0)',
                     'new Font("x",9F,Style.Bold,Unit.Point,256)',
                     'new Font("x",9,Style.Bold,Unit.Point,0)',
                     'new Font("x",9F,Style.Bold,Unit.Point,1+2)',
                     'new Font("x",9F,Style.Bold,Unit.Point,ref value)'):
            with self.subTest(expr=expr):
                self.assertIsNone(self.bind(expr))
        self.assertIsNone(self.bind('new Font("x",9F,Alias.Bold,Unit.Point,0)',
                                    prefix='using Example; using Alias=Example.Style;'))
        self.assertIsNone(self.bind('new Font("x",9F,Style.Bold,Unit.Point,0)',params='Example.Style Style'))


if __name__=='__main__':unittest.main()
