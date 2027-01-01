"""Exact nested CLI type identity, same-module and scoped cross-assembly references."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

from csharp_assembly_types import reference_types
from csharp_external_catalog import external_member_catalog
from csharp_external_usage import validate_catalog
from test_csharp_nominal_property_catalog import nominal_fixture
from test_csharp_external_indexer_chain import collect_chain
from test_csharp_external_property_chain import ChainCatalog


class NestedPropertyCatalogTests(unittest.TestCase):
    def catalog(self,*fixtures,nominal=True,alias_only=False):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);items=[]
            for i,data in enumerate(fixtures):
                path=root/f'Tiny{i}.dll';path.write_bytes(data)
                items.append({'FullPath':str(path),'Aliases':'hidden' if alias_only and i==len(fixtures)-1 else ''})
            return external_member_catalog(items,root/'Fixture.csproj',{'Example.Holder':['Value']},
                                           nominal_properties=nominal)

    def test_exact_nested_typedef_and_typeref(self):
        for fixtures,token,parent in (
                ((nominal_fixture(nested=True,same_module=True),),0x02000004,0x02000003),
                ((nominal_fixture(nested=True),nominal_fixture('PayloadLib',definition=True,nested=True)),0x02000003,0x02000002)):
            catalog=self.catalog(*fixtures)
            self.assertEqual(len(catalog['Members']),1)
            nested=catalog['Members'][0]['ReturnTypeIdentity']
            self.assertEqual(nested['MetadataOwner'],'Example.Outer+Payload')
            self.assertEqual(nested['MetadataToken'],token)
            self.assertEqual(nested['EnclosingTypeTokens'],[parent])
            validate_catalog(catalog)
            self.assertFalse(self.catalog(*fixtures,nominal=False)['Members'])
            for change in ([],[token],[0x06000001]):
                invalid=copy.deepcopy(catalog)
                invalid['Members'][0]['ReturnTypeIdentity']['EnclosingTypeTokens']=change
                with self.assertRaises(ValueError):validate_catalog(invalid)

    def test_wrong_scope_inaccessible_generic_duplicate_and_missing_abstain(self):
        holder=nominal_fixture(nested=True)
        target=nominal_fixture('PayloadLib',definition=True,nested=True)
        for fixtures in ((holder,), (nominal_fixture(nested=True,version=2),target),
                         (nominal_fixture(nested=True,invalid_nested_scope=True),target),
                         (holder,nominal_fixture('PayloadLib',definition=True,nested=True,nested_public=False)),
                         (holder,nominal_fixture('PayloadLib',definition=True,nested=True,generic_parent=True)),
                         (holder,target,nominal_fixture('Other',definition=True,nested=True)),
                         (nominal_fixture(nested=True,same_module=True,nested_public=False),)):
            with self.subTest(count=len(fixtures)):
                self.assertFalse(self.catalog(*fixtures)['Members'])
        self.assertFalse(self.catalog(holder,target,alias_only=True)['Members'])

    def test_real_oracles_when_supplied(self):
        for net,count in (('NET48',12),('NET9',7)):
            path=os.environ.get('XANY_NESTED_PROPERTY_'+net+'_ORACLE_DIR')
            dirs=os.environ.get('XANY_NESTED_PROPERTY_'+net+'_REFERENCE_DIRS')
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
                validate_catalog(catalog)
                def key(row):
                    return (row['DefiningReference']['Sha256'],row['ModuleMvid'],row['MetadataToken'],
                            row['Kind'],row['MetadataOwner'],row['DocumentationId'])
                expected={(p['Line'],p['Column'],p['Operation'],key(oracle['Targets'][p['TargetId']]))
                          for p in oracle['Positions'] if p['File']=='Case.cs' and p['TargetId'] in wanted}
                actual={(line,col,op,key(row)) for line,col,row,op in collect_chain(
                    (root/'Case.cs').read_bytes(),types,ChainCatalog(catalog))}
                self.assertEqual(len(expected),count)
                self.assertEqual(actual,expected)
                # Each direct nested declaration must agree with the
                # getter's result TypeDef identity, not just its name.
                invalid=copy.deepcopy(catalog)
                nested_row=next(row for row in invalid['Members'] if '+' in row['MetadataOwner'])
                nested_row['DeclaringNestedTypeToken']+=1
                with self.assertRaises(ValueError):validate_catalog(invalid)


if __name__=='__main__':unittest.main()
