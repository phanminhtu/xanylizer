"""Exact source method-return proof and deliberate abstention."""
import unittest
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source
from csharp_syntax_index import parameter_range
from csharp_external_source_call import record_source_call_result, source_call_result
from csharp_external_source_property import record_source_class_inventory


class ExternalSourceCallTests(unittest.TestCase):
    def calls(self, declarations, body, *, base=False, extra_base='', static=False):
        raw=('class Host '+(': Parent ' if base else '')+'{ '+declarations+
             (' static' if static else '')+' void Run(){ '+body+' } }').encode()
        codec,tree=parse_source(raw)
        bound=ReceiverBindings(['Demo.Host','Demo.Parent','Demo.Child'],external_types={
            'Vendor.Widget':('class',(),frozenset(),''),'System.String':('class',(),frozenset(),''),
            'System.Collections.Generic.List'+chr(96)+'1':('class',(),frozenset(),'')})
        bound.add_type('Demo.Child','class',True,('Demo.Child','external::Vendor.Widget'))
        bound.add_type('Demo.Parent','class',False,None)
        bound.add_type('Demo.Host','class',base,('Demo.Host','global::Demo.Parent') if base else None)
        if base:
            parent_raw=('class Parent { '+extra_base+' }').encode()
            pc,pt=parse_source(parent_raw)
            record_source_class_inventory(bound,'Demo.Parent',pt.root_node.named_children[0],parent_raw,pc)
        node=tree.root_node.named_children[0]
        record_source_class_inventory(bound,'Demo.Host',node,raw,codec)
        aliases=bound.aliases(tree,raw,codec)
        for m in node.child_by_field_name('body').named_children:
            if m.type!='method_declaration':
                continue
            name=m.child_by_field_name('name')
            name=raw[name.start_byte:name.end_byte].decode(codec)
            if name=='Run':
                method=m
                continue
            ret=m.child_by_field_name('returns')
            reference=bound.reference(ret,'Demo.Host',m,raw,codec,aliases)
            flags={raw[c.start_byte:c.end_byte].decode(codec) for c in m.named_children if c.type=='modifier'}
            supported=reference and not any(c.type in ('type_parameter_list','explicit_interface_specifier') for c in m.named_children)
            bound.scalar_members.setdefault(('Demo.Host',name),None)
            bound.add_method_return('Demo.Host',name,reference,'static' in flags,bool(supported),parameter_range(m))
            record_source_call_result(bound,'Demo.Host',name,m,raw,codec,aliases,reference,supported)
        pending=[method]; result=[]
        while pending:
            n=pending.pop()
            pending.extend(reversed(n.named_children))
            if n.type=='invocation_expression':
                result.append(source_call_result(n,method,'Demo.Host',raw,codec,bound,aliases))
        return result

    def test_exact_call_shapes(self):
        self.assertEqual(self.calls('Child Get(int x)=>null; Vendor.Widget External()=>null;',
                                    'Get(1); this.Get(2); External(); this.External();'),
                         ['@global::Demo.Child','@global::Demo.Child','@external::Vendor.Widget','@external::Vendor.Widget'])
        self.assertEqual(self.calls('static Vendor.Widget Get()=>null;','Get();',static=True),
                         ['@external::Vendor.Widget'])

    def test_closed_own_list_return(self):
        name='global::System.Collections.Generic.List'
        expected='@external::'+name.removeprefix('global::')+chr(96)+'1<#int>'
        self.assertEqual(self.calls(f'{name}<int> Get()=>null;','Get(); this.Get();'),[expected,expected])
        negatives=[
            (f'{name}<int> Get<T>()=>null;','Get<int>();'),
            (f'{name}<int> Get(int x=0)=>null;','Get();'),
            (f'{name}<int> Get()=>null; {name}<int> Get(int x)=>null;','Get();'),
            (f'{name}<{name}<int>> Get()=>null;','Get();'),
            (f'ref {name}<int> Get()=>throw null;','Get();'),
        ]
        for declarations,body in negatives:
            with self.subTest(declarations=declarations):
                self.assertEqual(self.calls(declarations,body),[None])

    def test_fail_closed(self):
        rejects=[
          ('Child Get(int x)=>null;','Get(1L);'),
          ('Child Get(int x)=>null;','Get(x:1);'),
          ('Child Get(int x=0)=>null;','Get();'),
          ('Child Get(ref int x)=>null;','Get(ref x);'),
          ('Child Get(params int[] x)=>null;','Get();'),
          ('Child Get<T>()=>null;','Get<int>();'),
          ('Child Get()=>null; Child Get(int x)=>null;','Get();'),
          ('Child Get()=>null;','System.Func<Child> Get=()=>null; Get();'),
          ('Child Get()=>null;','void Get(){} Get();'),
          ('Child Get()=>null;','System.Action a=()=>Get();'),
          ('ref Child Get()=>throw null;','Get();'),
          ('Child Get()=>null;','other.Get();'),
        ]
        for declarations,body in rejects:
            with self.subTest(declarations=declarations,body=body):
                self.assertEqual(self.calls(declarations,body),[None])
        self.assertEqual(self.calls('Child Get()=>null;','Get();',base=True,
                                    extra_base='Child Get(int x)=>null;'),[None])


if __name__=='__main__':unittest.main()
