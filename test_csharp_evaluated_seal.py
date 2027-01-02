"""Explicit literal compiler graph reuse, fail closed outside the profile."""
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
from xml.sax.saxutils import escape

from csharp_evaluated_seal import capture,EvaluatedSeal
from csharp_syntax_index import build_index
from test_csharp_external_catalog import fixture

ROOT=Path(__file__).resolve().parent
SOURCE='''class C {
#if FEATURE
 public int Old() { return 1; }
 public int M() { return Old(); }
#endif
}'''


def make_graph(root,reference,framework='net9.0'):
    root=Path(root)
    project=root/'Fixture.csproj'
    project.write_text('<Project><PropertyGroup><TargetFramework>'+framework+
                       '</TargetFramework><DefineConstants>FEATURE</DefineConstants><ImplicitUsings>disable</ImplicitUsings>'
                       '<UsingMicrosoftNETSdk>false</UsingMicrosoftNETSdk></PropertyGroup><Import Project="Graph.props" /></Project>')
    (root/'Graph.props').write_text('<Project><ItemGroup><Compile Include="Case.cs" />'
                                  '<ReferencePath Include="'+escape(str(reference),{'"':'&quot;'})+'" /></ItemGroup></Project>')
    (root/'Case.cs').write_text(SOURCE)
    (root/'.gitignore').write_text('analysis-out/\n')
    for cmd in (['init','-q'],['add','.'],['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture']):
        subprocess.run(['git','-C',str(root),*cmd],check=True,capture_output=True)
    output=root/'analysis-out'
    output.mkdir()
    return project,output/'evaluated.json',output/'input-seal.json'


def synthetic(root):
    reference=root/'Tiny.dll'
    reference.write_bytes(fixture())
    project,evaluated,seal=make_graph(root,reference)
    data={'Properties':{'MSBuildProjectFullPath':str(project),'TargetFramework':'net9.0','DefineConstants':'FEATURE',
                        'ImplicitUsings':'disable','UsingMicrosoftNETSdk':'false','TargetFrameworks':''},
          'Items':{'Compile':[{'Identity':'Case.cs','FullPath':str(root/'Case.cs')}],
                   'ReferencePath':[{'Identity':str(reference),'FullPath':str(reference)}]}}
    evaluated.write_text(json.dumps(data))
    return project,evaluated,seal,reference


def invoke(project,evaluated,seal,*extra,check=True):
    # Prove pure-Python reuse: a configured MSBuild path which cannot run.
    env=dict(os.environ,XANYLIZER_MSBUILD=str(project.parent/'no-msbuild.exe'),
             DOTNET_HOST_PATH=str(project.parent/'no-dotnet.exe'))
    return subprocess.run([sys.executable,str(ROOT/'xanylizer.py'),'index',str(project),'--engine','python',
                           '--evaluated',str(evaluated),'--evaluated-seal',str(seal),*extra],
                          check=check,capture_output=True,text=True,env=env)


