"""Exact opt-in closed generic indexer PropertyDef and scalar key substitution."""
from copy import deepcopy
import os
from pathlib import Path
import unittest

from csharp_external_catalog import external_member_catalog
from csharp_external_generic_indexer_binding import bind_external_generic_indexer,bind_external_generic_scalar_indexer
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source

LIST='System.Collections.Generic.List'+chr(96)+'1'
DICT='System.Collections.Generic.Dictionary'+chr(96)+'2'
class CatalogView:
    def __init__(self,members=None):
        self.catalog={'Indexers':True,'GenericIndexers':True,'Members':members if members is not None else []}
    def members(self,owner,name):
        return tuple(r for r in self.catalog['Members'] if (r['MetadataOwner'],r['MetadataName'])==(owner,name))


def member(owner,token,args,slots,result,return_slot,arity=1):
    return {'MetadataOwner':owner,'MetadataName':'Item','Kind':'Property','MetadataToken':token,
            'ParameterTypes':list(args),'OwnerParameterSlots':list(slots),'ReturnType':result,'OwnerReturnSlot':return_slot,
            'GenericIndexer':True,'Indexer':True,'RequiredParameters':True,'NominalParameters':[],
            'GenericOwnerArity':arity,'DeclaringTypeToken':0x02000001,'IsStatic':False,'Attribution':'exact','SetterIsPublic':True}


