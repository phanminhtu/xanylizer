import copy
import hashlib
import json
import unittest
from pathlib import Path
import tempfile

from csharp_external_query import ExternalUsageSession, read_json, build_lookup
from csharp_external_usage import query_usage, query_group
import test_csharp_external_usage as usage_tests


class ExternalUsageQueryTests(unittest.TestCase):
    def setUp(self):
        helper=usage_tests.ExternalUsageTests('test_exact_query_distinguishes_zero_unknown_unresolved')
        helper.setUp()
        self.addCleanup(helper.tearDown)
        selected=helper.collector.members('Example.Thing','Read','Method')[0]
        helper.collector.add(selected,'Case.cs',1,40,'Invocation')
        self.data=helper.finish()
        self.raw=json.dumps(self.data).encode()
        self.digest=hashlib.sha256(self.raw).hexdigest()
        self.session=ExternalUsageSession(self.raw,self.digest)
        self.requests=[{'member':'Example.Thing::Read'},
                       {'member':'Example.Thing::Absent'},
                       {'member':'Example.Thing::Other'}]
        for row in self.data['Targets']:
            self.requests.append({'sha256':row['DefiningReference']['Sha256'],'mvid':row['ModuleMvid'],
                'token':row['MetadataToken'],'kind':row['Kind'],'owner':row['MetadataOwner']})

    def test_batch_equals_individual_and_no_mutable_alias(self):
        expected=[]
        for request in self.requests:
            expected.append(query_group(self.data,*request['member'].split('::')) if 'member' in request
                            else query_usage(self.data,**request))
        result=self.session.batch(self.requests)
        self.assertEqual(result['Results'],expected)
        self.assertEqual(result['Snapshot']['SidecarSha256'],self.digest)
        self.assertIn('cataloged_zero_observed',{x['Status'] for x in expected})
        self.assertIn('observed_matches',{x['Status'] for x in expected})
        result['Results'][0]['Members'][0]['MetadataName']='forged'
        result['Snapshot']['SourceCommit']='forged'
        self.assertEqual(self.session.batch(self.requests)['Results'],expected)
        self.assertEqual(self.session.snapshot['SourceCommit'],self.data['SourceCommit'])

    def test_hash_pin_rejects_changed_file_and_snapshot_remains_immutable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'index.json'
            path.write_bytes(self.raw)
            session=ExternalUsageSession.open(path,self.digest)
            path.write_bytes(self.raw+b' ')
            with self.assertRaises(ValueError):
                ExternalUsageSession.open(path,self.digest)
            self.assertEqual(session.snapshot,self.session.snapshot)
        for bad in ('f'*64,'not-a-hash'):
            with self.assertRaises(ValueError): ExternalUsageSession(self.raw,bad)
        corrupt=copy.deepcopy(self.data)
        corrupt['Positions'][0]['TargetId']=True
        with self.assertRaises(ValueError): ExternalUsageSession(json.dumps(corrupt).encode())

    def test_immutable_loader_preserves_position_validation(self):
        from csharp_external_usage import validate_sidecar
        other=next(i for i,r in enumerate(self.data['Targets'])
                   if r['Kind']=='Method' and i!=self.data['Positions'][0]['TargetId'])
        for mutation in ('duplicate','conflicting_target','wrong_operation','wrong_file',
                         'bad_line','bad_column','invalid_target','wrong_catalog'):
            changed=copy.deepcopy(self.data)
            row=changed['Positions'][0]
            if mutation=='duplicate': changed['Positions'].append(copy.deepcopy(row))
            elif mutation=='conflicting_target':
                changed['Positions'].append({**row,'TargetId':other})
            elif mutation=='wrong_operation': row['Operation']='Write'
            elif mutation=='wrong_file': row['File']='../Case.cs'
            elif mutation=='bad_line': row['Line']=True
            elif mutation=='bad_column': row['Column']=0
            elif mutation=='invalid_target': row['TargetId']=-1
            else: changed['Targets'].pop()
            with self.subTest(mutation=mutation):
                with self.assertRaises(ValueError): validate_sidecar(changed)
                with self.assertRaises(ValueError): ExternalUsageSession(json.dumps(changed).encode())

    def test_compact_lookup_requires_both_pins_preserves_all_query_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            sidecar=tmp/'usage.json'
            lookup=tmp/'lookup.json'
            sidecar.write_bytes(self.raw)
            with self.assertRaises(ValueError):
                build_lookup(sidecar,lookup,None)
            self.assertFalse(lookup.exists())
            result=build_lookup(sidecar,lookup,self.digest)
            original_lookup=lookup.read_bytes()
            digest=result['LookupSha256']
            self.assertEqual(digest,hashlib.sha256(original_lookup).hexdigest())
            self.assertEqual(result['SidecarSha256'],self.digest)
            compact=ExternalUsageSession.open_lookup(sidecar,lookup,self.digest,digest)
            self.assertEqual(compact.batch(self.requests),self.session.batch(self.requests))
            self.assertEqual(compact.snapshot,self.session.snapshot)
            for side_pin,lookup_pin in ((None,digest),(self.digest,None),('f'*64,digest),(self.digest,'f'*64)):
                with self.assertRaises(ValueError):
                    ExternalUsageSession.open_lookup(sidecar,lookup,side_pin,lookup_pin)
            with self.assertRaises(ValueError):
                build_lookup(sidecar,lookup,self.digest)
            sidecar.write_bytes(self.raw+b' ')
            with self.assertRaises(ValueError):
                ExternalUsageSession.open_lookup(sidecar,lookup,self.digest,digest)
            with self.assertRaisesRegex(ValueError,'snapshot or validation engine'):
                ExternalUsageSession.open_lookup(sidecar,lookup,hashlib.sha256(sidecar.read_bytes()).hexdigest(),digest)
            sidecar.write_bytes(self.raw)
            lookup.write_bytes(original_lookup+b' ')
            with self.assertRaises(ValueError):
                ExternalUsageSession.open_lookup(sidecar,lookup,self.digest,digest)
            # Even a freshly pinned projection still independently validates
            # exact identities, positions, coanchors and current engine.
            for mutation in ('wrong_target','wrong_engine','duplicate_position','wrong_reference','constructor_flag'):
                payload=read_json(original_lookup)
                data=payload['Projection']
                if mutation=='wrong_target':
                    data['Positions'][0]['TargetId']=True
                elif mutation=='wrong_engine':
                    payload['ValidationEngineSha256']='0'*64
                elif mutation=='duplicate_position':
                    data['Positions'].append(data['Positions'][0])
                elif mutation=='wrong_reference':
                    data['ReferenceInputs'][0]['Sha256']='0'*64
                else:
                    data['Catalog']['ConstructorArity']=False
                forged=json.dumps(payload).encode()
                lookup.write_bytes(forged)
                with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                    ExternalUsageSession.open_lookup(sidecar,lookup,self.digest,hashlib.sha256(forged).hexdigest())
            malformed=copy.deepcopy(self.data)
            malformed['Positions'][0]['TargetId']=True
            raw=json.dumps(malformed).encode()
            sidecar.write_bytes(raw)
            invalid=tmp/'invalid.json'
            with self.assertRaises(ValueError):
                build_lookup(sidecar,invalid,hashlib.sha256(raw).hexdigest())
            self.assertFalse(invalid.exists())

    def test_lookup_keeps_required_qualifier_graph_for_attribute_mode(self):
        graph={'Format':'ExternalClassHierarchy/v1','Names':[],'BlockedOwners':[],
               'ForwardedOwners':[],'Owners':{}}
        data=copy.deepcopy(self.data)
        data['Catalog']['AttributeConstructors']=True
        data['Catalog']['QualifierHierarchy']=copy.deepcopy(graph)
        data['Catalog']['Hierarchy']=copy.deepcopy(graph)
        raw=json.dumps(data).encode()
        digest=hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            sidecar=Path(tmp)/'usage.json'
            lookup=Path(tmp)/'lookup.json'
            sidecar.write_bytes(raw)
            result=build_lookup(sidecar,lookup,digest)
            projection=read_json(lookup.read_bytes())['Projection']
            self.assertEqual(projection['Catalog']['QualifierHierarchy'],graph)
            self.assertNotIn('Hierarchy',projection['Catalog'])
            self.assertNotIn('Targets',projection)
            compact=ExternalUsageSession.open_lookup(sidecar,lookup,digest,result['LookupSha256'])
            self.assertEqual(compact.batch(self.requests),ExternalUsageSession(raw,digest).batch(self.requests))

            # An attribute-mode source missing its mandatory graph must be
            # rejected before compaction. The same holds for a modified compact
            # payload even when its new digest is explicitly supplied.
            malformed=copy.deepcopy(data)
            malformed['Catalog'].pop('QualifierHierarchy')
            invalid_raw=json.dumps(malformed).encode()
            invalid=Path(tmp)/'invalid-source.json'
            invalid.write_bytes(invalid_raw)
            invalid_output=Path(tmp)/'invalid-lookup.json'
            with self.assertRaisesRegex(ValueError,'Attribute constructors require exact qualifier ancestry'):
                build_lookup(invalid,invalid_output,hashlib.sha256(invalid_raw).hexdigest())
            self.assertFalse(invalid_output.exists())
            altered=read_json(lookup.read_bytes())
            altered['Projection']['Catalog'].pop('QualifierHierarchy')
            altered_raw=json.dumps(altered).encode()
            lookup.write_bytes(altered_raw)
            with self.assertRaisesRegex(ValueError,'Attribute constructors require exact qualifier ancestry'):
                ExternalUsageSession.open_lookup(sidecar,lookup,digest,hashlib.sha256(altered_raw).hexdigest())

    def test_lookup_keeps_required_qualifier_graph_for_constructor_enum_mode(self):
        graph={'Format':'ExternalClassHierarchy/v1','Names':[],'BlockedOwners':[],
               'ForwardedOwners':[],'Owners':{}}
        data=copy.deepcopy(self.data)
        catalog=data['Catalog']
        catalog['ConstructorEnumTypes']=['Example.Style']
        catalog['NominalProperties']=True
        catalog['QualifierHierarchy']=copy.deepcopy(graph)
        catalog['Hierarchy']=copy.deepcopy(graph)
        constructor=copy.deepcopy(next(row for row in catalog['Members'] if row['Kind']=='Method'))
        formal=copy.deepcopy(catalog['References'][0])
        formal.update(MetadataOwner='Example.Style',MetadataToken=0x0200ab01,
                      TypeKind='enum',Attribution='exact')
        constructor.update(MetadataName='.ctor',DocumentationId='M:Example.Thing.#ctor(Example.Style)',
                           MetadataToken=0x0600ab01,ReturnType='System.Void',ParameterTypes=['Example.Style'],
                           Constructor=True,RequiredParameters=True,IsStatic=False,NominalParameters=[0],
                           ConstructorEnumParameters=[{'Index':0,'TypeIdentity':formal,
                                                       'Members':[{'Name':'Bold','MetadataToken':0x0400ab01}]}])
        target=len(catalog['Members'])
        catalog['Members'].append(constructor)
        data['Targets'].append(copy.deepcopy(constructor))
        data['Positions'].append({'File':'Case.cs','Line':1,'Column':1,'Operation':'Read','TargetId':target})
        requests=self.requests+[
            {'member':'Example.Thing::.ctor'},
            {'sha256':constructor['DefiningReference']['Sha256'],'mvid':constructor['ModuleMvid'],
             'token':constructor['MetadataToken'],'kind':'Method','owner':'Example.Thing'}]
        raw=json.dumps(data).encode()
        digest=hashlib.sha256(raw).hexdigest()
        original=ExternalUsageSession(raw,digest)
        self.assertEqual(original.batch(requests)['Results'][-1]['Status'],'observed_matches')
        with tempfile.TemporaryDirectory() as tmp:
            sidecar=Path(tmp)/'usage.json'
            lookup=Path(tmp)/'lookup.json'
            sidecar.write_bytes(raw)
            result=build_lookup(sidecar,lookup,digest)
            projection=read_json(lookup.read_bytes())['Projection']
            self.assertEqual(projection['Catalog']['ConstructorEnumTypes'],['Example.Style'])
            self.assertEqual(projection['Catalog']['QualifierHierarchy'],graph)
            self.assertNotIn('Hierarchy',projection['Catalog'])
            self.assertNotIn('Targets',projection)
            compact=ExternalUsageSession.open_lookup(sidecar,lookup,digest,result['LookupSha256'])
            self.assertEqual(compact.batch(requests),original.batch(requests))

            # A valid current sidecar with mandatory qualifier ancestry cannot
            # authorize a compact constructor-enum projection that omits it.
            altered=read_json(lookup.read_bytes())
            altered['Projection']['Catalog'].pop('QualifierHierarchy')
            altered_raw=json.dumps(altered).encode()
            lookup.write_bytes(altered_raw)
            with self.assertRaisesRegex(ValueError,'Constructor enum mode requires exact listed nominal and qualifier evidence'):
                ExternalUsageSession.open_lookup(sidecar,lookup,digest,hashlib.sha256(altered_raw).hexdigest())
            malformed=copy.deepcopy(data)
            malformed['Catalog'].pop('QualifierHierarchy')
            invalid_raw=json.dumps(malformed).encode()
            invalid=Path(tmp)/'invalid-source.json'
            invalid.write_bytes(invalid_raw)
            invalid_output=Path(tmp)/'invalid-lookup.json'
            with self.assertRaisesRegex(ValueError,'Constructor enum mode requires exact listed nominal and qualifier evidence'):
                build_lookup(invalid,invalid_output,hashlib.sha256(invalid_raw).hexdigest())
            self.assertFalse(invalid_output.exists())

    def test_invalid_batch_and_duplicate_json_fields(self):
        for bad in ([],{},[None],[{'member':'x'}],[{'member':'Example.Thing::Read','token':1}],
                    [{**self.requests[-1],'token':True}]):
            with self.assertRaises(ValueError): self.session.batch(bad)
        for raw in (b'{"same":1,"same":2}',b'[NaN]'):
            with self.assertRaises(ValueError): read_json(raw)


if __name__=='__main__':
    unittest.main()
