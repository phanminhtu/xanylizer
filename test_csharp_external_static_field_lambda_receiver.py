"""External value proof only for the exact declared static field delegate slots."""
import json
from pathlib import Path
import unittest

from csharp_external_property_binding import declared_external_receiver
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class StaticFieldLambdaReceiverTests(unittest.TestCase):
    def resolve(self, expression, *, field_static=True, wrong_indexer=False, key='"k"'):
        modifier='static' if field_static else ''
        raw=f'''using System; using System.Collections.Generic; using System.IO;
namespace Demo {{ class Owner {{
    {modifier} Dictionary<string,Action<Owner,FileInfo,string>> Rules=new() {{ [{key}] = {expression} }};
}} }}'''.encode()
        codec,tree=parse_source(raw)
        data=json.loads((Path(__file__).parent/'tests/binding/static_field_lambda_positional.json').read_text())
        types={name:(kind,tuple(bases),frozenset(members),indexer,*extra)
               for name,(kind,bases,members,indexer,*extra) in data.items()}
        types['System.String']=('class',('System.Object',),frozenset({'Length'}),'')
        if wrong_indexer:
            types['System.Collections.Generic.Dictionary`2']=types['System.Collections.Generic.Dictionary`2'][:10]+((1,0),)
        bindings=ReceiverBindings(['Demo.Owner'],external_types=types)
        bindings.classes.add('Demo.Owner')
        aliases=bindings.aliases(tree,raw,codec)
        pending=[tree.root_node]; result=[]
        while pending:
            n=pending.pop(); pending.extend(reversed(n.named_children))
            if n.type!='member_access_expression':
                continue
            node=n.child_by_field_name('expression')
            field=n.parent
            while field and field.type!='variable_declarator':field=field.parent
            # A nested local variable initializer must still be evaluated
            # against the owning field when the member context reaches it.
            while field and field.parent and field.parent.parent and field.parent.parent.type!='field_declaration':
                field=field.parent.parent.parent
                while field and field.type!='variable_declarator':field=field.parent
            result.append(declared_external_receiver(node,field,'Demo.Owner',raw,codec,bindings,aliases))
        return result

    def test_exact_parameter_and_scalar_slot(self):
        self.assertEqual(self.resolve('static (_,file,key)=>{_=file.Name;_=key.Length;}'),
                         ['System.IO.FileInfo','System.String'])
        self.assertEqual(self.resolve('static (_,file,key)=>{for(int i=0;i<1;i++)_=file.Name;}'),['System.IO.FileInfo'])

    def test_opaque_or_unproved_slot_abstains(self):
        for expression,kwargs in (
            ('(_,file,key)=>{_=file.Name;}',{}),
            ('static (_,file,key)=>{_=file.Name;}',{'field_static':False}),
            ('static (_,file,key)=>{_=file.Name;}',{'wrong_indexer':True}),
            ('static (_,file,key)=>{_=file.Name;}',{'key':'Compute()'}),
            ('static (_,file,key)=>{Action fn=()=>{_=file.Name;};}',{}),
            ('static (_,file,key)=>{int file=0;_=file.Name;}',{}),
            ('static (_,file,key)=>{_=unknown.Name;}',{}),
            ('static (_,file,key)=>{for(int file=0;file<1;file++)_=file.Name;}',{}),
        ):
            with self.subTest(expression=expression,kwargs=kwargs):
                self.assertEqual(self.resolve(expression,**kwargs),[None])


if __name__=='__main__':unittest.main()
