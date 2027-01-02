"""Bounded exact direct CLR indexers; no default source edge changes."""
from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest

from csharp_external_catalog import external_member_catalog
from csharp_external_indexer_binding import bind_external_scalar_indexer, bind_external_indexer
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source, source_position


class CatalogView:
    def __init__(self,members=None):
        self.catalog={'Indexers':True,'Members':members if members is not None else []}
    def members(self,owner,name):
        return tuple(r for r in self.catalog['Members'] if (r['MetadataOwner'],r['MetadataName'])==(owner,name))


def member(owner,token,args,nominal=(),setter=True):
    return {'MetadataOwner':owner,'MetadataName':'Item','Kind':'Property','MetadataToken':token,
            'ParameterTypes':list(args),'NominalParameters':list(nominal),'ReturnType':'System.Int32',
            'RequiredParameters':True,'Indexer':True,'Attribution':'exact','IsStatic':False,
            'SetterIsPublic':setter}


class IndexerTests(unittest.TestCase):
    def setUp(self):
        self.catalog=CatalogView([member('Example.Map',0x17000001,['System.Int32']),
                                  member('Example.Map',0x17000002,['System.String']),
                                  member('Example.Map',0x17000003,['Example.Key'],[0])])
    def test_exact_keys_and_operation(self):
        for typ,token in [('System.Int32',0x17000001),('System.String',0x17000002)]:
            for operation in ('Read','Write','ReadWrite'):
                self.assertEqual(bind_external_scalar_indexer(self.catalog,'Example.Map',[typ],operation)['MetadataToken'],token)
        for args in (None,[],['Example.Key'],['System.Int64'],['System.Int32','System.Int32']):
            self.assertIsNone(bind_external_scalar_indexer(self.catalog,'Example.Map',args,'Read'))
        self.catalog.catalog['Members'][0]['SetterIsPublic']=False
        self.assertIsNotNone(bind_external_scalar_indexer(self.catalog,'Example.Map',['System.Int32'],'Read'))
        self.assertIsNone(bind_external_scalar_indexer(self.catalog,'Example.Map',['System.Int32'],'Write'))
        self.assertIsNone(bind_external_scalar_indexer(self.catalog,'Example.Map',['System.Int32'],'ReadWrite'))
    def test_nonpublic_competitors_block_same_arity_only(self):
        hidden=member('Example.Map',0x17000004,['System.String','System.String'])
        hidden['GetterIsPublic']=False
        self.catalog.catalog['Members'].append(hidden)
        self.assertEqual(bind_external_scalar_indexer(self.catalog,'Example.Map',['System.Int32'],'Read')['MetadataToken'],0x17000001)
        self.assertIsNone(bind_external_scalar_indexer(self.catalog,'Example.Map',['System.String','System.String'],'Read'))
        hidden['ParameterTypes']=['System.Int64']
        self.assertIsNone(bind_external_scalar_indexer(self.catalog,'Example.Map',['System.Int32'],'Read'))
        hidden['GetterIsPublic']=True
        self.assertIsNone(bind_external_scalar_indexer(self.catalog,'Example.Map',['System.Int32'],'Read'))

    def test_incomplete_or_ambiguous_group(self):
        for field,value in (('Indexer',False),('RequiredParameters',False),('Attribution','candidate'),('IsStatic',True)):
            bad=deepcopy(self.catalog);bad.catalog['Members'][2][field]=value
            self.assertIsNone(bind_external_scalar_indexer(bad,'Example.Map',['System.Int32'],'Read'))
        bad=deepcopy(self.catalog);bad.catalog['Members'].append(deepcopy(bad.catalog['Members'][0]))
        self.assertIsNone(bind_external_scalar_indexer(bad,'Example.Map',['System.Int32'],'Read'))
        self.catalog.catalog['Indexers']=False
        self.assertIsNone(bind_external_scalar_indexer(self.catalog,'Example.Map',['System.Int32'],'Read'))

    def bind(self,body,params='Example.Map map, int n, string key, Example.Key k'):
        raw=f'class C {{ void Build({params}) {{ {body} }} }}'.encode()
        codec,tree=parse_source(raw)
        bindings=ReceiverBindings(['C'],external_types={'Example.Map':('class',(),frozenset()),
                'Example.Key':('class',(),frozenset()),'System.Int32':('struct',(),frozenset()),
                'System.String':('class',(),frozenset())})
        aliases=bindings.aliases(tree,raw,codec);pending=[tree.root_node];method=None;node=None
        while pending:
            item=pending.pop()
            if item.type=='method_declaration':method=item
            if item.type=='element_access_expression':node=item
            pending.extend(item.named_children)
        bound=bind_external_indexer(node,method,'C',raw,codec,bindings,aliases,self.catalog)
        if bound:
            row,op,anchor=bound
            self.assertEqual(anchor,node)
            self.assertEqual(raw[anchor.start_byte:anchor.start_byte+3],b'map')
            return row['MetadataToken'],op
        return None
    def test_explicit_lexical_access_and_exact_anchor(self):
        for body,outcome in [('var a=map[0];',(0x17000001,'Read')),('var a=map[key];',(0x17000002,'Read')),
                             ('map[n]=1;',(0x17000001,'Write')),('map[0]+=1;',(0x17000001,'ReadWrite')),
                             ('map[0]++;',(0x17000001,'ReadWrite'))]:
            with self.subTest(body=body):self.assertEqual(self.bind(body),outcome)
        for body in ('var a=map[k];','var a=map[1L];','var a=map[0,1];','var a=map[key:0];',
                     'var a=map?[0];','var a=(map)[0];','var a=Get()[0];','var a=map[0].Property=1;'):
            with self.subTest(body=body):self.assertIsNone(self.bind(body))

    def test_genuine_data_row_metadata(self):
        for variable in ('XANY_INDEXER_NET48_REFERENCE','XANY_INDEXER_NET9_REFERENCE'):
            value=os.environ.get(variable)
            if not value:continue
            with self.subTest(variable=variable):
                path=Path(value); requests={'System.Data.DataRow':['Item']}
                old=external_member_catalog([{'FullPath':str(path.resolve())}],Path('Fixture.csproj'),requests)
                self.assertFalse(old['Members']) # explicit mode only
                result=external_member_catalog([{'FullPath':str(path.resolve())}],Path('Fixture.csproj'),requests,indexers=True)
                self.assertEqual(len(result['Members']),6)
                self.assertFalse(result['Unresolved'])
                self.assertEqual(sum(not r['NominalParameters'] for r in result['Members']),2)
                for r in result['Members']:
                    self.assertTrue(r['Indexer'] and r['RequiredParameters'])
                    self.assertEqual(r['MetadataToken']>>24,0x17)
                    self.assertEqual(r['GetterMetadataToken']>>24,6)
                # Mutate the exact serialized DefaultMemberAttribute value;
                # same metadata tokens/signatures no longer prove indexer syntax.
                raw=path.read_bytes();pattern=b'\x01\x00\x04Item\x00\x00'
                self.assertIn(pattern,raw)
                with tempfile.TemporaryDirectory() as root:
                    bad=Path(root)/path.name;bad.write_bytes(raw.replace(pattern,b'\x01\x00\x04Fake\x00\x00'))
                    decoded=external_member_catalog([{'FullPath':str(bad)}],Path(root)/'Fixture.csproj',requests,indexers=True)
                    self.assertFalse(decoded['Members'])
                    self.assertTrue(decoded['Unresolved'])

if __name__=='__main__':unittest.main()
