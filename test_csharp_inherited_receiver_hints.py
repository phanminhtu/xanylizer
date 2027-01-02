"""Advisory inherited declaring owners from exact CLR class metadata."""
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from csharp_external_receiver_hints import nearest_declaring_owner
from csharp_external_request_plan import plan
import test_csharp_external_receiver_hints as base

ROOT=Path(__file__).resolve().parent


class InheritedReceiverHintTests(unittest.TestCase):
    def test_exact_assembly_chain_and_nearest_name_blockers(self):
        leaf='N.Leaf'
        ancestor='N.Parent'
        base_row={'MetadataOwner':ancestor,'AssemblyIdentity':'assemblyA','SameModule':True}
        identity={'AssemblyIdentity':'assemblyA','ModuleMvid':'mvidA','ReferenceSha256':'hashA'}
        graph={'Format':'ExternalClassHierarchy/v1','Names':['Label'],'BlockedOwners':[],
               'ForwardedOwners':[], 'Owners':{
                   leaf:{**identity,'DeclaredNames':[],'Base':base_row},
                   ancestor:{**identity,'DeclaredNames':['Label'],'Base':None}}}
        self.assertEqual(nearest_declaring_owner(graph,leaf,'Label'),ancestor)
        self.assertIsNone(nearest_declaring_owner(graph,leaf,'Label',{ancestor}))
        graph['Owners'][leaf]['DeclaredNames']=['Label']
        self.assertIsNone(nearest_declaring_owner(graph,leaf,'Label'))
        graph['Owners'][leaf]['DeclaredNames']=[]
        graph['Owners'][ancestor]['ModuleMvid']='another'
        self.assertIsNone(nearest_declaring_owner(graph,leaf,'Label'))
        graph['Owners'][ancestor]['ModuleMvid']='mvidA'
        graph['BlockedOwners']=[ancestor]
        self.assertIsNone(nearest_declaring_owner(graph,leaf,'Label'))
        graph['BlockedOwners']=[]
        graph['ForwardedOwners']=[ancestor]
        self.assertIsNone(nearest_declaring_owner(graph,leaf,'Label'))
        graph['ForwardedOwners']=[]
        graph['Owners'][ancestor]['AssemblyIdentity']='assemblyB'
        self.assertIsNone(nearest_declaring_owner(graph,leaf,'Label'))
        base_row['SameModule']=False
        self.assertIsNone(nearest_declaring_owner(graph,leaf,'Label'))
        graph['Owners'][ancestor]['ForwardedVia']=['assemblyA']
        self.assertEqual(nearest_declaring_owner(graph,leaf,'Label'),ancestor)
        graph['Owners'].pop(ancestor)
        self.assertIsNone(nearest_declaring_owner(graph,leaf,'Label'))

    @unittest.skipUnless(shutil.which('dotnet'),'Requires genuine evaluated compiler references')
    def test_genuine_fixed_budget_inherited_alias_receiver(self):
        # NET48 fixture uses ordinary cached reference assemblies when available.
        from python_index import evaluate_project
        for framework in ('net9.0','net48'):
            with self.subTest(framework=framework), tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                project=root/'Fixture.csproj'
                project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>'+framework+
                                   '</TargetFramework><LangVersion>latest</LangVersion></PropertyGroup></Project>')
                (root/'Case.cs').write_text('''using AliasWriter = global::System.IO.StringWriter;
class C { string M(AliasWriter writer) {return '''+' + '.join(['writer.NewLine']*8)+''';} }''')
                base.tracked(root)
                evaluated=root/'msbuild.json'
                env=dict(os.environ,XANYLIZER_UPDATE_AGENTS='0')
                subprocess.run(['dotnet','restore',str(project)],cwd=root,env=env,check=True,capture_output=True)
                evaluated.write_text(evaluate_project(project,compiler_inputs=True,env=env),encoding='utf-8')
                index,candidates,hint_file,hints=base.ReceiverHintTests().run_index(project,evaluated)
                receiver='System.IO.StringWriter::NewLine'
                declaring='System.IO.TextWriter::NewLine'
                self.assertEqual(hints['Suggestions'],[{'Request':receiver,'Count':8}])
                reads=[]
                original=Path.read_bytes
                def count(p):
                    if p.suffix=='.cs':
                        raise AssertionError('Planner must not read source')
                    if p.suffix.lower()=='.dll':
                        reads.append(str(p))
                    return original(p)
                with patch.object(Path,'read_bytes',count):
                    before=plan(project,evaluated,candidates,max_groups=1,max_names=1,receiver_hint_sidecar=hint_file)
                    baseline=list(reads)
                    reads.clear()
                    after=plan(project,evaluated,candidates,max_groups=1,max_names=1,receiver_hint_sidecar=hint_file,
                               inherit_receiver_hints=True)
                self.assertEqual(baseline,reads)  # same CLR bytes read once
                self.assertNotEqual(before['Requests'],[declaring],before)
                self.assertEqual(after['Requests'],[declaring],after)
                self.assertEqual(after['Suggestions'][0]['InheritedDeclaringOwnerHints'],8)
                self.assertEqual(after['Suggestions'][0]['ProvedReceiverOwnerHints'],0)
                self.assertEqual(before['CandidateGroups'],after['CandidateGroups'])
                print('B59_INHERITED_FIXED_BUDGET:'+json.dumps({'framework':framework,'before':before['Requests'],
                      'after':after['Requests'],'candidate_groups':after['CandidateGroups'],'inherited_occurrences':8}))
                output=root/'analysis-out'/'inherited-plan.json'
                subprocess.run([sys.executable,str(ROOT/'xanylizer.py'),'external-plan','--project',str(project),
                                '--msbuild-json',str(evaluated),'--candidates',str(candidates),
                                '--receiver-hints',str(hint_file),'--inherit-receiver-hints',
                                '--max-groups','1','--max-names','1','--output',str(output)],
                               check=True,capture_output=True,text=True)
                self.assertEqual(json.loads(output.read_bytes()),after)
                # A source collision on the candidate ancestor or an older
                # sidecar without the explicit collision inventory must not
                # manufacture a nearest-declaring-owner hint.
                hints['SourceExternalTypeCollisions']=['System.IO.TextWriter']
                hint_file.write_text(json.dumps(hints))
                blocked=plan(project,evaluated,candidates,max_groups=1,max_names=1,receiver_hint_sidecar=hint_file,
                             inherit_receiver_hints=True)
                self.assertFalse(blocked['Suggestions'][0]['InheritedDeclaringOwnerHints'])
                del hints['SourceExternalTypeCollisions']
                hint_file.write_text(json.dumps(hints))
                with self.assertRaisesRegex(ValueError,'fresh sidecar'):
                    plan(project,evaluated,candidates,receiver_hint_sidecar=hint_file,inherit_receiver_hints=True)
