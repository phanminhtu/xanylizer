"""Exact explicit rank-one external array element receiver for indexer usage."""
from pathlib import Path
import unittest

from csharp_external_array_receiver import declared_external_array_element_receiver
from csharp_external_indexer_binding import bind_external_indexer
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source

ROW='System.Data.DataRow'
class CatalogView:
    catalog={'Indexers':True,'Members':[
        {'MetadataOwner':ROW,'MetadataName':'Item','Kind':'Property','MetadataToken':0x17000001,
         'ParameterTypes':['System.String'],'ReturnType':'System.Object','Indexer':True,
         'RequiredParameters':True,'NominalParameters':[],'Attribution':'exact','IsStatic':False,'SetterIsPublic':True},
        {'MetadataOwner':ROW,'MetadataName':'Item','Kind':'Property','MetadataToken':0x17000002,
         'ParameterTypes':['System.Int32'],'ReturnType':'System.Object','Indexer':True,
         'RequiredParameters':True,'NominalParameters':[],'Attribution':'exact','IsStatic':False,'SetterIsPublic':True}]}
    def members(self,owner,name):
        return tuple(r for r in self.catalog['Members'] if (r['MetadataOwner'],r['MetadataName'])==(owner,name))


class ArrayReceiverTest(unittest.TestCase):
    def bind(self,body,params='System.Data.DataRow[] rows, int n, string key'):
        raw=f'class C {{ void Build({params}) {{ {body} }} }}'.encode()
        codec,tree=parse_source(raw)
        bindings=ReceiverBindings(['C'],external_types={ROW:('class',(),frozenset()),
             'System.Int32':('struct',(),frozenset()),'System.String':('class',(),frozenset()),
             'System.Object':('class',(),frozenset())})
        aliases=bindings.aliases(tree,raw,codec);stack=[tree.root_node];method=None;nodes=[]
        while stack:
            n=stack.pop()
            if n.type=='method_declaration':method=n
            if n.type=='element_access_expression':nodes.append(n)
            stack.extend(n.named_children)
        if not nodes:return None
        # Outermost nested element is the CLR indexer, inner is intrinsic.
        node=max(nodes,key=lambda v:v.end_byte-v.start_byte)
        result=bind_external_indexer(node,method,'C',raw,codec,bindings,aliases,CatalogView())
        if result:
            row,operation,anchor=result
            self.assertEqual(anchor,node)
            # Array index itself must never acquire an external Item edge.
            self.assertIsNone(bind_external_indexer(node.child_by_field_name('expression'),method,'C',raw,codec,bindings,aliases,CatalogView()))
            return row['MetadataToken'],operation
        return None

    def test_exact_array_parameter_local_and_int_key(self):
        for body,expected in [('var x=rows[0]["x"];',(0x17000001,'Read')),
                              ('rows[n][key]=1;',(0x17000001,'Write')),
                              ('rows[0][0]+="x";',(0x17000002,'ReadWrite')),
                              ('System.Data.DataRow[] local=rows; var x=local[n]["x"];',(0x17000001,'Read'))]:
            with self.subTest(body=body):self.assertEqual(self.bind(body),expected)

    def test_conversion_rank_jagged_unknown_and_opaque_abstain(self):
        for body in ('var x=rows[1L]["x"];','var x=rows[^1]["x"];','var x=rows[0..1]["x"];',
                     'var x=(rows)[0]["x"];','var x=GetRows()[0]["x"];',
                     'var arr=GetRows(); var x=arr[0]["x"];','rows[0]["x"].Property=1;'):
            with self.subTest(body=body):self.assertIsNone(self.bind(body))
        self.assertIsNone(self.bind('var x=rows[0,0]["x"];',params='System.Data.DataRow[,] rows'))
        self.assertIsNone(self.bind('var x=rows[0][0]["x"];',params='System.Data.DataRow[][] rows'))
        self.assertIsNone(self.bind('var x=rows[0]["x"];',params='ref System.Data.DataRow[] rows'))
        self.assertIsNone(self.bind('var x=rows[n]["x"];',params='System.Data.DataRow[] rows, long n'))

if __name__=='__main__':unittest.main()
