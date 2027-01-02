"""Exact closed generic ordinary instance methods with owner VAR parameters."""
from copy import deepcopy
import os
from pathlib import Path
import unittest

from csharp_external_catalog import external_member_catalog
from csharp_external_generic_method_binding import bind_external_generic_invocation,bind_external_generic_scalar_method
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source

LIST='System.Collections.Generic.List'+chr(96)+'1'
class CatalogView:
    def __init__(self,members=None):
        self.catalog={'GenericMethods':True,'Members':members if members is not None else []}
    def members(self,owner,name):
        return tuple(r for r in self.catalog['Members'] if (r['MetadataOwner'],r['MetadataName'])==(owner,name))


def member(name,token,args=('!0',),slots=(0,)):
    return {'MetadataOwner':LIST,'MetadataName':name,'Kind':'Method','MetadataToken':token,
            'GenericOwnerArity':1,'DeclaringTypeToken':0x02000001,'ParameterTypes':list(args),
            'OwnerParameterSlots':list(slots),'ReturnType':'System.Void' if name=='Add' else 'System.Boolean',
            'IsStatic':False,'Attribution':'exact','RequiredParameters':True}


class GenericMethodTests(unittest.TestCase):
    def setUp(self):
        self.catalog=CatalogView([member('Add',0x06000001),member('Remove',0x06000002),member('Contains',0x06000003)])
        self.bindings=ReceiverBindings(['C','Model'],external_types={LIST:('class',(),frozenset({'Add','Remove','Contains'})),
              'System.Int32':('struct',(),frozenset()),'System.String':('class',(),frozenset()),
              'System.Object':('class',(),frozenset()),'Example.Value':('class',(),frozenset())})
    def test_identity_substitution_and_ambiguous_group(self):
        for owner in ('#int','global::Model','external::Example.Value'):
            self.assertEqual(bind_external_generic_scalar_method(self.catalog,LIST,(owner,),'Add',(owner,))['MetadataToken'],0x06000001)
        self.assertIsNone(bind_external_generic_scalar_method(self.catalog,LIST,('#object',),'Add',('#string',)))
        self.assertIsNone(bind_external_generic_scalar_method(self.catalog,LIST,('#int',),'Add',('#long',)))
        self.catalog.catalog['Members'].append(member('Add',0x06000004,args=('System.Int32',),slots=(None,)))
        self.assertIsNone(bind_external_generic_scalar_method(self.catalog,LIST,('#int',),'Add',('#int',)))

    def bind(self,body,params='List<int> a, List<Model> b, int n, Model item',generic=''):
        raw=f'using System.Collections.Generic; class Model {{}} class C {{ void Build{generic}({params}) {{ {body} }} }}'.encode()
        codec,tree=parse_source(raw)
        aliases=self.bindings.aliases(tree,raw,codec);pending=[tree.root_node];method=None;call=None
        while pending:
            node=pending.pop()
            if node.type=='method_declaration':method=node
            if node.type=='invocation_expression':
                fn=node.child_by_field_name('function')
                if fn and fn.type=='member_access_expression':call=node
            pending.extend(node.named_children)
        result=bind_external_generic_invocation(call,method,'C',raw,codec,self.bindings,aliases,self.catalog)
        return result['MetadataToken'] if result else None

    def test_exact_closed_receiver_argument_and_var_new(self):
        for body,expected in [('a.Add(1);',0x06000001),('a.Remove(n);',0x06000002),('b.Contains(item);',0x06000003),
                              ('b.Add(new Model());',0x06000001),('var z=new List<string>(); z.Add("x");',0x06000001)]:
            with self.subTest(body=body):self.assertEqual(self.bind(body),expected)
        for body in ('a.Add(1L);','a.Add((int)1);','a.Add(item:1);','a.Add(ref n);','a.Add<int>(1);',
                     'b.Add(null);','a?.Add(1);','var z=Get(); z.Add(1);','var z=new List<int>(); z=new List<int>(); z.Add(1);'):
            with self.subTest(body=body):self.assertIsNone(self.bind(body))
        self.assertIsNone(self.bind('a.Add(item);',params='List<T> a, T item',generic='<T>'))
        self.assertIsNone(self.bind('a.Add("x");',params='List<object> a'))

    def test_nonshadowing_loop_and_interpolated_target_string(self):
        self.assertEqual(self.bind('for(int i=0;i<1;i++){ a.Add(n); }'),0x06000001)
        self.assertEqual(self.bind('var z=new List<string>(); for(int i=0;i<1;i++){ z.Add($"x{n}"); }'),0x06000001)
        self.assertIsNone(self.bind('a.Add($"x{n}");'))
        self.assertIsNone(self.bind('a.Add($"x{n}");',params='List<object> a, int n'))
        self.assertIsNone(self.bind('a.Add(n);',params='List<int> a, long n'))
        self.assertIsNone(self.bind('System.Action f=()=>a.Add(n);'))

    def test_malformed_owner_slot_and_declaring_token(self):
        for key,value in (('OwnerParameterSlots',[1]),('ParameterTypes',['!!0']),('GenericOwnerArity',2),
                          ('RequiredParameters',False),('DeclaringTypeToken',0x06000001),('IsStatic',True)):
            old=deepcopy(self.catalog.catalog)
            self.catalog.catalog['Members'][0][key]=value
            self.assertIsNone(self.bind('a.Add(1);'))
            self.catalog.catalog=old
        self.catalog.catalog['GenericMethods']=False
        self.assertIsNone(self.bind('a.Add(1);'))

    def test_genuine_list_method_metadata(self):
        for variable in ('XANY_GENERIC_METHOD_NET48_REFERENCE','XANY_GENERIC_METHOD_NET9_REFERENCE'):
            value=os.environ.get(variable)
            if not value:continue
            with self.subTest(variable=variable):
                request={LIST:['Add','Remove','Contains']}
                with self.assertRaises(ValueError):external_member_catalog([{'FullPath':value}],Path('Fixture.csproj'),request)
                data=external_member_catalog([{'FullPath':value}],Path('Fixture.csproj'),request,generic_methods=True)
                self.assertTrue(data['GenericMethods']);self.assertFalse(data['Unresolved']);self.assertEqual(len(data['Members']),3)
                for row in data['Members']:
                    self.assertEqual(row['OwnerParameterSlots'],[0]);self.assertEqual(row['ParameterTypes'],['!0'])
                    self.assertEqual(row['DocumentationId'],'M:'+LIST+'.'+row['MetadataName']+'('+chr(96)+'0)')
                    self.assertEqual(row['DeclaringTypeToken']>>24,2);self.assertEqual(row['MetadataToken']>>24,6)

if __name__=='__main__':unittest.main()
