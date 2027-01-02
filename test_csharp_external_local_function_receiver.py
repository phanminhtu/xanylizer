"""Exact own typed lexical values within ordinary local functions."""
import unittest
from csharp_external_property_binding import declared_external_receiver
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class LocalFunctionReceiverTests(unittest.TestCase):
    def resolve(self,content,args='Example.Thing input'):
        raw=f'''class Owner {{ Example.Thing field; void Run(Example.Thing outer) {{
          void Local({args}) {{ {content} }}
        }} }}'''.encode()
        codec,tree=parse_source(raw); bindings=ReceiverBindings(['Owner'],external_types={'Example.Thing':('class',(),frozenset(),''),'System.Object':('class',(),frozenset(),'')})
        bindings.classes.add('Owner'); bindings.scalar_members[('Owner','field')]=('@external::Example.Thing',False,True,False,False,False)
        aliases=bindings.aliases(tree,raw,codec)
        pending=[tree.root_node]; result=[]
        while pending:
            n=pending.pop();pending.extend(reversed(n.named_children))
            if n.type!='member_access_expression' or raw[n.child_by_field_name('name').start_byte:n.child_by_field_name('name').end_byte]!=b'Size':
                continue
            method=n.parent
            while method and method.type!='local_function_statement':method=method.parent
            result.append(declared_external_receiver(n.child_by_field_name('expression'),method,'Owner',raw,codec,bindings,aliases))
        return result

    def test_ordinary_own_explicit_declarations(self):
        self.assertEqual(self.resolve('_=input.Size;Example.Thing local=input;_=local.Size;Example.Thing Thing=input;_=Thing.Size;'),['Example.Thing']*3)
        self.assertEqual(self.resolve('for(int i=0;i<1;i++) _=input.Size;'),['Example.Thing'])

    def test_no_capture_or_inferred_storage(self):
        for content,args in (
            ('_=outer.Size;','Example.Thing input'),('_=field.Size;','Example.Thing input'),('_=this.field.Size;','Example.Thing input'),
            ('var local=input;_=local.Size;','Example.Thing input'),
            ('_=input.Size;','ref Example.Thing input'),
            ('System.Action cb=()=>{_=input.Size;};','Example.Thing input'),
        ):
            with self.subTest(content=content,args=args):self.assertEqual(self.resolve(content,args),[None])


if __name__=='__main__':unittest.main()
