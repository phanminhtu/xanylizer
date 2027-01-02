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

    def test_nonpublic_indexer_competitor_is_not_usable(self):
        catalog=copy.deepcopy(self.collector.catalog)
        row=copy.deepcopy(next(r for r in catalog['Members'] if r['Kind']=='Property'))
        row.update(MetadataName='Item',MetadataToken=0x1700abc1,
                   DocumentationId='P:Example.Thing.Item(System.Int32)',
                   ParameterTypes=['System.Int32'],Indexer=True,
                   RequiredParameters=True,NominalParameters=[])
        hidden=dict(row,MetadataToken=0x1700abc2,GetterIsPublic=False,
                    DocumentationId='P:Example.Thing.Item(System.String,System.String)',
                    ParameterTypes=['System.String','System.String'])
        catalog['Members'] += [row,hidden]
        catalog['Indexers']=True
        collector=ExternalUsageCollector(catalog,self.collector._evidence)
        collector.add(row,'Case.cs',1,1,'Read')
        with self.assertRaises(ValueError):
            collector.add(hidden,'Case.cs',1,2,'Read')
        report=self.finish(collector)
        changed=copy.deepcopy(report)
        changed['Positions'][0]['TargetId']=len(catalog['Members'])-1
        with self.assertRaises(ValueError):
            validate_sidecar(changed)
        hidden.update(ParameterTypes=['System.String'],DocumentationId='P:Example.Thing.Item(System.String)')
        collector=ExternalUsageCollector(catalog,self.collector._evidence)
        with self.assertRaises(ValueError):
            collector.add(row,'Case.cs',1,1,'Read')
        hidden['GetterIsPublic']=True
        with self.assertRaises(ValueError):
            ExternalUsageCollector(catalog,self.collector._evidence)

    def test_nested_indexer_coanchors_require_real_ast_chain_and_exact_serialized_edges(self):
        from csharp_syntax import parse_source
        catalog=copy.deepcopy(self.collector.catalog)
        row=copy.deepcopy(next(r for r in catalog['Members'] if r['Kind']=='Property'))
        row.update(MetadataName='Item',MetadataToken=0x1700abc3,
                   DocumentationId='P:Example.Thing.Item(System.Int32)',
                   ParameterTypes=['System.Int32'],Indexer=True,RequiredParameters=True,NominalParameters=[])
        other=copy.deepcopy(row)
        other.update(MetadataToken=0x1700abc4,DocumentationId='P:Example.Thing.Item(System.String)',
                     ParameterTypes=['System.String'])
        catalog['Members'] += [row,other]
        catalog['Indexers']=True
        raw=b'class C { void M() { var x = grid[0].Child["a"]; } }'
        codec,tree=parse_source(raw)
        nodes=[]
        pending=[tree.root_node]
        while pending:
            node=pending.pop()
            if node.type=='element_access_expression':
                nodes.append(node)
            pending.extend(node.named_children)
        outer,inner=sorted(nodes,key=lambda node:-node.end_byte)
        collector=ExternalUsageCollector(catalog,self.collector._evidence)
        collector._add_indexer(other,'Case.cs','Read',outer,raw,codec)
        collector._add_indexer(row,'Case.cs','Read',inner,raw,codec)
        report=self.finish(collector)
        self.assertEqual(len(report['Positions']),2)
        self.assertEqual(len(report['IndexerCoanchors']),1)
        spans=report['IndexerCoanchors'][0]['Spans']
        self.assertLess(spans[0]['EndColumn'],spans[1]['EndColumn'])
        validate_sidecar(report)
        for mutation in ('missing','duplicate','single','reverse','wrong_target','wrong_operation','extra'):
            changed=copy.deepcopy(report)
            spans=changed['IndexerCoanchors'][0]['Spans']
            if mutation=='missing': changed.pop('IndexerCoanchors')
            elif mutation=='duplicate': changed['IndexerCoanchors'].append(copy.deepcopy(changed['IndexerCoanchors'][0]))
            elif mutation=='single': spans.pop()
            elif mutation=='reverse': spans.reverse()
            elif mutation=='wrong_target': spans[0]['TargetId']=spans[1]['TargetId']
            elif mutation=='wrong_operation': spans[0]['Operation']='Write'
            else: changed['Positions'].pop()
            with self.subTest(mutation=mutation):
                with self.assertRaises(ValueError): validate_sidecar(changed)
        # Two distinct exact targets on the SAME node are not nested.
        rejected=ExternalUsageCollector(catalog,self.collector._evidence)
        rejected._add_indexer(row,'Case.cs','Read',inner,raw,codec)
        with self.assertRaises(ValueError):
            rejected._add_indexer(other,'Case.cs','Read',inner,raw,codec)
        at=report['Positions'][0]
        with self.assertRaises(ValueError):
            rejected.add(other,at['File'],at['Line'],at['Column'],'Read')

    def test_generic_scalar_property_requires_exact_definition_and_query_mode(self):
        from csharp_external_query import ExternalUsageSession
        catalog=copy.deepcopy(self.collector.catalog)
        row=copy.deepcopy(next(r for r in catalog['Members'] if r['Kind']=='Property'))
        row.update(MetadataOwner='Example.Box'+chr(96)+'1',MetadataName='Count',
                   MetadataToken=0x1700abc5,DocumentationId='P:Example.Box'+chr(96)+'1.Count',
                   GenericOwnerArity=1,DeclaringTypeToken=0x0200abc5)
        catalog['Members'].append(row)
        with self.assertRaises(ValueError): ExternalUsageCollector(catalog)
        catalog['GenericProperties']=True
        collector=ExternalUsageCollector(catalog,self.collector._evidence)
        collector.add(row,'Case.cs',1,1,'Read')
        report=self.finish(collector)
        session=ExternalUsageSession(json.dumps(report).encode())
        args=(row['DefiningReference']['Sha256'],row['ModuleMvid'],row['MetadataToken'],
              row['Kind'],row['MetadataOwner'])
        self.assertEqual(session.usage(*args),query_usage(report,*args))
        self.assertEqual(session.usage(*args)['Status'],'observed_matches')
        self.assertEqual(session.group(row['MetadataOwner'],'Count'),query_group(report,row['MetadataOwner'],'Count'))
        self.assertEqual(session.group(row['MetadataOwner'],'Capacity')['Status'],'not_cataloged')
        for key,value in (('GenericOwnerArity',True),('GenericOwnerArity',2),('DeclaringTypeToken',0x06000111),
                          ('IsStatic',True),('ReturnType','System.Void'),('Indexer',True),
                          ('MetadataOwner','Example.Box'),('ParameterTypes',['System.Int32'])):
            changed=copy.deepcopy(catalog)
            changed['Members'][-1][key]=value
            with self.subTest(key=key,value=value):
                with self.assertRaises(ValueError): ExternalUsageCollector(changed)
        other=copy.deepcopy(row)
        other.update(MetadataName='Capacity',DocumentationId='P:Example.Box'+chr(96)+'1.Capacity',
                     MetadataToken=0x1700abc6,DeclaringTypeToken=0x0200abc6)
        changed=copy.deepcopy(catalog)
        changed['Members'].append(other)
        with self.assertRaises(ValueError): ExternalUsageCollector(changed)

    def test_generic_indexer_exact_owner_key_result_slots_and_query_mode(self):
        from csharp_external_query import ExternalUsageSession
        catalog=copy.deepcopy(self.collector.catalog)
        owner='Example.Map'+chr(96)+'2'
        row=copy.deepcopy(next(r for r in catalog['Members'] if r['Kind']=='Property'))
        row.update(MetadataOwner=owner,MetadataName='Item',MetadataToken=0x1700ab01,
                   DocumentationId='P:'+owner+'.Item('+chr(96)+'0)',ReturnType='!1',ParameterTypes=['!0'],
                   GenericOwnerArity=2,DeclaringTypeToken=0x0200abc5,OwnerParameterSlots=[0],OwnerReturnSlot=1,
                   Indexer=True,GenericIndexer=True,RequiredParameters=True,NominalParameters=[],
                   GetterMetadataToken=0x0600ab01,SetterMetadataToken=0x0600ab02,SetterIsPublic=True)
        catalog['Members'].append(row)
        catalog['Indexers']=True
        with self.assertRaises(ValueError):ExternalUsageCollector(catalog)
        catalog['GenericIndexers']=True
        collector=ExternalUsageCollector(catalog,self.collector._evidence)
        collector.add(row,'Case.cs',1,1,'Read')
        collector.add(row,'Case.cs',1,2,'Write')
        report=self.finish(collector);session=ExternalUsageSession(json.dumps(report).encode())
        args=(row['DefiningReference']['Sha256'],row['ModuleMvid'],row['MetadataToken'],row['Kind'],owner)
        self.assertEqual(session.usage(*args),query_usage(report,*args))
        self.assertEqual(session.usage(*args)['Status'],'observed_matches')
        self.assertEqual(len(session.usage(*args)['Positions']),2)
        self.assertEqual(session.group(owner,'Item')['Status'],'cataloged')
        for field,value in (('GenericIndexer',False),('OwnerReturnSlot',0),('OwnerParameterSlots',[1]),('ReturnType','!!1'),
                            ('GenericOwnerArity',1),('DeclaringTypeToken',0x06000001),('NominalParameters',[0]),
                            ('RequiredParameters',False),('DocumentationId','P:'+owner+'.Item(!0)')):
            changed=copy.deepcopy(catalog);changed['Members'][-1][field]=value
            with self.subTest(field=field,value=value),self.assertRaises(ValueError):ExternalUsageCollector(changed)
        changed=copy.deepcopy(catalog);changed['GenericIndexers']=False
        with self.assertRaises(ValueError):ExternalUsageCollector(changed)

    def test_generic_method_exact_owner_slots_and_query_mode(self):
        from csharp_external_query import ExternalUsageSession
        catalog=copy.deepcopy(self.collector.catalog)
        owner='Example.Box'+chr(96)+'1'
        row=copy.deepcopy(next(r for r in catalog['Members'] if r['Kind']=='Method'))
        row.update(MetadataOwner=owner,MetadataName='Add',MetadataToken=0x0600ab01,
                   DocumentationId='M:'+owner+'.Add('+chr(96)+'0)',ReturnType='System.Void',
                   ParameterTypes=['!0'],OwnerParameterSlots=[0],RequiredParameters=True,
                   GenericOwnerArity=1,DeclaringTypeToken=0x0200abc5)
        catalog['Members'].append(row)
        with self.assertRaises(ValueError):ExternalUsageCollector(catalog)
        catalog['GenericMethods']=True
        prop=copy.deepcopy(next(r for r in catalog['Members'] if r['Kind']=='Property'))
        prop.update(MetadataOwner=owner,MetadataName='Count',MetadataToken=0x1700abc5,
                    DocumentationId='P:'+owner+'.Count',GenericOwnerArity=1,DeclaringTypeToken=0x0200abc5)
        catalog['Members'].append(prop);catalog['GenericProperties']=True
        collector=ExternalUsageCollector(catalog,self.collector._evidence)
        collector.add(row,'Case.cs',1,1,'Invocation')
        collector.add(prop,'Case.cs',1,2,'Read')
        with self.assertRaises(ValueError):collector.add(row,'Case.cs',1,3,'Read')
        report=self.finish(collector)
        session=ExternalUsageSession(json.dumps(report).encode())
        for target in (row,prop):
            args=(target['DefiningReference']['Sha256'],target['ModuleMvid'],target['MetadataToken'],target['Kind'],owner)
            self.assertEqual(session.usage(*args),query_usage(report,*args))
            self.assertEqual(session.usage(*args)['Status'],'observed_matches')
            self.assertEqual(session.group(owner,target['MetadataName'])['Status'],'cataloged')
        for key,value in (('OwnerParameterSlots',[1]),('ParameterTypes',['!!0']),('GenericOwnerArity',True),
                          ('DeclaringTypeToken',0x06000001),('RequiredParameters',False),('IsStatic',True),
                          ('DocumentationId','M:'+owner+'.Add(!0)'),('LinqExtension',True)):
            changed=copy.deepcopy(catalog)
            changed['Members'][-2][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):ExternalUsageCollector(changed)
        changed=copy.deepcopy(catalog);changed['Members'][-2]['DeclaringTypeToken']=0x0200abc6
        with self.assertRaises(ValueError):ExternalUsageCollector(changed)
        changed=copy.deepcopy(catalog);changed['GenericMethods']=False
        with self.assertRaises(ValueError):ExternalUsageCollector(changed)

    def test_exact_linq_where_family_proof_requires_opt_in_and_complete_signatures(self):
        from csharp_external_linq_binding import OWNER,SEQ,PREDICATES
        catalog=copy.deepcopy(self.collector.catalog)
        rows=[]
        for arity in (1,2):
            row=copy.deepcopy(next(r for r in catalog['Members'] if r['Kind']=='Method'))
            row.update(MetadataOwner=OWNER,MetadataName='Where',MetadataToken=0x0600ac00+arity,
                       DocumentationId='M:'+OWNER+'.Where'+chr(96)*2+'1('+SEQ+','+PREDICATES[arity]+')',
                       ReturnType=SEQ,ParameterTypes=[SEQ,PREDICATES[arity]],IsStatic=True,
                       RequiredParameters=True,LinqExtension=True,GenericArity=1,IsExtension=True,
                       PredicateArity=arity)
            rows.append(row)
        catalog['Members']+=rows
        with self.assertRaises(ValueError): ExternalUsageCollector(catalog)
        catalog['LinqExtensions']=True
        collector=ExternalUsageCollector(catalog,self.collector._evidence)
        collector.add(rows[0],'Case.cs',1,1,'Invocation')
        validate_sidecar(self.finish(collector))
        for key,value in (('LinqExtension',False),('GenericArity',True),('GenericArity',2),
                          ('PredicateArity',2),('IsExtension',False),('ParameterTypes',[]),
                          ('RequiredParameters',False),('IsStatic',False)):
            changed=copy.deepcopy(catalog)
            changed['Members'][-2][key]=value
            with self.subTest(key=key,value=value):
                with self.assertRaises(ValueError): ExternalUsageCollector(changed)
        changed=copy.deepcopy(catalog)
        changed['Members'].pop()
        with self.assertRaises(ValueError): ExternalUsageCollector(changed)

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
        # The fixed catalog blocker index must still honor fresh contextual shadows.
        self.assertIsNone(collector.inherited_property('Example.Derived','Size', {'Example.Thing'}))
        for field in ('BlockedOwners','ForwardedOwners'):
            blocked=copy.deepcopy(catalog)
            del blocked['Hierarchy']['Owners']['Example.Thing']
            blocked['Hierarchy'][field]=['Example.Thing']
            self.assertIsNone(ExternalUsageCollector(blocked).inherited_property('Example.Derived','Size'))
        modified=copy.deepcopy(catalog)
        modified['Hierarchy']['Owners']['Example.Derived']['DeclaredNames']=['Size']
        self.assertIsNone(ExternalUsageCollector(modified).inherited_property('Example.Derived','Size'))
        modified['Hierarchy']['Owners']['Example.Derived']['ReferenceSha256']='0'*64
        with self.assertRaises(ValueError):
            ExternalUsageCollector(modified)

    def test_external_model_cache_shares_syntax_not_semantic_results(self):
        from csharp_syntax_index import build_index
        from csharp_external_property_trace import PropertyTrace
        cache=Path(self.evidence_dir.name)/'shared-models.sqlite'
        def collect(use_cache):
            collector=collector_from_evidence(self.project,self.evaluated,self.requests)
            collector.property_trace=PropertyTrace([{'File':'Case.cs','Line':1,'Column':50}])
            result=build_index(self.project,self.evaluated,external_usage=collector,
                               model_cache=cache if use_cache else None)
            return result,collector
        uncached,baseline=collect(False)
        self.assertTrue(uncached['Positions'])
        self.assertFalse((self.root/'analysis-out').exists())
        manifest=build_index(self.project,self.evaluated,model_cache=cache)
        source_before={f.relative_to(manifest.parent):f.read_bytes()
                       for f in manifest.parent.rglob('*') if f.is_file()}
        first,shared=collect(True)
        self.assertEqual(shared.model_cache_stats['hits'],1)
        # External selections include MoveNext and may not reuse source CLR
        # metadata. Never reuse a superset or another selection.
        self.assertEqual(shared.metadata_cache_stats['misses'],1)
        warm,repeated=collect(True)
        self.assertEqual(repeated.model_cache_stats['hits'],1)
        self.assertEqual(repeated.metadata_cache_stats['hits'],1)
        self.assertEqual(uncached,first)
        self.assertEqual(uncached,warm)
        self.assertEqual(baseline.property_trace.positions[('Case.cs',1,50)]['Status'],'observed')
        self.assertEqual(baseline.property_trace.positions,shared.property_trace.positions)
        self.assertEqual(baseline.property_trace.positions,repeated.property_trace.positions)
        changed={f.relative_to(manifest.parent):f.read_bytes()
                 for f in manifest.parent.rglob('*') if f.is_file()}
        self.assertEqual(source_before,changed)
        with self.assertRaisesRegex(ValueError,'outside'):
            build_index(self.project,self.evaluated,model_cache=self.root/'unsafe.sqlite',
                        external_usage=collector_from_evidence(self.project,self.evaluated,self.requests))
        self.assertFalse((self.root/'unsafe.sqlite').exists())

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
