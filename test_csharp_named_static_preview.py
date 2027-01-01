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
        public bool Run(int mode) {
            switch (mode) {
              case 1:
                if (!Notice.YesNo("continue?")) return false;
                Notice.Show("hello");
                break;
              case 2:
                Notice.Show("second");
                break;
            }
            return true;
        }
    }
}'''
TARGET='''using System.IO;
namespace N {
    public static class Notice {
        public static void Show(Stream parent, string message) {}
        public static void Show(string message) {}
        public static bool YesNo(Stream parent, string message) => true;
        public static bool YesNo(string message) => true;
    }
}'''


class IndexedStaticNamedPreviewTests(unittest.TestCase):
    def fixture(self,d,source=SOURCE,target=TARGET):
        return base.IndexedNamedPreviewTests().fixture(d,source,target)

    def test_static_arity_groups_with_nested_statements(self):
        with tempfile.TemporaryDirectory() as d:
            project,export,index,raw=self.fixture(d)
            result=indexed_named_preview(project,export,'Reader.cs',index,diff=True)
            self.assertEqual(len(result['edits']),3,result)
            after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
            self.assertIn('Notice.YesNo(message: "continue?")',after)
            self.assertIn('Notice.Show(message: "hello")',after)
            self.assertIn('Notice.Show(message: "second")',after)
            self.assertEqual((project.parent/'Reader.cs').read_bytes(),raw)
            self.assertFalse(result['semantic'])
            self.assertFalse(result['writes_source'])

    def test_static_group_guards(self):
        for target in (
            TARGET.replace('Show(Stream parent, string message)','Show(string message, int count=0)'),
            TARGET.replace('Show(Stream parent, string message)','Show(object message)'),
            TARGET.replace('Show(Stream parent, string message)','Show<T>(Stream parent, string message)'),
            TARGET.replace('Show(Stream parent, string message)','Show(Stream parent, params string[] message)')):
            with tempfile.TemporaryDirectory() as d:
                project,export,index,raw=self.fixture(d,target=target)
                result=indexed_named_preview(project,export,'Reader.cs',index)
                after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
                self.assertNotIn('Notice.Show(message:',after,result)
                self.assertIn('Notice.YesNo(message:',after,result)

    def test_regions_are_not_conditional_projection(self):
        target=TARGET.replace('public static class Notice {','public static class Notice {\n#region Messages').replace(
            'public static bool YesNo(string message) => true;','public static bool YesNo(string message) => true;\n#endregion Messages')
        with tempfile.TemporaryDirectory() as d:
            project,export,index,_=self.fixture(d,target=target)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertEqual(len(result['edits']),3,result)
        target=target.replace('#region Messages','#if DEBUG').replace('#endregion Messages','#endif')
        with tempfile.TemporaryDirectory() as d:
            project,export,index,_=self.fixture(d,target=target)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertFalse(result['edits'],result)

    def test_value_shadow_is_not_a_static_qualifier(self):
        source='''namespace N { public class Other { public void Show(string message) {} }
          public class Reader { void Run() { var Notice=new Other(); Notice.Show("x"); } } }'''
        with tempfile.TemporaryDirectory() as d:
            project,export,index,_=self.fixture(d,source=source)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertFalse(result['edits'],result)

    @unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                         'Requires genuine Roslyn oracle')
    def test_genuine_roslyn_accepts_static_arity_insertions_without_apply(self):
        from csharp_named_apply import validation_plan,validate
        from csharp_designer_move import Document
        from csharp_index_evidence import compiler_evidence
        from python_index import evaluate_project
        with tempfile.TemporaryDirectory() as d:
            target=TARGET.replace('public static class Notice {','public static class Notice {\n#region Messages').replace(
                'public static bool YesNo(string message) => true;','public static bool YesNo(string message) => true;\n#endregion Messages')
            project,export,_,raw=self.fixture(d,target=target)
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
