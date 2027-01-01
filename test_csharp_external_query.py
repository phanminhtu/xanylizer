import copy
import hashlib
import json
import unittest
from pathlib import Path
import tempfile

from csharp_external_query import ExternalUsageSession, read_json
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

    def test_invalid_batch_and_duplicate_json_fields(self):
        for bad in ([],{},[None],[{'member':'x'}],[{'member':'Example.Thing::Read','token':1}],
                    [{**self.requests[-1],'token':True}]):
            with self.assertRaises(ValueError): self.session.batch(bad)
        for raw in (b'{"same":1,"same":2}',b'[NaN]'):
            with self.assertRaises(ValueError): read_json(raw)


if __name__=='__main__':
    unittest.main()
