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
