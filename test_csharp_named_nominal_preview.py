"""Identity-only same-class nominal argument hints with lexical and compiler proof."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from csharp_named_index_preview import indexed_named_preview
from csharp_named_preview import apply_insertions
from csharp_syntax_index import build_index
import test_csharp_named_index_preview as base

SOURCE='''using System.Drawing;
namespace N {
    public class Reader : Parent {
        private bool Similar(Color first, Color background, float tolerance=0.1f) {return true;}
        private bool Same(Color first, Color background, int threshold) {return true;}
        public void Run(float tolerance) {
            Color bgColor = default(Color);
            for (int i=0; i<1; i++) {
                Color pixel = default(Color);
                if (Similar(pixel,bgColor,tolerance)) {}
                if (Same(pixel,bgColor,30)) {}
                this.Similar(pixel,bgColor);
            }
        }
    }
    public class Parent {}
}'''
USING='''namespace N {
    public class Reader {
        private bool Hold(Guard item,int radius=2) {return true;}
        public void Run() {
            using (Guard guard=new Guard()) {
                Hold(guard);
            }
        }
    }
    public class Guard : System.IDisposable {public void Dispose() {}}
}'''
TARGET='namespace N { public class Placeholder {} }'


class NominalNamedPreviewTests(unittest.TestCase):
    def fixture(self,d,source=SOURCE):
        return base.IndexedNamedPreviewTests().fixture(d,source,TARGET)

    def test_nominal_identity_own_method(self):
        with tempfile.TemporaryDirectory() as d:
            project,export,index,raw=self.fixture(d)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertEqual(len(result['edits']),8,result)
            after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
            self.assertIn('Similar(first: pixel,background: bgColor,tolerance: tolerance)',after)
            self.assertIn('Same(first: pixel,background: bgColor,threshold: 30)',after)
            self.assertIn('this.Similar(first: pixel,background: bgColor)',after)
            self.assertEqual((project.parent/'Reader.cs').read_bytes(),raw)

    def test_using_resource_identity_and_scope(self):
        for case,expected in [(USING,1),
                             (USING.replace('Guard guard=','var guard='),0),
                             (USING.replace('Hold(guard);\n            }','}\n            Hold(guard);'),0)]:
            with tempfile.TemporaryDirectory() as d:
                project,export,index,raw=self.fixture(d,case)
                result=indexed_named_preview(project,export,'Reader.cs',index)
                self.assertEqual(len(result['edits']),expected,result)
                if expected:
                    self.assertIn('Hold(item: guard)',apply_insertions(raw,result['edits'],'utf-8').decode())

    def test_nominal_abstentions(self):
        variants=[
            SOURCE.replace('Color pixel =','var pixel ='),
            SOURCE.replace('Color pixel =','dynamic pixel ='),
            SOURCE.replace('Color pixel =','object pixel ='),
            SOURCE.replace('Color first','object first'),
            SOURCE.replace('Color first','global::System.Drawing.Color first'),
            SOURCE.replace('float tolerance=0.1f','ref float tolerance'),
            SOURCE.replace('Color pixel = default(Color);','Color pixel = default(Color); Color pixel2=pixel;')
                .replace('Similar(pixel,bgColor,tolerance)','Similar(default(Color),bgColor,tolerance)')
                .replace('Same(pixel,bgColor,30)','Same(default(Color),bgColor,30)')
                .replace('this.Similar(pixel,bgColor)','this.Similar(default(Color),bgColor)'),
            SOURCE.replace('private bool Similar(', 'private bool Similar(object a,object b,float c){return false;}\n        private bool Similar(')
                .replace('private bool Same(', 'private bool Same(object a,object b,int c){return false;}\n        private bool Same('),
            SOURCE.replace('public class Reader','public partial class Reader'),
            SOURCE.replace('public void Run(float tolerance)','public void Run<Color>(float tolerance)'),
            SOURCE.replace('this.Similar(pixel,bgColor)','this.Similar(pixel,bgColor)').replace('Color bgColor = default(Color);','var bgColor = default(Color);'),
        ]
        for count,source in enumerate(variants):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as d:
                project,export,index,raw=self.fixture(d,source)
                result=indexed_named_preview(project,export,'Reader.cs',index)
                # Variant 5 affects Similar, not the separate Same method.
                self.assertEqual(len(result['edits']),3 if count==5 else 0,result)

    @unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                         'Requires genuine Roslyn oracle')
    def test_genuine_roslyn_validates_without_apply(self):
        for framework in ['net9.0','net48']:
            with self.subTest(framework=framework):
                self.genuine(framework,SOURCE,8)
                self.genuine(framework,USING,1)

    def genuine(self,framework,source,count):
        from csharp_named_apply import validation_plan,validate
        from csharp_designer_move import Document
        from csharp_index_evidence import compiler_evidence
        from python_index import evaluate_project
        with tempfile.TemporaryDirectory() as d:
            project,export,_,raw=self.fixture(d,source)
            root=project.parent
            project.write_text(project.read_text().replace('net9.0',framework).replace(
                '</PropertyGroup>','<LangVersion>latest</LangVersion></PropertyGroup>').replace(
                '</Project>','<ItemGroup><Reference Include="System.Drawing" /></ItemGroup></Project>' if framework=='net48' else '</Project>'))
            subprocess.run(['git','-C',str(root),'add',project.name],check=True,capture_output=True)
            subprocess.run(['git','-C',str(root),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
                            'commit','-qm','framework','--allow-empty'],check=True,capture_output=True)
            dll=Path(os.environ['XANYLIZER_TEST_DLL']).resolve()
            env=dict(os.environ,XANYLIZER_UPDATE_AGENTS='0',XANYLIZER_CSHARP_CACHE='0')
            subprocess.run(['dotnet','restore',str(project)],cwd=root,env=env,check=True,capture_output=True)
            subprocess.run(['dotnet',str(dll),'index',str(project)],cwd=root,env=env,check=True,capture_output=True)
            export.write_text(evaluate_project(project,compiler_inputs=True,env=env),encoding='utf-8')
            index=build_index(project,export,replace=True)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertEqual(len(result['edits']),count,result)
            _,_,fingerprint=compiler_evidence(root/'analysis-out/index.json',project)
            validate(project,validation_plan(Document(root/'Reader.cs',root),result['edits'],fingerprint),dll)
            cli=subprocess.run(['dotnet',str(dll),'named-preview',str(project),'--evaluated',str(export),
                                '--file','Reader.cs','--syntax-index',str(index)],cwd=root,
                                env=dict(env,XANYLIZER_PYTHON=sys.executable),text=True,capture_output=True,check=True)
            self.assertEqual(json.loads(cli.stdout)['edits'],result['edits'])
            self.assertEqual((root/'Reader.cs').read_bytes(),raw)
