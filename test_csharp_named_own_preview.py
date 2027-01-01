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
    public class Reader : Parent {
        public void Run(int mode) {
            switch (mode) {
              case 1: Resizes(16); break;
              case 2: Resizes(32); break;
              default: Csizes(64); break;
            }
        }
        private void Resizes(int size) {}
        private void Csizes(int size=0) {}
    }
}'''
TARGET='namespace N { public class Parent { protected void Other(int value) {} } }'

CONDITIONAL_SOURCE=SOURCE.replace('private void Resizes(int size) {}','''private void OtherMethod() {
            try {} catch {
#if DEBUG
                Resizes(128);
#endif
                Resizes(256);
            }
        }
        private void Resizes(int size) {}''')


class IndexedOwnNamedPreviewTests(unittest.TestCase):
    def fixture(self,d,source=SOURCE,target=TARGET):
        return base.IndexedNamedPreviewTests().fixture(d,source,target)

    def test_fully_bound_own_required_method_in_switch(self):
        with tempfile.TemporaryDirectory() as d:
            project,export,index,raw=self.fixture(d)
            result=indexed_named_preview(project,export,'Reader.cs',index,diff=True)
            self.assertEqual(len(result['edits']),3,result)
            after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
            self.assertIn('Resizes(size: 16)',after)
            self.assertIn('Resizes(size: 32)',after)
            self.assertIn('Csizes(size: 64)',after)
            self.assertEqual((project.parent/'Reader.cs').read_bytes(),raw)
            self.assertFalse(result['writes_source'])

    def test_lexical_shadow_and_other_groups_are_not_guessed(self):
        variants=[
            SOURCE.replace('switch (mode)', 'System.Action<int> Resizes = n => {}; switch (mode)'),
            SOURCE.replace('private void Resizes(int size) {}','private void Resizes(int size) {} private void Resizes(object size) {}'),
            SOURCE.replace('private void Resizes(int size)','private void Resizes<T>(int size)'),
            SOURCE.replace('public void Run(int mode)','public static void Run(int mode)')]
        for source in variants:
            with tempfile.TemporaryDirectory() as d:
                project,export,index,_=self.fixture(d,source)
                result=indexed_named_preview(project,export,'Reader.cs',index)
                raw=(project.parent/'Reader.cs').read_bytes()
                after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
                self.assertNotIn('Resizes(size:',after,result)

    def test_unrelated_conditional_body_only(self):
        with tempfile.TemporaryDirectory() as d:
            project,export,index,raw=self.fixture(d,source=CONDITIONAL_SOURCE)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertEqual(len(result['edits']),3,result)
            self.assertGreater(result['skipped_reasons'].get('conditional_caller_body',0),0)
            after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
            self.assertIn('Resizes(128)',after)
            self.assertIn('Resizes(256)',after)
            self.assertIn('Resizes(size: 16)',after)
        # Conditional declarations and conditional-bearing target methods
        # remain outside this proof.
        for source in (
            SOURCE.replace('private void Resizes(int size) {}','\n#if DEBUG\nprivate void Resizes(int size) {}\n#endif\n'),
            SOURCE.replace('private void Resizes(int size) {}','private void Resizes(int size) {\n#if DEBUG\nsize++;\n#endif\n}')):
            with tempfile.TemporaryDirectory() as d:
                project,export,index,raw=self.fixture(d,source=source)
                result=indexed_named_preview(project,export,'Reader.cs',index)
                self.assertNotIn('Resizes(size:',apply_insertions(raw,result['edits'],'utf-8').decode('utf-8'),result)

    @unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                         'Requires genuine Roslyn oracle')
    def test_genuine_roslyn_accepts_own_switch_insertions_without_apply(self):
        from csharp_named_apply import validation_plan,validate
        from csharp_designer_move import Document
        from csharp_index_evidence import compiler_evidence
        from python_index import evaluate_project
        with tempfile.TemporaryDirectory() as d:
            project,export,_,raw=self.fixture(d,source=CONDITIONAL_SOURCE)
            root=project.parent
            dll=Path(os.environ['XANYLIZER_TEST_DLL']).resolve()
            env=dict(os.environ,XANYLIZER_UPDATE_AGENTS='0',XANYLIZER_CSHARP_CACHE='0')
            subprocess.run(['dotnet','restore',str(project)],cwd=root,env=env,check=True,capture_output=True)
            subprocess.run(['dotnet',str(dll),'index',str(project)],cwd=root,env=env,check=True,capture_output=True)
            export.write_text(evaluate_project(project,compiler_inputs=True,env=env),encoding='utf-8')
            index=build_index(project,export,replace=True)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertEqual(len(result['edits']),3,result)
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
