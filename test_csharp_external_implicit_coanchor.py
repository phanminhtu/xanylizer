"""Exact direct getter/indexer common start and independent query validation."""
import copy
import json
import unittest

from csharp_external_usage import ExternalUsageCollector,validate_sidecar
from csharp_external_query import ExternalUsageSession
from csharp_syntax import parse_source
import test_csharp_external_usage as helpers


class ImplicitGetterCoanchorTests(unittest.TestCase):
    def setUp(self):
        self.helper=helpers.ExternalUsageTests()
        self.helper.setUp()

    def tearDown(self): self.helper.tearDown()

    def catalog(self, mismatch=False):
        catalog=copy.deepcopy(self.helper.collector.catalog)
        row=next(r for r in catalog['Members'] if r['Kind']=='Property')
        identity={k:copy.deepcopy(row[k]) for k in ('AssemblyIdentity','DefiningReference','ModuleMvid','Attribution')}
        nominal='Example.Other' if mismatch else 'Example.Thing'
        row.update(ReturnType=nominal,ReturnTypeIdentity={**identity,'MetadataOwner':nominal,'MetadataToken':0x02001234,'TypeKind':'class'})
        idx=copy.deepcopy(row)
        idx.pop('ReturnTypeIdentity')
        idx.update(MetadataName='Item',MetadataToken=0x1700abc4,DocumentationId='P:Example.Thing.Item(System.Int32)',
                   ReturnType='System.Int32',ParameterTypes=['System.Int32'],Indexer=True,RequiredParameters=True,NominalParameters=[],GetterMetadataToken=0x0600abc4)
        catalog['Members'].append(idx);catalog['NominalProperties']=True;catalog['Indexers']=True
        return catalog,row,idx

    def report(self,mismatch=False):
        catalog,prop,idx=self.catalog(mismatch)
        raw=b'class C { void M() { _=Size[0]; } }';codec,tree=parse_source(raw)
        pending=[tree.root_node]
        while pending:
            n=pending.pop()
            if n.type=='element_access_expression':break
            pending.extend(n.named_children)
        collector=ExternalUsageCollector(catalog,self.helper.collector._evidence)
        collector._add_indexer(idx,'Case.cs','Read',n,raw,codec)
        collector._add_implicit_indexer_getter(prop,'Case.cs',n.child_by_field_name('expression'),raw,codec)
        return self.helper.finish(collector)

    def test_exact_shared_start_two_independent_query_identities(self):
        report=self.report();self.assertEqual(len(report['Positions']),2)
        spans=report['IndexerCoanchors'][0]['Spans'];self.assertEqual(len(spans),2)
        self.assertEqual(report['Targets'][spans[0]['TargetId']]['MetadataName'],'Size')
        self.assertEqual(report['Targets'][spans[1]['TargetId']]['MetadataName'],'Item')
        session=ExternalUsageSession(json.dumps(report).encode())
        coords=[]
        for span in spans:
            row=report['Targets'][span['TargetId']]
            result=session.usage(row['DefiningReference']['Sha256'],row['ModuleMvid'],row['MetadataToken'],row['Kind'],row['MetadataOwner'])
            self.assertEqual(result['Status'],'observed_matches');self.assertEqual(len(result['Positions']),1)
            spot=result['Positions'][0];coords.append((spot['File'],spot['Line'],spot['Column']))
        self.assertEqual(coords[0],coords[1])
        self.assertNotEqual(spans[0]['TargetId'],spans[1]['TargetId'])

    def test_wrong_direct_identity_and_tampered_span_abstain_or_reject(self):
        wrong=self.report(mismatch=True);self.assertEqual(len(wrong['Positions']),1);self.assertNotIn('IndexerCoanchors',wrong)
        report=self.report()
        for mutation in ('missing','width','reverse','identity','missing_edge','wrong_operation'):
            changed=copy.deepcopy(report);spans=changed['IndexerCoanchors'][0]['Spans']
            if mutation=='missing':changed.pop('IndexerCoanchors')
            elif mutation=='width':spans[0]['EndColumn']-=1
            elif mutation=='reverse':spans.reverse()
            elif mutation=='missing_edge':changed['Positions'].pop()
            elif mutation=='wrong_operation':spans[0]['Operation']='Write'
            else:
                target=spans[0]['TargetId']
                for rows in (changed['Targets'],changed['Catalog']['Members']):
                    row=rows[target];row['ReturnType']='Example.Other';row['ReturnTypeIdentity']['MetadataOwner']='Example.Other'
            with self.subTest(mutation=mutation):
                with self.assertRaises(ValueError):validate_sidecar(changed)
                with self.assertRaises(ValueError):ExternalUsageSession(json.dumps(changed).encode())


if __name__=='__main__':unittest.main()
