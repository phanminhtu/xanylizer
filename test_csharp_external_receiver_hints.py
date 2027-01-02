"""Advisory exact receiver-owner groups from one ordinary source V2 pass."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from csharp_candidate_index import build
from csharp_external_request_plan import plan
from csharp_external_receiver_hints import collect,read_hints
from csharp_syntax_index import build_index
from test_csharp_external_catalog import fixture

ROOT=Path(__file__).resolve().parent


def tracked(root):
    (root/'.gitignore').write_text('analysis-out/\nmsbuild.json\nbin/\nobj/\n')
    for cmd in (['init','-q'],['add','.'],['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture']):
        subprocess.run(['git','-C',str(root),*cmd],check=True,capture_output=True)


class ReceiverHintTests(unittest.TestCase):
    def run_index(self,project,evaluated):
        reads=[]
        orig=Path.read_bytes
        def count(p):
            if p.suffix=='.cs':
                reads.append(str(p))
            return orig(p)
        with patch.object(Path,'read_bytes',count):
            plain=build_index(project,evaluated)
        snapshot={p.relative_to(plain.parent).as_posix():p.read_bytes() for p in plain.parent.rglob('*.json')}
        first=list(reads)
        reads.clear()
        hints={}
        with patch.object(Path,'read_bytes',count):
            index=build_index(project,evaluated,replace=True,request_hints=hints)
        self.assertEqual(first,reads)  # no additional source read
        self.assertEqual(snapshot,{p.relative_to(index.parent).as_posix():p.read_bytes() for p in index.parent.rglob('*.json')})
        self.assertEqual(hashlib.sha256(index.read_bytes()).hexdigest(),hints['IndexDigest'])
        hint_file=index.parent.parent/'receiver-hints.json'
        hint_file.write_text(json.dumps(hints))
        candidates=index.parent.parent/'broad.sqlite'
        build(index,candidates,include_external_names=True)
        return index,candidates,hint_file,hints

    def test_advisory_sidecar_same_index_no_extra_reads_and_source_bound_excluded(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            project=root/'Fixture.csproj'
            project.write_text('<Project/>')
            (root/'Case.cs').write_text('''using Alias=global::Example.Thing;
class Source { public void Read() {} public void Noise() {} }
class C { void M(Alias x, Source own) {
 x.Read(); x.Read(); var s=x.Size; own.Read(); own.Noise(); own.Noise(); own.Noise(); own.Noise(); own.Noise();
 } }''')
            (root/'Tiny.dll').write_bytes(fixture())
            tracked(root)
            evaluated=root/'msbuild.json'
            evaluated.write_text(json.dumps({'Properties':{'MSBuildProjectFullPath':str(project),'DefineConstants':''},
                'Items':{'Compile':[{'Identity':'Case.cs'}],'ReferencePath':[{'Identity':'Tiny.dll'}]}}))
            index,candidates,hint_file,hints=self.run_index(project,evaluated)
            cli_output=root/'analysis-out'/'cli-hints.json'
            result_cli=subprocess.run([sys.executable,str(ROOT/'xanylizer.py'),'index',str(project),
                                       '--engine','python','--evaluated',str(evaluated),'--replace',
                                       '--receiver-hints',str(cli_output)],check=True,text=True,capture_output=True)
            self.assertTrue(Path(json.loads(result_cli.stdout)['receiver_hints']).samefile(cli_output))
            self.assertEqual(json.loads(cli_output.read_bytes()),hints)
            self.assertEqual(hints['Suggestions'],[{'Request':'Example.Thing::Read','Count':2},
                                                  {'Request':'Example.Thing::Size','Count':1}])
            orig=Path.read_bytes
            def no_source(p):
                if p.suffix=='.cs':
                    raise AssertionError('Planner read source')
                return orig(p)
            with patch.object(Path,'read_bytes',no_source):
                result=plan(project,evaluated,candidates,max_groups=1,receiver_hint_sidecar=hint_file)
            self.assertEqual(result['Requests'],['Example.Thing::Read'])
            self.assertEqual(result['Suggestions'][0]['ProvedReceiverOwnerHints'],2)
            inherited=plan(project,evaluated,candidates,max_groups=1,receiver_hint_sidecar=hint_file,
                           inherit_receiver_hints=True)
            self.assertEqual(inherited['Requests'],result['Requests'])
            self.assertEqual(inherited['Suggestions'][0]['ProvedReceiverOwnerHints'],2)
            self.assertEqual(inherited['Suggestions'][0]['InheritedDeclaringOwnerHints'],0)
            narrow_before=plan(project,evaluated,candidates,max_groups=1,max_names=1)
            narrow_after=plan(project,evaluated,candidates,max_groups=1,max_names=1,receiver_hint_sidecar=hint_file)
            self.assertNotEqual(narrow_before['Requests'],['Example.Thing::Read'],narrow_before)
            self.assertEqual(narrow_after['Requests'],['Example.Thing::Read'],narrow_after)
            stale=json.loads(hint_file.read_bytes())
            stale['ReferenceAssemblyHashes']={k:'0'*64 for k in stale['ReferenceAssemblyHashes']}
            hint_file.write_text(json.dumps(stale))
            with self.assertRaisesRegex(ValueError,'indexed snapshot'):
                plan(project,evaluated,candidates,max_groups=1,receiver_hint_sidecar=hint_file)
            hints['IndexDigest']='0'*64
            hint_file.write_text(json.dumps(hints))
            with self.assertRaisesRegex(ValueError,'indexed snapshot'):
                plan(project,evaluated,candidates,max_groups=1,receiver_hint_sidecar=hint_file)

    @unittest.skipUnless(shutil.which('dotnet'),'Requires genuine evaluated compiler references')
    def test_genuine_fixed_budget_alias_receiver(self):
        from python_index import evaluate_project
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            project=root/'Fixture.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>')
            # Alias spelling by itself cannot rank the actual member owner.
            # Use many direct same-value accesses; there are many CLR Length
            # declarations. No project source or oracle is read by planner.
            (root/'Case.cs').write_text('''using ZzzBuffer = global::System.Text.StringBuilder;
class C {
  public int M(ZzzBuffer b) { b.Clear(); return '''+' + '.join(['b.Length']*8)+'''; }
}''')
            tracked(root)
            evaluated=root/'msbuild.json'
            env=dict(os.environ,XANYLIZER_UPDATE_AGENTS='0')
            subprocess.run(['dotnet','restore',str(project)],cwd=root,env=env,check=True,capture_output=True)
            evaluated.write_text(evaluate_project(project,compiler_inputs=True,env=env),encoding='utf-8')
            index,candidates,hint_file,hints=self.run_index(project,evaluated)
            group='System.Text.StringBuilder::Length'
            self.assertEqual(hints['Suggestions'],[{'Request':group,'Count':8},
                                                  {'Request':'System.Text.StringBuilder::Clear','Count':1}])
            old=plan(project,evaluated,candidates,max_groups=1,max_names=1)
            new=plan(project,evaluated,candidates,max_groups=1,max_names=1,receiver_hint_sidecar=hint_file)
            self.assertNotEqual(old['Requests'],[group],old)
            self.assertEqual(new['Requests'],[group],new)
            self.assertEqual(new['Suggestions'][0]['ProvedReceiverOwnerHints'],8)
            self.assertGreater(old['CandidateGroups'],1)
            print('B57_FIXED_BUDGET:'+json.dumps({'before':old['Requests'],'after':new['Requests'],
                                                 'candidate_groups_before':old['CandidateGroups'],
                                                 'candidate_groups_after':new['CandidateGroups'],
                                                 'known_receiver_occurrences':8},sort_keys=True))
            # The actual CLI consumes the same advisory hints (no source edits).
            output=root/'analysis-out'/'plan.json'
            subprocess.run([sys.executable,str(ROOT/'xanylizer.py'),'external-plan','--project',str(project),
                            '--msbuild-json',str(evaluated),'--candidates',str(candidates),
                            '--receiver-hints',str(hint_file),'--max-groups','1','--max-names','1','--output',str(output)],
                           check=True,capture_output=True,text=True)
            self.assertEqual(json.loads(output.read_bytes()),new)
