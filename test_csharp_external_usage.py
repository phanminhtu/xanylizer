import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

from csharp_external_usage import (COVERAGE,FORMAT,ExternalUsageCollector,
                                   collector_from_evidence,query_group,query_usage,
                                   validate_sidecar)
from test_csharp_external_catalog import fixture


class ExternalUsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.project=self.root/'Fixture.csproj'
        self.project.write_text('<Project/>')
        self.code=self.root/'Case.cs'
        self.code.write_text('class C { int M(Example.Thing x) => x.Read() + x.Size; }')
        self.dll=self.root/'Tiny.dll'
        self.dll.write_bytes(fixture())
        def git(*args):
            subprocess.run(['git','-C',str(self.root),*args],check=True,capture_output=True)
        git('init','-q')
        git('add','.')
        git('-c','user.name=Test','-c','user.email=test@example.invalid','-c','commit.gpgsign=false','commit','-qm','fixture')
        # Keep independent evidence outside the clean source tree.
        self.evidence_dir=tempfile.TemporaryDirectory()
        self.evaluated=Path(self.evidence_dir.name)/'evaluated.json'
        self.evaluated.write_text(json.dumps({'Properties':{'MSBuildProjectFullPath':str(self.project),
                                 'DefineConstants':''},'Items':{'Compile':[{'Identity':'Case.cs'}],
                                 'ReferencePath':[{'Identity':'Tiny.dll'}]}}))
        self.requests={'Example.Thing':{'Read','Size','Absent'}}
        self.collector=collector_from_evidence(self.project,self.evaluated,self.requests)

    def tearDown(self):
        self.evidence_dir.cleanup()
        self.tmp.cleanup()

    def finish(self,collector=None):
        collector=collector or self.collector
        e=collector._evidence
        return collector.finish(self.project,self.evaluated,e['_raw_sources'],e['_global_refs'],
                                e['SourceCommit'],e['SourceFingerprint'],False,e['DefineConstants'])

    def test_exact_query_distinguishes_zero_unknown_unresolved(self):
        rows=self.collector.members('Example.Thing','Read','Method')
        self.assertEqual(len(rows),2)
        selected=rows[0]
        self.collector.add(selected,'Case.cs',1,40,'Invocation')
        self.collector.add(selected,'Case.cs',1,40,'Invocation')
        report=self.finish()
        self.assertEqual(len(report['Positions']),1)
        self.assertEqual(report['Targets'],report['Catalog']['Members'])
        def q(row,token=None):
            return query_usage(report,row['DefiningReference']['Sha256'],row['ModuleMvid'],
                               row['MetadataToken'] if token is None else token,row['Kind'],row['MetadataOwner'])
        self.assertEqual(q(selected)['Status'],'observed_matches')
        self.assertEqual(q(rows[1])['Status'],'cataloged_zero_observed')
        self.assertEqual(q(selected,0x0600ff00)['Status'],'not_cataloged')
        self.assertEqual(query_group(report,'Example.Thing','Absent')['Status'],'unresolved_catalog_group')
        self.assertEqual(query_group(report,'Example.Thing','Other')['Status'],'not_cataloged')
        self.assertEqual(query_group(report,'Example.Thing','Size')['Status'],'cataloged')

    def test_fail_closed_identity_operation_position_and_evidence(self):
        row=self.collector.members('Example.Thing','Read','Method')[0]
        forged=copy.deepcopy(row)
        forged['MetadataName']='Other'
        for wrong in (forged,{**row,'MetadataToken':0x060000ff},{**row,'ModuleMvid':'00000000-0000-0000-0000-000000000000'}):
            with self.assertRaises(ValueError):
                self.collector.add(wrong,'Case.cs',1,1,'Invocation')
        for file,line,column,op in (('../Case.cs',1,1,'Invocation'),('Case.cs',True,1,'Invocation'),
                                    ('Case.cs',1,0,'Invocation'),('Case.cs',1,1,'Read')):
            with self.assertRaises(ValueError):
                self.collector.add(row,file,line,column,op)
        prop=self.collector.members('Example.Thing','Size','Property')[0]
        with self.assertRaises(ValueError):
            self.collector.add(prop,'Case.cs',1,1,'Write')
        self.collector.add(row,'Case.cs',1,1,'Invocation')
        report=self.finish()
        for mutation in ('duplicate','wrong_target','wrong_file','different_catalog','wrong_reference','wrong_op'):
            changed=copy.deepcopy(report)
            if mutation=='duplicate':
                changed['Positions'].append(copy.deepcopy(changed['Positions'][0]))
            elif mutation=='wrong_target': changed['Positions'][0]['TargetId']=True
            elif mutation=='wrong_file': changed['Positions'][0]['File']='Unknown.cs'
            elif mutation=='different_catalog': changed['Targets'].pop()
            elif mutation=='wrong_reference': changed['ReferenceInputs'][0]['Sha256']='0'*64
            else: changed['Positions'][0]['Operation']='Read'
            with self.assertRaises(ValueError):
                validate_sidecar(changed)
        self.dll.write_bytes(self.dll.read_bytes()+b'changed')
        with self.assertRaises(ValueError):
            self.finish()

    def test_constructor_identity_read_only_and_nominal_competitor_abstention(self):
        catalog=copy.deepcopy(self.collector.catalog)
        row=copy.deepcopy(catalog['Members'][0])
        row.update(MetadataName='.ctor',DocumentationId='M:Example.Thing.#ctor(System.Int32)',
                   MetadataToken=0x0600abcd,ReturnType='System.Void',ParameterTypes=['System.Int32'],
                   RequiredParameters=True,Constructor=True,NominalParameters=[])
        nominal=copy.deepcopy(row)
        nominal.update(MetadataToken=0x0600abce,ParameterTypes=['Example.Other'],
                       DocumentationId='M:Example.Thing.#ctor(Example.Other)',NominalParameters=[0])
        catalog['Members'] += [row,nominal]
        collector=ExternalUsageCollector(catalog,self.collector._evidence)
        collector.add(row,'Case.cs',1,1,'Read')
        for target,op in ((row,'Invocation'),(row,'Write'),(nominal,'Read')):
            with self.assertRaises(ValueError):
                collector.add(target,'Case.cs',1,1,op)
        for key,value in (('Constructor',False),('IsStatic',True),('ReturnType','System.Int32'),
                          ('NominalParameters',[0]),('DocumentationId','M:Example.Thing..ctor(System.Int32)')):
            changed=copy.deepcopy(catalog)
            changed['Members'][-2][key]=value
            with self.assertRaises(ValueError):
                ExternalUsageCollector(changed)

    def test_opt_in_indexer_identity_and_nominal_key_abstention(self):
        catalog=copy.deepcopy(self.collector.catalog)
        row=copy.deepcopy(next(r for r in catalog['Members'] if r['Kind']=='Property'))
        row.update(MetadataName='Item',MetadataToken=0x1700abc1,
                   DocumentationId='P:Example.Thing.Item(System.Int32)',
                   ParameterTypes=['System.Int32'],Indexer=True,
                   RequiredParameters=True,NominalParameters=[])
        nominal=copy.deepcopy(row)
        nominal.update(MetadataToken=0x1700abc2,
                       DocumentationId='P:Example.Thing.Item(Example.Key)',
                       ParameterTypes=['Example.Key'],NominalParameters=[0])
        catalog['Members'] += [row,nominal]
        with self.assertRaises(ValueError):
            ExternalUsageCollector(catalog)
        catalog['Indexers']=True
        collector=ExternalUsageCollector(catalog,self.collector._evidence)
        self.assertTrue(collector.requested('Item','Indexer'))
        self.assertFalse(collector.requested('Item','Property'))
        collector.add(row,'Case.cs',1,1,'Read')
        report=self.finish(collector)
        self.assertEqual(len(report['Positions']),1)
        validate_sidecar(report)
        for selected,operation in ((nominal,'Read'),(row,'Invocation'),(row,'Write')):
            with self.assertRaises(ValueError):
                collector.add(selected,'Case.cs',1,2,operation)
        for key,value in (('Indexer',False),('RequiredParameters',False),('IsStatic',True),
                          ('ParameterTypes',[]),('NominalParameters',[False]),('NominalParameters',[0])):
            changed=copy.deepcopy(catalog)
            changed['Members'][-2][key]=value
            with self.assertRaises(ValueError):
                ExternalUsageCollector(changed)
        changed=copy.deepcopy(report)
        changed['Positions'][0]['TargetId']=len(catalog['Members'])-1
        with self.assertRaises(ValueError):
            validate_sidecar(changed)

    def test_forwarder_and_nominal_type_proofs_require_exact_physical_chain(self):
        catalog=copy.deepcopy(self.collector.catalog)
        prop=next(row for row in catalog['Members'] if row['Kind']=='Property')
        real=copy.deepcopy(catalog['References'][0])
        facade=copy.deepcopy(real)
        facade['DefiningReference']['FileName']='Facade.dll'
        facade['DefiningReference']['Sha256']='f'*64
        facade['ModuleMvid']='98765432-1234-4321-1234-123456789abc'
        facade['AssemblyIdentity']='Facade, Version=1.0.0.0, Culture=neutral, PublicKeyToken=null'
        catalog['References'].append(facade)
        proof={'ForwardedVia':[facade['AssemblyIdentity']],'ForwardingChains':[[facade,real]]}
        prop.update(proof)
        prop['ReturnType']='Example.Struct'
        prop['ReturnTypeIdentity']={**real,'MetadataOwner':'Example.Struct','MetadataToken':0x02001234,
                                    'TypeKind':'struct','Attribution':'exact',**copy.deepcopy(proof)}
        ExternalUsageCollector(catalog)
        for mutation in ('unknown_origin','wrong_endpoint','cycle','wrong_via','wrong_type_token','wrong_type_owner',
                         'wrong_type_reference','wrong_nested_chain'):
            changed=copy.deepcopy(catalog)
            target=next(row for row in changed['Members'] if row['Kind']=='Property')
            if mutation=='unknown_origin': target['ForwardingChains'][0][0]['ModuleMvid']='aaaaaaaa-1234-4321-1234-123456789abc'
            elif mutation=='wrong_endpoint': target['ForwardingChains'][0][-1]=copy.deepcopy(facade)
            elif mutation=='cycle': target['ForwardingChains'][0].insert(1,copy.deepcopy(facade))
            elif mutation=='wrong_via': target['ForwardedVia']=['Other']
            elif mutation=='wrong_type_token': target['ReturnTypeIdentity']['MetadataToken']=0x06001234
            elif mutation=='wrong_type_owner': target['ReturnTypeIdentity']['MetadataOwner']='Example.Other'
            elif mutation=='wrong_type_reference': target['ReturnTypeIdentity']['DefiningReference']['Sha256']='0'*64
            else: target['ReturnTypeIdentity']['ForwardingChains'][0][-1]=copy.deepcopy(facade)
            with self.assertRaises(ValueError):
                ExternalUsageCollector(changed)

    def test_exact_hierarchy_sidecar_fallback_never_guesses_hidden_group(self):
        catalog=copy.deepcopy(self.collector.catalog)
        real=catalog['References'][0]
        info={'AssemblyIdentity':real['AssemblyIdentity'],'ModuleMvid':real['ModuleMvid'],
              'ReferenceSha256':real['DefiningReference']['Sha256']}
        catalog['Hierarchy']={'Format':'ExternalClassHierarchy/v1','Names':['Size'],
            'Owners':{'Example.Thing':{**info,'DeclaredNames':['Size'],'Base':None},
                      'Example.Derived':{**info,'DeclaredNames':[],'Base':{'MetadataOwner':'Example.Thing',
                                         'AssemblyIdentity':real['AssemblyIdentity'],'SameModule':True}}},
            'BlockedOwners':[],'ForwardedOwners':[]}
        collector=ExternalUsageCollector(catalog)
        self.assertEqual(collector.inherited_property('Example.Derived','Size')['MetadataOwner'],'Example.Thing')
        self.assertIsNone(collector.inherited_property('Example.Derived','Read'))
        modified=copy.deepcopy(catalog)
        modified['Hierarchy']['Owners']['Example.Derived']['DeclaredNames']=['Size']
        self.assertIsNone(ExternalUsageCollector(modified).inherited_property('Example.Derived','Size'))
        modified['Hierarchy']['Owners']['Example.Derived']['ReferenceSha256']='0'*64
        with self.assertRaises(ValueError):
            ExternalUsageCollector(modified)

    def test_default_index_unchanged_opt_in_does_not_publish(self):
        from csharp_syntax_index import build_index
        # Hook ownership and no-output behavior tested independently of
        # future method/property binders' semantic proofs.
        selected=self.collector.members('Example.Thing','Read','Method')[0]
        prop=self.collector.members('Example.Thing','Size','Property')[0]
        def observe(node,method,owner,raw,projected,codec,bindings,aliases,file,name,kind):
            from csharp_syntax import source_position
            pos=source_position(raw,name,codec,file)
            self.collector.add(selected if kind=='Method' else prop,file,pos['line'],pos['column'],
                               'Invocation' if kind=='Method' else 'Read')
        self.collector.observe=Mock(side_effect=observe)
        sidecar=build_index(self.project,self.evaluated,external_usage=self.collector)
        self.assertEqual(sidecar['Format'],FORMAT)
        self.assertEqual(sidecar['Coverage'],COVERAGE)
        self.assertEqual(self.collector.observe.call_count,2)
        self.assertEqual(len(sidecar['Positions']),2)
        self.assertFalse((self.root/'analysis-out').exists())
        manifest=build_index(self.project,self.evaluated)
        before=manifest.read_bytes()
        second=collector_from_evidence(self.project,self.evaluated,self.requests)
        second.observe=Mock()
        build_index(self.project,self.evaluated,external_usage=second)
        self.assertEqual(manifest.read_bytes(),before)


if __name__=='__main__':
    unittest.main()
