"""Exact external property chains: synthetic role/identity guards and real oracle."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

from csharp_assembly_types import reference_types
from csharp_external_catalog import external_member_catalog
from test_csharp_external_property_binding import collect
from test_csharp_nominal_property_catalog import CatalogAdapter, nominal_fixture
from csharp_external_inherited import ExternalPropertyHierarchy


class ChainCatalog(CatalogAdapter):
    def __init__(self,catalog):
        super().__init__(catalog)
        self.hierarchy=ExternalPropertyHierarchy(catalog)
    def inherited_property(self,owner,name,source_types=()):
        return self.hierarchy.property(owner,name,source_types)


class ExternalPropertyChainTests(unittest.TestCase):
    def model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'Holder.dll').write_bytes(nominal_fixture())
            (root/'PayloadLib.dll').write_bytes(nominal_fixture('PayloadLib',definition=True))
            items=[{'FullPath':str(p)} for p in root.glob('*.dll')]
            types,_=reference_types(items,root/'Fixture.csproj',{'Value','Number'})
            catalog=external_member_catalog(items,root/'Fixture.csproj',
                    {'Example.Holder':['Value']},nominal_properties=True)
        first=catalog['Members'][0]
        # Synthetic second-row association for binder role/identity unit
        # tests only; separate real compiler tests verify the declarations.
        identity=first['ReturnTypeIdentity']
        second={key:identity[key] for key in ('DefiningReference','AssemblyIdentity','ModuleMvid','MetadataOwner','Attribution')}
        second.update(MetadataName='Number',Kind='Property',MetadataToken=0x17000001,
                      DocumentationId='P:Example.Payload.Number',ReturnType='System.Int32',
                      ParameterTypes=[],IsStatic=False,GetterMetadataToken=0x06000001,
                      SetterMetadataToken=0x06000002,SetterIsPublic=True)
        catalog['Members'].append(second)
        return types,catalog

    def run_model(self,source,types,catalog):
        return [(row['MetadataName'],op) for _,_,row,op in collect(
            source,types,CatalogAdapter(catalog))]

    def test_exact_read_write_and_readwrite_chain(self):
        types,catalog=self.model()
        raw=b'''namespace Sample { class C {
          void Run(Example.Holder h) {
            _ = h.Value.Number;
            h.Value.Number = 1;
            h.Value.Number += 2;
            ++h.Value.Number;
          }
        } }'''
        self.assertEqual(self.run_model(raw,types,catalog),
            [('Number','Read'),('Value','Read'),('Number','Write'),('Value','Read'),
             ('Number','ReadWrite'),('Value','Read'),('Number','ReadWrite'),('Value','Read')])

    def test_chain_requires_proved_intermediate_and_exact_physical_owner(self):
        types,catalog=self.model()
        raw=b'namespace Sample { class C { void Run(Example.Holder h) { _ = h.Value.Number; } } }'
        for mutate in (
                lambda c:c['Members'][0].pop('ReturnTypeIdentity'),
                lambda c:c['Members'][0].update(GetterMetadataToken=0x17000001),
                lambda c:c['Members'][0].update(IsStatic=True),
                lambda c:c['Members'].append(copy.deepcopy(c['Members'][0])),
                lambda c:c['Members'][1].update(DefiningReference={**c['Members'][1]['DefiningReference'],'Sha256':'f'*64}),
                lambda c:c['Members'][1].update(ModuleMvid='ffffffff-ffff-ffff-ffff-ffffffffffff')):
            guarded=copy.deepcopy(catalog);mutate(guarded)
            self.assertNotIn(('Number','Read'),self.run_model(raw,types,guarded))
        self.assertNotIn(('Number','Read'),self.run_model(
          b'namespace Sample { class C { void Run(Example.Holder h) { _ = h.Unknown.Number; } } }',types,catalog))

    def test_struct_temporary_write_abstains_but_getters_read(self):
        types,catalog=self.model()
        types['Example.Payload']=('struct',('System.ValueType',),frozenset(),'')
        catalog['Members'][0]['ReturnTypeIdentity']['TypeKind']='struct'
        raw=b'''namespace Sample { class C { void Run(Example.Holder h) {
          _ = h.Value.Number; h.Value.Number = 1;
        } } }'''
        self.assertEqual(self.run_model(raw,types,catalog),
                         [('Number','Read'),('Value','Read'),('Value','Read')])

    def test_opaque_receiver_roles_are_not_reinterpreted(self):
        types,catalog=self.model()
        raw=b'''namespace Sample { class C {
          void Run(Example.Holder h) {
            _ = nameof(h.Value.Number);
            _ = h?.Value.Number;
            _ = ((Example.Holder)h).Value.Number;
            Other(ref h.Value.Number);
            _ = (h.Value).Number;
          }
        } }'''
        self.assertFalse(self.run_model(raw,types,catalog))

    def test_real_oracles_when_supplied(self):
        for net in ('NET48','NET9'):
            path=os.environ.get('XANY_PROPERTY_CHAIN_'+net+'_ORACLE_DIR')
            dirs=os.environ.get('XANY_PROPERTY_CHAIN_'+net+'_REFERENCE_DIRS')
            if not path or not dirs:continue
            with self.subTest(net=net):
                root=Path(path)
                oracle=json.loads((root/'analysis-out/external-member-oracle.json').read_text())
                items=[]
                for observed in oracle['ReferenceInputs']:
                    ref=observed['File']
                    matches=[p/ref['FileName'] for p in map(Path,dirs.split(os.pathsep))
                             if (p/ref['FileName']).is_file() and
                             hashlib.sha256((p/ref['FileName']).read_bytes()).hexdigest()==ref['Sha256']]
                    self.assertEqual(len(matches),1,ref['FileName'])
                    items.append({'FullPath':str(matches[0])})
                wanted=set(os.environ['XANY_PROPERTY_CHAIN_'+net+'_DOC_IDS'].split(';'))
                requests={}
                for target in oracle['Targets']:
                    if target['DocumentationId'] in wanted:
                        requests.setdefault(target['MetadataOwner'],set()).add(target['MetadataName'])
                types,_=reference_types(items,root/'Fixture.csproj',set().union(*requests.values()))
                catalog=external_member_catalog(items,root/'Fixture.csproj',requests,
                                                inheritance_names=set().union(*requests.values()),
                                                nominal_properties=True,resolve_forwarders=True)
                self.assertFalse(catalog['Unresolved'])
                def key(row):
                    return (row['DefiningReference']['Sha256'],row['ModuleMvid'],row['MetadataToken'],
                            row['Kind'],row['MetadataOwner'],row['DocumentationId'])
                expected={(p['Line'],p['Column'],p['Operation'],key(oracle['Targets'][p['TargetId']]))
                          for p in oracle['Positions'] if p['File']=='Case.cs' and
                          oracle['Targets'][p['TargetId']]['DocumentationId'] in wanted}
                actual={(line,col,op,key(row)) for line,col,row,op in collect(
                  (root/'Case.cs').read_bytes(),types,ChainCatalog(catalog))}
                self.assertTrue(expected)
                self.assertEqual(actual,expected)


if __name__=='__main__':
    unittest.main()
