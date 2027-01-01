import codecs
import hashlib
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from csharp_named_index_preview import indexed_named_preview
from csharp_named_preview import apply_insertions
from csharp_syntax_index import build_index

ROOT = Path(__file__).resolve().parent


class IndexedNamedPreviewTests(unittest.TestCase):
    def fixture(self, directory, source=None, target=None):
        root = Path(directory).resolve()
        project = root / 'Fixture.csproj'
        project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>')
        (root/'Service.cs').write_text(target or 'namespace N { public class Service { public void Write(int count, string text) {} } }')
        source = source or '''namespace N {
    class Reader {
        void Run(global::N.Service service, int number) {
            service.Write(1, "emoji 😀");
            service.Write(number, "other");
        }
    }
}'''
        raw = codecs.BOM_UTF8 + source.replace('\n','\r\n').encode('utf-8')
        (root/'Reader.cs').write_bytes(raw)
        (root/'.gitignore').write_text('analysis-out/\nobj/\nbin/\nmsbuild.json\n')
        export = root/'msbuild.json'
        export.write_text(json.dumps({'Properties':{'MSBuildProjectFullPath':str(project),'DefineConstants':''},
                                     'Items':{'Compile':[{'Identity':'Service.cs'},{'Identity':'Reader.cs'}]}}))
        for args in (['init','-q'],['add','.'],['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture']):
            subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)
        index = build_index(project,export)
        return project,export,index,raw

    def test_cross_type_preview_and_legacy_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            project,export,index,raw=self.fixture(d)
            result=indexed_named_preview(project,export,'Reader.cs',index,diff=True)
            self.assertEqual(len(result['edits']),4,result)
            self.assertFalse(result['semantic'])
            self.assertFalse(result['writes_source'])
            self.assertTrue(result['compiler_validation_required'])
            preview=apply_insertions(raw,result['edits'],'utf-8')
            self.assertIn('service.Write(count: 1, text: "emoji 😀")',preview.decode('utf-8'))
            self.assertIn('service.Write(count: number, text: "other")',preview.decode('utf-8'))
            self.assertEqual((project.parent/'Reader.cs').read_bytes(),raw)
            command=[sys.executable,str(ROOT/'xanylizer.py'),'named-preview',str(project),
                     '--evaluated',str(export),'--file','Reader.cs']
            legacy=json.loads(subprocess.check_output(command,text=True))
            self.assertFalse(legacy['edits'])
            cli=json.loads(subprocess.check_output(command+['--syntax-index',str(index)],text=True))
            self.assertEqual(cli['edits'],result['edits'])

    @unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                         'Requires genuine Roslyn oracle')
    def test_genuine_roslyn_accepts_all_indexed_insertions_without_apply(self):
        from csharp_named_apply import validation_plan, validate
        from csharp_designer_move import Document
        from csharp_index_evidence import compiler_evidence
        from python_index import evaluate_project
        with tempfile.TemporaryDirectory() as d:
            project,export,_,raw=self.fixture(d)
            root=project.parent
            dll=Path(os.environ['XANYLIZER_TEST_DLL']).resolve()
            env=dict(os.environ,XANYLIZER_UPDATE_AGENTS='0',XANYLIZER_CSHARP_CACHE='0')
            subprocess.run(['dotnet','restore',str(project)],cwd=root,env=env,check=True,capture_output=True)
            subprocess.run(['dotnet',str(dll),'index',str(project)],cwd=root,env=env,check=True,capture_output=True)
            export.write_text(evaluate_project(project,compiler_inputs=True,env=env),encoding='utf-8')
            index=build_index(project,export,replace=True)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertEqual(len(result['edits']),4,result)
            source=root/'Reader.cs'
            _,_,fingerprint=compiler_evidence(root/'analysis-out/index.json',project)
            validate(project,validation_plan(Document(source,root),result['edits'],fingerprint),dll)
            self.assertEqual(source.read_bytes(),raw)
            command=['dotnet',str(dll),'named-preview',str(project),'--evaluated',str(export),
                     '--file','Reader.cs','--syntax-index',str(index)]
            result_cli=subprocess.run(command,cwd=root,env=dict(env,XANYLIZER_PYTHON=sys.executable),
                                      check=True,capture_output=True,text=True)
            self.assertEqual(json.loads(result_cli.stdout)['edits'],result['edits'])
            self.assertEqual(source.read_bytes(),raw)

    def test_same_namespace_declared_receiver(self):
        source='namespace N { class Reader { void Run(Service service) { service.Write(1, "x"); } } }'
        with tempfile.TemporaryDirectory() as d:
            project,export,index,_=self.fixture(d,source)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertEqual(len(result['edits']),2,result)

    def test_missing_reverse_target_anchor_is_not_guessed(self):
        with tempfile.TemporaryDirectory() as d:
            project,export,index,_=self.fixture(d)
            manifest=json.loads(index.read_text())
            target=next(r for r in manifest['Types'] if r[0]=='N.Service')
            shard=index.parent/target[1]
            data=json.loads(shard.read_text())
            invocation=manifest['Kinds'].index('SyntaxInvocation')
            data['References']=[r for r in data['References'] if r[4] is None or r[5]!=invocation]
            payload=json.dumps(data,separators=(',',':')).encode()
            shard.write_bytes(payload)
            target[5]=hashlib.sha256(payload).hexdigest()
            index.write_text(json.dumps(manifest),encoding='utf-8')
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertFalse(result['edits'],result)
            self.assertGreater(result['skipped_reasons'].get('unverified_target_reference',0),0)

    def test_rejects_stale_sources_and_evaluation(self):
        with tempfile.TemporaryDirectory() as d:
            project,export,index,raw=self.fixture(d)
            evidence=json.loads(export.read_text())
            evidence['Properties']['DefineConstants']='DEBUG'
            export.write_text(json.dumps(evidence))
            with self.assertRaisesRegex(ValueError,'evaluated inputs'):
                indexed_named_preview(project,export,'Reader.cs',index)
            evidence['Properties']['DefineConstants']=''
            export.write_text(json.dumps(evidence))
            (project.parent/'Reader.cs').write_bytes(raw+b' ')
            with self.assertRaisesRegex(ValueError,'fresh Python Syntax'):
                indexed_named_preview(project,export,'Reader.cs',index)

    def test_unsupported_signatures_and_calls_are_never_suggested(self):
        variants=[
            ('namespace N { public class Service { public void Write(int count, string text = "") {} } }', None),
            ('namespace N { public class Service { public void Write<T>(int count, string text) {} } }', None),
            ('namespace N { public class Service { public void Write(int count, string text) {} public void Write(object count, string text) {} } }', None),
            (None,'namespace N { class Reader { void Run(global::N.Service service) { service.Write(count: 1, text: "x"); } } }'),
            (None,'namespace N { class Reader { void Run(global::N.Service service, dynamic value) { service.Write(value, "x"); } } }'),
            (None,'namespace N { class Reader { void Run(global::N.Service service) { System.Action action = () => service.Write(1, "x"); } } }')]
        for target,source in variants:
            with self.subTest(target=target,source=source),tempfile.TemporaryDirectory() as d:
                project,export,index,_=self.fixture(d,source,target)
                result=indexed_named_preview(project,export,'Reader.cs',index)
                self.assertFalse(result['edits'],result)

if __name__=='__main__':
    unittest.main()
