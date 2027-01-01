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

SOURCE='''namespace N {
    public class Reader {
        public void Run(int mode) {
            switch (mode) {
              case 1: Csizes(16); break;
              case 2: Log("message"); break;
              default: Log("message", 2); break;
            }
            Notice.Show("one");
            Notice.Show("two", 1);
            Csizes();
        }
        private static void RunStatic() { Log("static"); }
        private void Csizes(int size=0) {}
        private static void Log(string message, int level=0) {}
    }
}'''
TARGET='''using System.IO;
namespace N {
    public static class Notice {
        public static void Show(string message, int level=0) {}
        public static void Show(Stream parent, string message, int level=0) {}
    }
}'''


class IndexedOptionalNamedPreviewTests(unittest.TestCase):
    def fixture(self,d,source=SOURCE,target=TARGET):
        return base.IndexedNamedPreviewTests().fixture(d,source,target)

    def test_required_prefix_and_supplied_optional_identity(self):
        with tempfile.TemporaryDirectory() as d:
            project,export,index,raw=self.fixture(d)
            result=indexed_named_preview(project,export,'Reader.cs',index,diff=True)
            self.assertEqual(len(result['edits']),6,result)
            after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
            self.assertIn('Csizes(size: 16)',after)
            self.assertIn('Log(message: "message")',after)
            self.assertIn('Log(message: "message", level: 2)',after)
            self.assertIn('Log(message: "static")',after)
            self.assertIn('Notice.Show(message: "one")',after)
            # Both static overloads can accept two positionals after
            # omission of trailing defaults; do not rank their conversions.
            self.assertIn('Notice.Show("two", 1)',after)
            self.assertIn('Csizes()',after)
            self.assertEqual((project.parent/'Reader.cs').read_bytes(),raw)
            self.assertFalse(result['writes_source'])

    def test_guard_named_and_unsupported_optional_group(self):
        for target in (
                TARGET.replace('Show(Stream parent, string message, int level=0)','Show(string message, string suffix="")'),
                TARGET.replace('Show(Stream parent, string message, int level=0)','Show(Stream parent, params string[] message)'),
                TARGET.replace('Show(Stream parent, string message, int level=0)','Show<T>(T parent, string message, int level=0)')):
            with tempfile.TemporaryDirectory() as d:
                project,export,index,raw=self.fixture(d,target=target)
                result=indexed_named_preview(project,export,'Reader.cs',index)
                after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
                self.assertNotIn('Notice.Show(message:',after,result)
        source=SOURCE.replace('Log("message");','Log(message: "message");').replace('Log("message", 2);','Log("message", level: 2);')
        with tempfile.TemporaryDirectory() as d:
            project,export,index,raw=self.fixture(d,source=source)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertEqual(len(result['edits']),3,result)

    @unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                         'Requires genuine Roslyn oracle')
    def test_genuine_roslyn_accepts_optional_prefix_without_apply(self):
        from csharp_named_apply import validation_plan,validate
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
            self.assertEqual(len(result['edits']),6,result)
            source=root/'Reader.cs'
            _,_,fingerprint=compiler_evidence(root/'analysis-out/index.json',project)
            validate(project,validation_plan(Document(source,root),result['edits'],fingerprint),dll)
            self.assertEqual(source.read_bytes(),raw)
            cli=subprocess.run(['dotnet',str(dll),'named-preview',str(project),'--evaluated',str(export),
                               '--file','Reader.cs','--syntax-index',str(index)],cwd=root,
                               env=dict(env,XANYLIZER_PYTHON=sys.executable),text=True,capture_output=True,check=True)
            self.assertEqual(json.loads(cli.stdout)['edits'],result['edits'])
            self.assertEqual(source.read_bytes(),raw)

if __name__=='__main__':
    unittest.main()
