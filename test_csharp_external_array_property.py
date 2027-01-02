"""Arrays require actual declaration syntax, never a legacy List encoding."""
import unittest
from csharp_external_array_property import declared_array_receiver, record_array_member, array_index_key_read
from csharp_external_property_binding import bind_external_property
from csharp_external_source_property import record_source_class_inventory
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source

LIST='System.Collections.Generic.List'+chr(96)+'1'


class Catalog:
    catalog={}
    def members(self,owner,name):
        if (owner,name)==('System.Array','Length'):
            return ({'Kind':'Property','Attribution':'exact','MetadataOwner':owner,'MetadataName':name,
                     'IsStatic':False,'ReturnType':'System.Int32','ParameterTypes':[],
                     'MetadataToken':0x17000001,'GetterMetadataToken':0x06000001,
                     'SetterMetadataToken':None,'SetterIsPublic':None},)
        return ()


class ArrayPropertyTests(unittest.TestCase):
    def fixture(self,text,params='',generic='',members='',static=False):
        raw=f'using System.Collections.Generic; {"static " if static else ""}class C {{ {members} {"static " if static else ""}void Run{generic}({params}) {{ {text} }} }}'.encode()
        codec,tree=parse_source(raw)
        bindings=ReceiverBindings(['C'],external_types={
            'System.Array':('class',('System.Object',),frozenset({'Length'})),
            'System.Object':('class',(),frozenset()),
            'System.Int32':('struct',(),frozenset()),'System.Byte':('struct',(),frozenset()),
            LIST:('class',(),frozenset())})
        bindings.add_type('C','class',False,None,modifiers=('static',) if static else ())
        aliases=bindings.aliases(tree,raw,codec)
        node=next(c for c in tree.root_node.named_children if c.type=='class_declaration')
        record_source_class_inventory(bindings,'C',node,raw,codec)
        bindings.external_array_members={}
        for field in node.child_by_field_name('body').named_children:
            if field.type!='field_declaration':
                continue
            declaration=next(c for c in field.named_children if c.type=='variable_declaration')
            kind=declaration.child_by_field_name('type')
            for item in declaration.named_children:
                if item.type=='variable_declarator':
                    name=raw[item.child_by_field_name('name').start_byte:item.child_by_field_name('name').end_byte].decode()
                    record_array_member(bindings,('C',name),kind,field,raw,codec,aliases,False,True,True,True,False)
        method=next(n for n in node.child_by_field_name('body').named_children if n.type=='method_declaration')
        q=[method];access=None
        while q:
            n=q.pop();q.extend(n.named_children)
            if n.type=='member_access_expression' and n.child_by_field_name('name') and raw[n.child_by_field_name('name').start_byte:n.child_by_field_name('name').end_byte]==b'Length':
                access=n
        return access,method,'C',raw,codec,bindings,aliases

    def proof(self,*args,**kwargs):
        a,*rest=self.fixture(*args,**kwargs)
        return declared_array_receiver(a.child_by_field_name('expression'),*rest)

    def test_explicit_rank_and_parameter_shapes(self):
        for params,generic in [('int[] a',''),('int[,] a',''),('ref int[] a',''),('in int[][] a',''),
                               ('params byte[] a',''),('T[] a','<T>')]:
            with self.subTest(params=params):
                self.assertEqual(self.proof('var n=a.Length;',params=params,generic=generic),'System.Array')
        self.assertEqual(self.proof('var n=a.Length;',params='this int[] a',static=True),'System.Array')

    def test_local_new_array_loop_header_and_actual_generic_array(self):
        for body in ('int[,] a=new int[2,3]; var n=a.Length;',
                     'var a=new[]{1,2}; var n=a.Length;',
                     'var a=new int[2]; var n=a.Length;',
                     'var n=(new int[2]).Length;',
                     'List<int>[] a=null; var n=a.Length;',
                     'int[] a=null; for(int i=0;i<a.Length;i++){}',
                     'int[] a=null; foreach(var n in a){ var x=a.Length; }'):
            with self.subTest(body=body):
                self.assertEqual(self.proof(body),'System.Array')

    def test_own_source_array_only_and_index_key_read(self):
        self.assertEqual(self.proof('var n=this.a.Length;',members='int[] a;'),'System.Array')
        self.assertEqual(self.proof('var n=a.Length;',members='int[] a;'),'System.Array')
        self.assertIsNone(self.proof('var n=a.Length;',members='List<int> a;'))
        args=self.fixture('a[a.Length-1]=2;',params='int[] a')
        selected=bind_external_property(*args,Catalog())
        self.assertEqual(selected[1],'Read')
        self.assertTrue(array_index_key_read(args[0],args[1],args[3],args[4]))

    def test_opaque_or_nonarray_never_guessed(self):
        for body,params in [('var n=a.Length;','List<int> a'),
                            ('var n=a.Length;','object a'),
                            ('var n=a.Length;','dynamic a'),
                            ('var a=Make(); var n=a.Length;',''),
                            ('var a=new List<int>(); var n=a.Length;',''),
                            ('var a=stackalloc int[2]; var n=a.Length;',''),
                            ('System.Action x=()=>{var n=a.Length;};','int[] a')]:
            with self.subTest(body=body):
                self.assertIsNone(self.proof(body,params=params))


if __name__=='__main__':unittest.main()
