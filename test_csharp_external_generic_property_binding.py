"""Exact closed generic external scalar property proof, opt-in only."""
from copy import deepcopy
import os
from pathlib import Path
import unittest

from csharp_external_catalog import external_member_catalog
from csharp_external_generic_property_binding import bind_external_generic_property,closed_generic_owner,exact_source_generic_slot
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source

LIST='System.Collections.Generic.List'+chr(96)+'1'
class CatalogView:
    def __init__(self,members=None):
        self.catalog={'GenericProperties':True,'Members':members if members is not None else []}
    def members(self,owner,name):
        return tuple(r for r in self.catalog['Members'] if (r['MetadataOwner'],r['MetadataName'])==(owner,name))


def member(name,token):
    return {'MetadataOwner':LIST,'MetadataName':name,'Kind':'Property','MetadataToken':token,
            'GenericOwnerArity':1,'DeclaringTypeToken':0x02000001,'ParameterTypes':[],
            'ReturnType':'System.Int32','IsStatic':False,'Attribution':'exact','SetterIsPublic':name=='Capacity'}


class GenericPropertyTests(unittest.TestCase):
    def setUp(self):
        self.catalog=CatalogView([member('Count',0x17000001),member('Capacity',0x17000002)])
        self.bindings=ReceiverBindings(['C','Model'],external_types={LIST:('class',(),frozenset({'Count','Capacity'})),
             'System.Int32':('struct',(),frozenset()),'System.String':('class',(),frozenset()),
             'Example.Value':('class',(),frozenset())})
    def test_closed_argument_proof(self):
        for arg in ('#int','global::Model','external::Example.Value'):
            self.assertEqual(closed_generic_owner('@external::'+LIST+'<'+arg+'>',self.bindings),(LIST,1))
        for arg in ('!T','#dynamic','#int?','global::Missing','external::Missing','external::'+LIST+'<#int>','#int[]'):
            self.assertIsNone(closed_generic_owner('@external::'+LIST+'<'+arg+'>',self.bindings))

    def test_nested_source_slots_require_lexical_visibility_and_complete_ancestry(self):
        types=['Outer','Outer+Datum','Outer+Public','Other','Generic','Generic+Datum','Missing+Datum']
        bound=ReceiverBindings(types,external_types={LIST:('class',(),frozenset())})
        for name in types:
            bound.add_type(name,'class',False,None,modifiers=('public',) if name=='Outer+Public' else (),
                           parameters=('T',) if name=='Generic' else ())
        self.assertEqual(exact_source_generic_slot('global::Outer.Datum',bound,'Outer'),'global::Outer+Datum')
        self.assertEqual(exact_source_generic_slot('global::Outer+Datum',bound,'Outer'),'global::Outer+Datum')
        self.assertIsNone(exact_source_generic_slot('global::Outer.Datum',bound,'Other'))
        self.assertEqual(exact_source_generic_slot('global::Outer.Public',bound,'Other'),'global::Outer+Public')
        self.assertIsNone(exact_source_generic_slot('global::Generic.Datum',bound,'Generic'))
        self.assertIsNone(exact_source_generic_slot('global::Missing.Datum',bound,'Missing'))
        value='@external::'+LIST+'<global::Outer.Datum>'
        self.assertEqual(closed_generic_owner(value,bound,caller='Outer'),(LIST,1))
        self.assertIsNone(closed_generic_owner(value,bound,caller='Other'))

    def bind(self,body,params='List<int> a, List<Model> b',generic=''):
        raw=f'using System.Collections.Generic; class Model {{}} class C {{ void Build{generic}({params}) {{ {body} }} }}'.encode()
        codec,tree=parse_source(raw)
        aliases=self.bindings.aliases(tree,raw,codec);pending=[tree.root_node];method=None;access=None
        while pending:
            node=pending.pop()
            if node.type=='method_declaration':method=node
            if node.type=='member_access_expression' and node.child_by_field_name('name') and raw[node.child_by_field_name('name').start_byte:node.child_by_field_name('name').end_byte] in (b'Count',b'Capacity'):
                access=node
            pending.extend(node.named_children)
        result=bind_external_generic_property(access,method,'C',raw,codec,self.bindings,aliases,self.catalog)
        return (result[0]['MetadataToken'],result[1]) if result else None

    def test_closed_parameter_explicit_local_and_new_var(self):
        for body,expected in [('var x=a.Count;',(0x17000001,'Read')),('var x=b.Count;',(0x17000001,'Read')),
                              ('List<int> local=a; local.Capacity=2;',(0x17000002,'Write')),
                              ('var z=new List<string>(); z.Capacity+=2;',(0x17000002,'ReadWrite'))]:
            with self.subTest(body=body):self.assertEqual(self.bind(body),expected)
        for body in ('a.Count=1;','var z=Get(); var n=z.Count;','var z=new List<int>(); z=new List<int>(); var n=z.Count;',
                     'var z=new List<List<int>>(); var n=z.Count;','var n=(a).Count;','var n=a?.Count;'):
            with self.subTest(body=body):self.assertIsNone(self.bind(body))
        self.assertIsNone(self.bind('var n=a.Count;',params='List<T> a',generic='<T>'))
        self.assertIsNone(self.bind('var n=a.Count;',params='ref List<int> a'))

    def test_malformed_generic_declaration_proof_rejected(self):
        for field,value in (('GenericOwnerArity',2),('DeclaringTypeToken',0x06000001),
                             ('ReturnType','!T'),('ParameterTypes',['System.Int32']),('IsStatic',True)):
            original=deepcopy(self.catalog.catalog)
            self.catalog.catalog['Members'][0][field]=value
            self.assertIsNone(self.bind('var n=a.Count;'))
            self.catalog.catalog=original
        self.catalog.catalog['GenericProperties']=False
        self.assertIsNone(self.bind('var n=a.Count;'))

    def test_genuine_list_definition_metadata_when_supplied(self):
        for variable in ('XANY_GENERIC_PROPERTY_NET48_REFERENCE','XANY_GENERIC_PROPERTY_NET9_REFERENCE'):
            value=os.environ.get(variable)
            if not value:continue
            with self.subTest(variable=variable):
                request={LIST:['Count','Capacity']}
                with self.assertRaises(ValueError):
                    external_member_catalog([{'FullPath':value}],Path('Fixture.csproj'),request)
                result=external_member_catalog([{'FullPath':value}],Path('Fixture.csproj'),request,generic_properties=True)
                self.assertTrue(result['GenericProperties']);self.assertFalse(result['Unresolved'])
                self.assertEqual(len(result['Members']),2)
                self.assertEqual({r['DocumentationId'] for r in result['Members']},{'P:'+LIST+'.Count','P:'+LIST+'.Capacity'})
                self.assertTrue(all(r['GenericOwnerArity']==1 and r['DeclaringTypeToken']>>24==2 and
                                    r['MetadataToken']>>24==0x17 and r['ReturnType']=='System.Int32' for r in result['Members']))
                self.assertEqual({r['MetadataName']:r['SetterIsPublic'] for r in result['Members']},{'Count':None,'Capacity':True})

if __name__=='__main__':unittest.main()
