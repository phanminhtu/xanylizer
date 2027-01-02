import test_csharp_external_indexer_binding as baseline_tests
import unittest
from csharp_external_indexer_binding import bind_external_indexer
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source

class ScalarKeys(unittest.TestCase):
    setUp = baseline_tests.IndexerTests.setUp
    def bind(self,body,params='Example.Map map, int n, string key, string[] names, int[] indexes'):
        raw=f'class C {{ void Build({params}) {{ {body} }} }}'.encode()
        codec,tree=parse_source(raw)
        bindings=ReceiverBindings(['C'],external_types={'Example.Map':('class',(),frozenset()),
            'Example.Key':('class',(),frozenset()),'System.Int32':('struct',(),frozenset()),
            'System.String':('class',(),frozenset())})
        aliases=bindings.aliases(tree,raw,codec);stack=[tree.root_node]; method=None; nodes=[]
        while stack:
            item=stack.pop()
            if item.type=='method_declaration':method=item
            if item.type=='element_access_expression':nodes.append(item)
            stack.extend(item.named_children)
        node=max(nodes,key=lambda item:item.end_byte-item.start_byte)
        bound=bind_external_indexer(node,method,'C',raw,codec,bindings,aliases,self.catalog)
        return (bound[0]['MetadataToken'],bound[1]) if bound else None
    def test_loop_and_arrays(self):
        for body,expected in [('for(int i=0;i<n;i++){map[i]=1;}',(0x17000001,'Write')),
            ('for(var i=0;i<n;i++){map[i]=1;}',(0x17000001,'Write')),
            ('var a=map[names[n]];',(0x17000002,'Read')),
            ('for(int i=0;i<n;i++){map[names[indexes[i]]]=1;}',(0x17000002,'Write')),
            ('int[] a=indexes; var b=map[a[0]];',(0x17000001,'Read'))]:
            with self.subTest(body=body): self.assertEqual(self.bind(body),expected)
    def test_negatives(self):
        for body in ('for(var i=0L;i<n;i++){map[i]=1;}','for(var i=Get();i<n;i++){map[i]=1;}','for(long i=0;i<n;i++){map[i]=1;}',
          'for(int i=0;i<n;i++)map[i]=1;','var a=map[names[n+1]];',
          'var a=map[names[^1]];','var a=map[names[1L]];','var a=map[names[0,1]];',
          'var a=map[names[Get()]];','var a=map[Get()[0]];',
          'for(int i=0;i<n;i++){System.Action a=()=>map[i]=1;}',):
            with self.subTest(body=body):self.assertIsNone(self.bind(body))
        self.assertIsNone(self.bind('var a=map[names[n]];',params='Example.Map map,int n,string[,] names'))
        self.assertIsNone(self.bind('var a=map[names[n]];',params='Example.Map map,int n,string[][] names'))
        self.assertIsNone(self.bind('var a=map[names[n]];',params='Example.Map map,int n,ref string[] names'))
    def test_exact_selected_getter_as_read_write_index_key(self):
        self.catalog.catalog['Members'].append({'MetadataOwner':'Example.Key','MetadataName':'Name',
            'Kind':'Property','Attribution':'exact','IsStatic':False,'MetadataToken':0x17000006,
            'GetterMetadataToken':0x06000006,'ParameterTypes':[],'ReturnType':'System.String'})
        p='Example.Map map, Example.Key k'
        for body,expected in [('var a=map[k.Name];',(0x17000002,'Read')),
                              ('map[k.Name]=1;',(0x17000002,'Write')),
                              ('map[k.Name+"suffix"]=1;',(0x17000002,'Write'))]:
            with self.subTest(body=body):
                self.assertEqual(self.bind(body,p),expected)
        for body in ('map[k.Unknown]=1;','map[k.Name+Get()]=1;',
                     'map[k.Name+1]=1;','map[k?.Name]=1;','map[k.Name.ToString()]=1;'):
            with self.subTest(body=body):
                self.assertIsNone(self.bind(body,p))

class SourceScalarKeyTests(unittest.TestCase):
    def test_static_source_scalar_key_requires_unshadowed_exact_declaration(self):
        from csharp_external_scalar_index_key import exact_source_scalar_key
        def prove(body,entry=('string',True,True,True,True,False),parameters=''):
            raw=f'namespace Demo {{ class C {{ void Run({parameters}) {{ {body} }} }} }}'.encode()
            codec,tree=parse_source(raw)
            bindings=ReceiverBindings(['Demo.C','Demo.Keys'],external_types={
                'System.String':('class',(),frozenset()),'System.Int32':('struct',(),frozenset())})
            bindings.classes.update(['Demo.C','Demo.Keys'])
            bindings.scalar_members[('Demo.Keys','Id')]=entry
            aliases=bindings.aliases(tree,raw,codec); stack=[tree.root_node]; method=node=None
            while stack:
                current=stack.pop()
                if current.type=='method_declaration':method=current
                if current.type=='member_access_expression':node=current
                stack.extend(current.named_children)
            return exact_source_scalar_key(node,method,'Demo.C',raw,codec,bindings,aliases)
        self.assertEqual(prove('_=Keys.Id;'),'string')
        self.assertEqual(prove('for(int i=0;i<2;i++) { _=Keys.Id; }'),'string')
        self.assertEqual(prove('_=Keys.Id;',('int',True,True,True,True,False)),'int')
        for entry in (None,('string',False,True,True,True,False),
                      ('string',True,False,True,True,False),
                      ('string',True,True,False,False,False)):
            self.assertIsNone(prove('_=Keys.Id;',entry))
        self.assertIsNone(prove('int Keys=0; _=Keys.Id;'))
        self.assertIsNone(prove('_=Keys.Id;',parameters='int Keys'))
        self.assertIsNone(prove('System.Action f=()=>{ _=Keys.Id; };'))

if __name__=='__main__':unittest.main()
