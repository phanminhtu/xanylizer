"""Exact foreach receiver proof; structural and metadata negative cases."""
import unittest

from csharp_external_foreach_receiver import exact_foreach_value, LIST, ENUM, ITERATOR, MOVE
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source


class ForeachReceiverTests(unittest.TestCase):
    def resolve(self, params, body, *, list_proof=True, enum_proof=True, move_proof=True, source_types=()):
        def row(kind,bases=(),names=(),details=None):
            result=[kind,bases,frozenset(names),'']+[None]*48
            result[7]=(None,())
            for slot,value in (details or {}).items():
                result[slot]=value
            return tuple(result)
        metadata={
            'System.Object':row('class'),
            'Vendor.Widget':row('class',('System.Object',)),
            'System.Collections.IEnumerable':row('interface'),
            LIST:row('class',('System.Object',None),('GetEnumerator',),{
                7:(None,((ENUM,(0,)),)),51:{'ListForeachCurrent':0} if list_proof else {}}),
            ENUM:row('interface',('System.Collections.IEnumerable',),('GetEnumerator',),{
                13:(ITERATOR,(0,)) if enum_proof else None}),
            ITERATOR:row('interface',(MOVE,),('Current',),{8:{'Current':0}}),
            MOVE:row('interface',(),('MoveNext',),{51:{'IteratorMoveNext':True} if move_proof else {}}),
        }
        raw=('using System.Collections.Generic; class Host { void Run('+params+'){ '+body+' } }').encode()
        codec,tree=parse_source(raw)
        bound=ReceiverBindings(['Host',*source_types],external_types=metadata)
        bound.add_type('Host','class',False,None)
        aliases=bound.aliases(tree,raw,codec)
        method=tree.root_node.named_children[-1].child_by_field_name('body').named_children[0]
        pending=[method]; result=[]
        while pending:
            node=pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type=='member_access_expression' and raw[node.child_by_field_name('name').start_byte:node.child_by_field_name('name').end_byte]==b'Name':
                result.append(exact_foreach_value(node.child_by_field_name('expression'),method,'Host',raw,codec,bound,aliases))
        return result

    def test_exact_declared_list_and_enumerable(self):
        self.assertEqual(self.resolve('List<Vendor.Widget> values, IEnumerable<Vendor.Widget> other',
            'foreach(var x in values) x.Name="a"; foreach(Vendor.Widget y in other) y.Name="b";'
            'List<Vendor.Widget> local=values; foreach(var z in local) z.Name="c";'),
            ['@external::Vendor.Widget']*3)

    def test_exact_foreach_metadata_cache_roundtrip(self):
        import json,sqlite3
        from pathlib import Path
        from csharp_assembly_cache import AssemblyMetadataCache,_decode
        template=json.loads((Path(__file__).with_name('tests')/'binding'/
            'extension_selected_source_static_array_foreach.json').read_text())['System.Array']
        def row(kind,bases,names,proof):
            value=json.loads(json.dumps(template))
            value[0],value[1],value[2],value[51],value[52]=kind,bases,names,proof,{}
            return value
        payload={LIST:row('class',['System.Object'],['GetEnumerator'],{'ListForeachCurrent':0}),
                 MOVE:row('interface',[],['MoveNext'],{'IteratorMoveNext':True})}
        types,_=_decode(json.dumps([payload,None,None,None]),False)
        with sqlite3.connect(':memory:') as db:
            cache=AssemblyMetadataCache(db)
            cache.put('hash',set(),types,None)
            self.assertEqual(cache.get('hash',set()),(types,None))
        for name,invalid in ((LIST,{'ListForeachCurrent':False}),(LIST,{'ListForeachCurrent':1}),
                             (MOVE,{'IteratorMoveNext':1}),(MOVE,{'IteratorMoveNext':False}),
                             (LIST,{'IteratorMoveNext':True}),(MOVE,{'ListForeachCurrent':0})):
            changed=json.loads(json.dumps(payload))
            changed[name][51]=invalid
            with self.assertRaises(ValueError):
                _decode(json.dumps([changed,None,None,None]),False)

    def test_exact_metadata_and_lexical_guards(self):
        p='List<Vendor.Widget> values'
        normal='foreach(var x in values) x.Name="a";'
        self.assertEqual(self.resolve(p,normal,list_proof=False),[None])
        self.assertEqual(self.resolve('IEnumerable<Vendor.Widget> values',normal,enum_proof=False),[None])
        self.assertEqual(self.resolve('IEnumerable<Vendor.Widget> values',normal,move_proof=False),[None])
        self.assertEqual(self.resolve(p,normal,source_types=('var',)),[None])
        for body in (
            'foreach(var x in Get()) x.Name="a";',
            'var alias=values; foreach(var x in alias) x.Name="a";',
            'foreach(var x in values) { values=values; x.Name="a"; }',
            'foreach(var x in values) { Mutate(ref values); x.Name="a"; }',
            'foreach(ref var x in values) x.Name="a";',
            'await foreach(var x in values) x.Name="a";',
            'foreach(object x in values) x.Name="a";',
            'foreach(var x in values) { System.Action a=()=>x.Name="a"; }',
            'foreach(var x in values) { foreach(var y in values) x.Name="a"; }',
            'foreach(var x in values) { Mutate(ref x); x.Name="a"; }',
        ):
            with self.subTest(body=body):
                self.assertEqual(self.resolve(p,body),[None])


if __name__=='__main__': unittest.main()
