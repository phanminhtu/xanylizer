"""Exact ordinary getter/indexer chains and genuine compiler position checks."""
import copy
import hashlib
import json
import os
from pathlib import Path
import unittest

from csharp_assembly_types import reference_types
from csharp_external_catalog import external_member_catalog
from csharp_external_indexer_binding import bind_external_indexer
from csharp_external_property_binding import bind_external_property
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source, source_position
from test_csharp_external_property_chain import ChainCatalog
import test_csharp_external_property_chain as property_chain


def collect_chain(raw, types, catalog):
    codec,tree=parse_source(raw)
    bindings=ReceiverBindings(['Sample.C'],external_types=types)
    bindings.classes.add('Sample.C')
    aliases=bindings.aliases(tree,raw,codec)
    pending=[tree.root_node];rows=[]
    while pending:
        node=pending.pop()
        if node.type in ('element_access_expression','member_access_expression'):
            method=node.parent
            while method and method.type!='method_declaration':
                method=method.parent
            if method:
                args=(node,method,'Sample.C',raw,codec,bindings,aliases,catalog)
                if node.type=='element_access_expression':
                    selected=bind_external_indexer(*args)
                    if selected:
                        row,op,anchor=selected
                else:
                    selected=bind_external_property(*args)
                    if selected:
                        row,op=selected;anchor=node.child_by_field_name('name')
                if selected:
                    at=source_position(raw,anchor,codec,'Case.cs')
                    rows.append((at['line'],at['column'],row,op))
        pending.extend(reversed(node.named_children))
    return rows