class EvaluatedSealTests(unittest.TestCase):
    def test_pure_python_source_edit_reuse_and_guarded_publication(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()  # TemporaryDirectory may use an 8.3 alias on Windows.
            project,evaluated,seal,_=synthetic(root)
            data=capture(project,evaluated,seal)
            self.assertEqual(data['CompileFiles'],['Case.cs'])
            self.assertEqual(set(data['GraphFiles']),{'Fixture.csproj','Graph.props'})
            before=json.loads(invoke(project,evaluated,seal).stdout)
            index=Path(before['index'])
            raw=index.read_bytes()
            initial=json.loads(raw)
            self.assertFalse(initial['EvaluatedGraphReuse']['FreshCompilerClaim'])
            self.assertFalse(initial['CompileListVerified'])
            old_shards=[p.read_bytes() for p in (index.parent/'types').glob('*.json')]
            self.assertTrue(any(b'.Old' in row for row in old_shards))
            (root/'Case.cs').write_text(SOURCE.replace('Old','New'))
            reused=json.loads(invoke(project,evaluated,seal,'--replace').stdout)
            self.assertEqual(reused['evaluated_graph_reuse'],before['evaluated_graph_reuse'])
            self.assertTrue(any(b'.New' in p.read_bytes() for p in (index.parent/'types').glob('*.json')))
            self.assertNotEqual(index.read_bytes(),raw)
            verified=index.read_bytes()
            # A graph edit during binding must not replace the prior valid index.
            guard=EvaluatedSeal(project,evaluated,seal)
            original=EvaluatedSeal.__call__
            def mutate(self,*args):
                graph=root/'Graph.props'
                graph.write_text(graph.read_text()+'\n')
                return original(self,*args)
            with patch.object(EvaluatedSeal,'__call__',mutate):
                with self.assertRaisesRegex(ValueError,'seal changed'):
                    build_index(project,evaluated,replace=True,evaluated_guard=guard)
            self.assertEqual(index.read_bytes(),verified)

    def test_reject_graph_membership_references_export_and_dynamic_constructs(self):
        changes=[
            lambda root,p,e,s,r: (root/'Graph.props').write_text((root/'Graph.props').read_text()+'\n'),
            lambda root,p,e,s,r: (root/'Extra.cs').write_text('class Extra {}'),
            lambda root,p,e,s,r: (root/'Case.cs').unlink(),
            lambda root,p,e,s,r: r.write_bytes(r.read_bytes()+b'x'),
            lambda root,p,e,s,r: e.write_text(e.read_text()+'\n'),
            lambda root,p,e,s,r: p.write_text(p.read_text().replace('<Project>','<Project Sdk="Microsoft.NET.Sdk">',1)),
            lambda root,p,e,s,r: p.write_text(p.read_text().replace('<PropertyGroup>','<PropertyGroup Condition="true">',1)),
            lambda root,p,e,s,r: p.write_text(p.read_text().replace('</Project>','<Target Name="Build" /></Project>')),
            lambda root,p,e,s,r: (root/'Graph.props').write_text((root/'Graph.props').read_text().replace('Case.cs','*.cs')),
            lambda root,p,e,s,r: (root/'Graph.props').write_text((root/'Graph.props').read_text().replace('Case.cs','$(Source).cs')),
        ]
        for count,change in enumerate(changes):
            with self.subTest(count=count),tempfile.TemporaryDirectory() as d:
                root=Path(d).resolve()  # TemporaryDirectory may use an 8.3 alias on Windows.
                project,evaluated,seal,reference=synthetic(root)
                capture(project,evaluated,seal)
                change(root,project,evaluated,seal,reference)
                result=invoke(project,evaluated,seal,check=False)
                self.assertNotEqual(result.returncode,0,result.stdout)
                self.assertFalse((root/'analysis-out'/'python-syntax').exists())

    def test_static_capture_refuses_sdk_import_and_generator(self):
        for replacement in ('<Project Sdk="Microsoft.NET.Sdk">','<Project InitialTargets="Init">'):
            with self.subTest(replacement=replacement),tempfile.TemporaryDirectory() as d:
                root=Path(d).resolve()  # TemporaryDirectory may use an 8.3 alias on Windows.
                project,evaluated,seal,_=synthetic(root)
                project.write_text(project.read_text().replace('<Project>',replacement,1))
                with self.assertRaises(ValueError):
                    capture(project,evaluated,seal)
                self.assertFalse(seal.exists())
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()  # TemporaryDirectory may use an 8.3 alias on Windows.
            project,evaluated,seal,_=synthetic(root)
            graph=root/'Graph.props'
            graph.write_text(graph.read_text().replace('</ItemGroup>','<Analyzer Include="Tiny.dll"/></ItemGroup>'))
            with self.assertRaises(ValueError):
                capture(project,evaluated,seal)
            self.assertFalse(seal.exists())

    @unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANY_CATALOG_NET48_REFERENCE') and
                         os.environ.get('XANY_CATALOG_NET9_REFERENCE'),'Requires genuine CLR refs and MSBuild')
    def test_genuine_net48_net9_literal_evaluation_and_compilation(self):
        from python_index import evaluate_project
        # Find the already selected SDK's csc; no downloads or restore.
        sdks=subprocess.check_output(['dotnet','--list-sdks'],text=True).splitlines()
        version,_,directory=sdks[-1].partition(' [')
        compiler=Path(directory.rstrip(']'))/version/'Roslyn'/'bincore'/'csc.dll'
        self.assertTrue(compiler.is_file())
        for framework,variable in [('net48','XANY_CATALOG_NET48_REFERENCE'),('net9.0','XANY_CATALOG_NET9_REFERENCE')]:
            with self.subTest(framework=framework),tempfile.TemporaryDirectory() as d:
                root=Path(d).resolve()  # TemporaryDirectory may use an 8.3 alias on Windows.
                reference=Path(os.environ[variable]).resolve()
                project,evaluated,seal=make_graph(root,reference,framework)
                evaluated.write_text(evaluate_project(project),encoding='utf-8')
                capture(project,evaluated,seal)
                def compile_source():
                    subprocess.run(['dotnet',str(compiler),'-nologo','-target:library','-nostdlib+','-define:FEATURE',
                                    '-r:'+str(reference),'-out:'+str(root/'analysis-out'/'Fixture.dll'),str(root/'Case.cs')],
                                   check=True,capture_output=True,text=True)
                compile_source()
                before=json.loads(invoke(project,evaluated,seal).stdout)
                (root/'Case.cs').write_text(SOURCE.replace('Old','New'))
                result=json.loads(invoke(project,evaluated,seal,'--replace').stdout)
                self.assertEqual(before['evaluated_graph_reuse'],result['evaluated_graph_reuse'])
                compile_source()
                # For test evidence only, independently reevaluate after the
                # source edit. Physical metadata times may differ, but the
                # literal compiler graph, defines and member paths must not.
                fresh=json.loads(evaluate_project(project))
                original=json.loads(evaluated.read_bytes())
                self.assertEqual(fresh['Properties'],original['Properties'])
                for name in ('Compile','ReferencePath'):
                    self.assertEqual([r['FullPath'] for r in fresh['Items'][name]],
                                     [r['FullPath'] for r in original['Items'][name]])
                print('B60_STATIC_SEAL_PASS',framework,'pure-Python reuse with independently matching graph')
