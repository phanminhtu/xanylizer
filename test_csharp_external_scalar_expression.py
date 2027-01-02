"""Selected exact scalar expression results and bounded ordinary argument use."""
import os
from pathlib import Path
import unittest
from csharp_external_scalar_expression import scalar_expression_owner, exact_convert_string_group, CONVERT_SIGNATURES
from csharp_external_method_binding import bind_external_invocation
from csharp_external_property_binding import bind_external_property
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


def method(name,args,token,**extra):
    return {'Kind':'Method','Attribution':'exact','MetadataOwner':'System.String',
            'MetadataName':name,'ParameterTypes':list(args),'IsStatic':False,
            'RequiredParameters':True,'ReturnType':'System.String',
            'MetadataToken':token,'DocumentationId':'M:System.String.'+name+('('+','.join(args)+')' if args else ''),**extra}


class View:
    def __init__(self):
        fixed=method('Trim',(),0x06000001,TrimGroup=True,TrimGroupSize=2)
        array=method('Trim',('System.Char[]',),0x06000002,TrimGroup=True,TrimGroupSize=2)
        array['RequiredParameters']=False
        self.rows=[fixed,array,method('Substring',('System.Int32',),0x06000003),
                   method('Substring',('System.Int32','System.Int32'),0x06000004),
                   {'Kind':'Property','Attribution':'exact','MetadataOwner':'System.String',
                    'MetadataName':'Length','ParameterTypes':[],'IsStatic':False,'ReturnType':'System.Int32',
                    'MetadataToken':0x17000001,'GetterMetadataToken':0x06000005,'SetterIsPublic':None}]
        self.catalog={}
    def members(self,owner,name):
        return tuple(r for r in self.rows if (r['MetadataOwner'],r['MetadataName'])==(owner,name))


class ScalarExpressionTests(unittest.TestCase):
    def expression(self,text):
        raw=f'class C {{ void Run(string s,int i,object o) {{ var value={text}; }} }}'.encode()
        codec,tree=parse_source(raw); owner='C'
        bindings=ReceiverBindings([owner],external_types={
            'System.String':('class',(),frozenset({'Trim','Substring','Length'})),
            'System.Int32':('struct',(),frozenset()),
            'System.Object':('class',(),frozenset())})
        bindings.add_type(owner,'class',False,None)
        aliases=bindings.aliases(tree,raw,codec)
        method=tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        declaration=method.child_by_field_name('body').named_children[0].named_children[0]
        node=declaration.named_children[-1].named_children[-1]
        return node,method,owner,raw,codec,bindings,aliases,View()

    def test_selected_chains_and_scalar_length_arithmetic(self):
        for expression,expected in [('s.Trim().Substring(0,1).Trim()','System.String'),
                                    ('s.Trim().Substring(i,s.Trim().Length-1).Length','System.Int32'),
                                    ('"literal".Trim().Length','System.Int32'),
                                    ('s.Length-1','System.Int32')]:
            with self.subTest(expression=expression):
                self.assertEqual(scalar_expression_owner(*self.expression(expression)),expected)

    def test_complete_convert_group_is_required(self):
        group=[(0,'#string',signature) for signature in sorted(CONVERT_SIGNATURES)]
        self.assertTrue(exact_convert_string_group(group))
        for changed in (group[:-1],group+[group[0]],
                        [(1,group[0][1],group[0][2])]+group[1:],
                        [(0,'#object',group[0][2])]+group[1:],
                        [(0,'#string',('Other',))]+group[1:]):
            self.assertFalse(exact_convert_string_group(changed))

    def test_genuine_convert_group_metadata_when_available(self):
        from csharp_assembly_types import assembly_types
        for variable in ('XANY_CONVERT_NET48_REFERENCE','XANY_CONVERT_NET9_REFERENCE'):
            path=os.environ.get(variable)
            if not path:
                continue
            with self.subTest(variable=variable):
                info=assembly_types(Path(path).read_bytes(),{'ToString','ToInt32'})['System.Convert']
                self.assertTrue(exact_convert_string_group(info[37]['ToString']))
                self.assertIn('ToInt32',info[37])

    def test_abstain_unknown_dynamic_or_nonidentity(self):
        for expression in ('o.Trim()','s.Substring(1L)','s.Substring(i,2*3)','s.Trim((char[])null)',
                           's?.Trim().Length','o.ToString().Trim()','s.Substring(i,Unknown())'):
            with self.subTest(expression=expression):
                self.assertIsNone(scalar_expression_owner(*self.expression(expression)))
        args=self.expression('s.Trim().Length')
        self.assertIsNone(scalar_expression_owner(*args,depth=12))


if __name__=='__main__':unittest.main()