class ExternalIndexerChainTests(unittest.TestCase):
    def model(self):
        types,catalog=property_chain.ExternalPropertyChainTests().model()
        first,scalar=catalog['Members']
        item=copy.deepcopy(scalar)
        item.update(MetadataName='Item',MetadataToken=0x17000002,Indexer=True,
                    RequiredParameters=True,NominalParameters=[],ParameterTypes=['System.Int32'],
                    ReturnType='Example.Payload',ReturnTypeIdentity=first['ReturnTypeIdentity'])
        catalog['Members'].append(item)
        catalog['Indexers']=True
        types['System.Int32']=('struct',(),frozenset(),'')
        return types,catalog

    def operations(self,raw,types,catalog):
        return [(row['MetadataName'],op) for _,_,row,op in collect_chain(raw,types,ChainCatalog(catalog))]

    def test_exact_nested_indexers_on_read_write_paths(self):
        types,catalog=self.model()
        raw=b'''namespace Sample { class C {
          void Run(Example.Holder h, int n, Example.Payload p) {
            _ = h.Value[0][n].Number;
            h.Value[n][0].Number = 1;
            h.Value[0][n] = p;
          }
        } }'''
        self.assertEqual(self.operations(raw,types,catalog),
          [('Number','Read'),('Item','Read'),('Item','Read'),('Value','Read'),
           ('Number','Write'),('Item','Read'),('Item','Read'),('Value','Read'),
           ('Item','Write'),('Item','Read'),('Value','Read')])

    def test_var_selected_chain_receiver_preserves_identity(self):
        types,catalog=self.model()
        raw=b"""namespace Sample { class C {
          void Run(Example.Holder h, int n) {
            var a = h.Value[0];
            _ = a[n].Number;
            for(int i=0;i<n;i++) { a[0].Number = 1; }
          }
        } }"""
        self.assertEqual(self.operations(raw,types,catalog),
          [('Item','Read'),('Value','Read'),('Number','Read'),('Item','Read'),
           ('Number','Write'),('Item','Read')])
        for bad in (
          'var a=h.Value[0]; a=h.Value[1]; _=a[0].Number;',
          'var a=h.Value[0]; Mutate(ref a); _=a[0].Number;',
          'var a=h.Value[0]; System.Action f=()=>{_=a[0].Number;};',
          'var a=h.Unknown[0]; _=a[0].Number;',
          'var a=h.Value[1L]; _=a[0].Number;',
          'var a=Factory(); _=a[0].Number;',
          'var a=h.Value[0]; { int a=0; _=a[0].Number; }',
          'var a=h.Value[0]; for(var a=0;a<n;a++) { _=a[0].Number; }'):
            with self.subTest(bad=bad):
                raw=f'namespace Sample {{ class C {{ void Run(Example.Holder h,int n) {{{bad}}} }} }}'.encode()
                self.assertNotIn(('Number','Read'),self.operations(raw,types,catalog))
        changed=copy.deepcopy(catalog)
        changed['Members'][2]['DefiningReference']['Sha256']='f'*64
        raw=b'namespace Sample { class C { void Run(Example.Holder h) { var a=h.Value[0]; _=a[0].Number; } } }'
        self.assertNotIn(('Number','Read'),self.operations(raw,types,changed))

    def test_unknown_key_intermediate_or_reference_abstains(self):
        types,catalog=self.model()
        raw=b'namespace Sample { class C { void Run(Example.Holder h) { _ = h.Value[0].Number; } } }'
        for mutate in (
            lambda c:c['Members'][0].pop('ReturnTypeIdentity'),
            lambda c:c['Members'][2].pop('ReturnTypeIdentity'),
            lambda c:c['Members'][2].update(RequiredParameters=False),
            lambda c:c['Members'][2].update(DefiningReference={**c['Members'][2]['DefiningReference'],'Sha256':'f'*64}),
            lambda c:c['Members'].append(copy.deepcopy(c['Members'][2]))):
            guarded=copy.deepcopy(catalog);mutate(guarded)
            self.assertNotIn(('Number','Read'),self.operations(raw,types,guarded))
        for expr in ('h.Value[p].Number','h.Value[1L].Number','h.Unknown[0].Number',
                     'Get()[0].Number','h?.Value[0].Number','(h.Value)[0].Number',
                     'h.Value[0].Unknown[0].Number'):
            raw=f'namespace Sample {{ class C {{ void Run(Example.Holder h, Example.Payload p) {{ _ = {expr}; }} }} }}'.encode()
            self.assertNotIn(('Number','Read'),self.operations(raw,types,catalog))

    def test_struct_temporary_indexer_write_is_not_inferred(self):
        types,catalog=self.model()
        types['Example.Payload']=('struct',('System.ValueType',),frozenset(),'')
        catalog['Members'][0]['ReturnTypeIdentity']['TypeKind']='struct'
        raw=b'namespace Sample { class C { void Run(Example.Holder h, Example.Payload p) { h.Value[0] = p; } } }'
        self.assertNotIn(('Item','Write'),self.operations(raw,types,catalog))

    def test_real_oracles_when_supplied(self):
        for net,count in (('NET48',14),('NET9',19)):
            path=os.environ.get('XANY_INDEXER_CHAIN_'+net+'_ORACLE_DIR')
            dirs=os.environ.get('XANY_INDEXER_CHAIN_'+net+'_REFERENCE_DIRS')
            if not path or not dirs:continue
            with self.subTest(net=net):
                root=Path(path)
                oracle=json.loads((root/'analysis-out/external-member-oracle.json').read_text())
                items=[]
                for observed in oracle['ReferenceInputs']:
                    ref=observed['File']
                    candidates=[p/ref['FileName'] if p.is_dir() else p
                                for p in map(Path,dirs.split(os.pathsep))]
                    paths=[p for p in candidates if p.name==ref['FileName'] and p.is_file() and
                           hashlib.sha256(p.read_bytes()).hexdigest()==ref['Sha256']]
                    self.assertEqual(len(paths),1,ref['FileName'])
                    items.append({'FullPath':str(paths[0])})
                wanted={p['TargetId'] for p in oracle['Positions'] if p['File']=='Case.cs' and
                        oracle['Targets'][p['TargetId']]['Kind']=='Property'}
                requests={}
                for i in wanted:
                    target=oracle['Targets'][i]
                    requests.setdefault(target['MetadataOwner'],set()).add(target['MetadataName'])
                names=set().union(*requests.values())
                types,_=reference_types(items,root/'Fixture.csproj',names)
                catalog=external_member_catalog(items,root/'Fixture.csproj',requests,
                      inheritance_names=names,nominal_properties=True,resolve_forwarders=True,indexers=True)
                self.assertFalse(catalog['Unresolved'])
                def key(row):
                    return (row['DefiningReference']['Sha256'],row['ModuleMvid'],row['MetadataToken'],
                            row['Kind'],row['MetadataOwner'],row['DocumentationId'])
                expected={(p['Line'],p['Column'],p['Operation'],key(oracle['Targets'][p['TargetId']]))
                          for p in oracle['Positions'] if p['File']=='Case.cs' and p['TargetId'] in wanted}
                actual={(line,col,op,key(row)) for line,col,row,op in collect_chain(
                    (root/'Case.cs').read_bytes(),types,ChainCatalog(catalog))}
                self.assertEqual(len(expected),count)
                self.assertEqual(actual,expected)


if __name__=='__main__':unittest.main()