class GenericIndexerTests(unittest.TestCase):
    def setUp(self):
        self.catalog=CatalogView([member(LIST,0x17000001,['System.Int32'],[None],'!0',0),
                                  member(DICT,0x17000002,['!0'],[0],'!1',1,2)])
        self.bindings=ReceiverBindings(['C','Model'],external_types={LIST:('class',(),frozenset()),
            DICT:('class',(),frozenset()),'System.Int32':('struct',(),frozenset()),
            'System.String':('class',(),frozenset()),'System.Object':('class',(),frozenset())})

    def test_exact_substituted_scalar_keys_and_result_slot(self):
        self.assertEqual(bind_external_generic_scalar_indexer(self.catalog,LIST,('global::Model',),('#int',),'Read')['MetadataToken'],0x17000001)
        self.assertEqual(bind_external_generic_scalar_indexer(self.catalog,DICT,('#string','global::Model'),('#string',),'Write')['MetadataToken'],0x17000002)
        for key in ('#int','global::Model','#object'):
            self.assertIsNone(bind_external_generic_scalar_indexer(self.catalog,DICT,('#string','global::Model'),(key,),'Read'))
        self.assertIsNone(bind_external_generic_scalar_indexer(self.catalog,DICT,('global::Model','#int'),('global::Model',),'Read'))
        self.assertIsNone(bind_external_generic_scalar_indexer(self.catalog,LIST,('!0',),('#int',),'Read'))
        bad=deepcopy(self.catalog);bad.catalog['Members'][0]['SetterIsPublic']=False
        self.assertIsNotNone(bind_external_generic_scalar_indexer(bad,LIST,('#int',),('#int',),'Read'))
        self.assertIsNone(bind_external_generic_scalar_indexer(bad,LIST,('#int',),('#int',),'Write'))

    def bind(self,body,params='List<Model> a, List<int> b, Dictionary<string,Model> d, Model item, int n, string key',generic=''):
        raw=f'using System.Collections.Generic; class Model {{}} class C {{ void Build{generic}({params}) {{ {body} }} }}'.encode()
        codec,tree=parse_source(raw)
        aliases=self.bindings.aliases(tree,raw,codec);pending=[tree.root_node];method=None;node=None
        while pending:
            item=pending.pop()
            if item.type=='method_declaration':method=item
            if item.type=='element_access_expression':node=item
            pending.extend(item.named_children)
        result=bind_external_generic_indexer(node,method,'C',raw,codec,self.bindings,aliases,self.catalog)
        if result:
            row,operation,anchor=result
            self.assertEqual(anchor,node)
            return row['MetadataToken'],operation
        return None

    def test_explicit_closed_receiver_anchor_and_operation(self):
        for body,expected in [('var x=a[0];',(0x17000001,'Read')),('a[n]=item;',(0x17000001,'Write')),
                              ('b[0]++;',(0x17000001,'ReadWrite')),('var x=d[key];',(0x17000002,'Read')),
                              ('d["x"]=item;',(0x17000002,'Write')),
                              ('var z=new List<int>(); var n=z[0];',(0x17000001,'Read'))]:
            with self.subTest(body=body):self.assertEqual(self.bind(body),expected)
        for body in ('var x=a[1L];','var x=d[item];','var x=a?[0];','var x=(a)[0];','var x=a[0].Property=1;',
                     'var x=d[null];','var x=a[0,1];'):
            with self.subTest(body=body):self.assertIsNone(self.bind(body))
        self.assertIsNone(self.bind('var x=a[0];',params='List<T> a',generic='<T>'))
        self.assertIsNone(self.bind('var x=d[item];',params='Dictionary<Model,int> d, Model item'))

    def test_nonshadowing_loops_and_reference_slot_write_receiver(self):
        self.bindings.add_type('Model','class',False,None)
        self.assertEqual(self.bind('for(int i=0;i<1;i++){ a[i].Value=1; }'),(0x17000001,'Read'))
        self.assertEqual(self.bind('for(int i=0;i<1;i++){ a[i]=item; }'),(0x17000001,'Write'))
        self.assertEqual(self.bind('a[0].Value=1;'),(0x17000001,'Read'))
        self.assertIsNone(self.bind('b[0].Value=1;'))  # no reference-class slot
        self.assertIsNone(self.bind('System.Action f=()=>a[0].Value=1;'))
        self.assertIsNone(self.bind('for(int i=0;i<1;i++){ var x=a[i+1]; }'))

    def test_malformed_slot_group_abstains(self):
        for key,value in (('OwnerParameterSlots',[0]),('OwnerReturnSlot',1),('GenericIndexer',False),
                          ('ReturnType','!!0'),('GenericOwnerArity',2),('DeclaringTypeToken',0x06000001)):
            bad=deepcopy(self.catalog);bad.catalog['Members'][0][key]=value
            self.assertIsNone(bind_external_generic_scalar_indexer(bad,LIST,('#int',),('#int',),'Read'))
        duplicate=deepcopy(self.catalog)
        duplicate.catalog['Members'].append(member(LIST,0x17000003,['!0'],[0],'!0',0))
        self.assertIsNone(bind_external_generic_scalar_indexer(duplicate,LIST,('#int',),('#int',),'Read'))

    def test_genuine_list_dictionary_indexer_metadata(self):
        for variable in ('XANY_GENERIC_INDEXER_NET48_REFERENCE','XANY_GENERIC_INDEXER_NET9_REFERENCE'):
            value=os.environ.get(variable)
            if not value:continue
            with self.subTest(variable=variable):
                request={LIST:['Item'],DICT:['Item']}
                with self.assertRaises(ValueError):
                    external_member_catalog([{'FullPath':value}],Path('Fixture.csproj'),request,indexers=True)
                result=external_member_catalog([{'FullPath':value}],Path('Fixture.csproj'),request,generic_indexers=True)
                self.assertTrue(result['GenericIndexers'] and result['Indexers']);self.assertFalse(result['Unresolved'])
                rows={r['MetadataOwner']:r for r in result['Members']}
                self.assertEqual(len(rows),2)
                self.assertEqual((rows[LIST]['ParameterTypes'],rows[LIST]['OwnerReturnSlot']),(['System.Int32'],0))
                self.assertEqual((rows[DICT]['ParameterTypes'],rows[DICT]['OwnerReturnSlot']),(['!0'],1))
                self.assertEqual(rows[DICT]['DocumentationId'],'P:'+DICT+'.Item('+chr(96)+'0)')
                self.assertTrue(all(r['DeclaringTypeToken']>>24==2 and r['MetadataToken']>>24==0x17 and
                                    r['GetterMetadataToken']>>24==6 and r['SetterMetadataToken']>>24==6 for r in rows.values()))

if __name__=='__main__':unittest.main()
