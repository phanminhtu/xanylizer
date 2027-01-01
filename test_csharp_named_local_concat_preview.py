"""Exact indexed source string getter concatenation and explicit local previews."""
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

SOURCE='''using N.Models;
namespace N {
    public class Reader {
        private void Write(int size) {}
        public void Run(int mode) {
            int count = 3;
            this.Write(count);
            Service service = new Service();
            service.Write(count);
            switch(mode) {
                case 1:
                    Receipt row = new Receipt();
                    if (mode > 0) Notice.Show("prefix " + row.Code + " suffix");
                    Notice.Show(row.Code);
                    break;
                default: break;
            }
        }
    }
}'''
TARGET='''namespace N {
    public class Service { public void Write(int count) {} }
    public static class Notice {
        public static void Show(string message) {}
        public static void Show(int parent,string message) {}
    }
}
namespace N.Models {
    public class Receipt { public string Code { get; set; } = ""; }
}'''


class IndexedLocalConcatNamedPreviewTests(unittest.TestCase):
    def fixture(self,d,source=SOURCE,target=TARGET):
        return base.IndexedNamedPreviewTests().fixture(d,source,target)

    def test_explicit_local_this_and_source_getter_string(self):
        with tempfile.TemporaryDirectory() as d:
            project,export,index,raw=self.fixture(d)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
            self.assertEqual(len(result['edits']),4,result)
            self.assertIn('this.Write(size: count)',after)
            self.assertIn('service.Write(count: count)',after)
            self.assertIn('Notice.Show(message: "prefix " + row.Code + " suffix")',after)
            self.assertIn('Notice.Show(message: row.Code)',after)
            self.assertEqual((project.parent/'Reader.cs').read_bytes(),raw)
            self.assertFalse(result['writes_source'])

    def test_unknown_or_nonidentity_getters_and_local_abstain(self):
        variants=[
            (SOURCE.replace('Receipt row =','var row ='),TARGET),
            (SOURCE,TARGET.replace('public string Code','public object Code')),
            (SOURCE,TARGET.replace('public string Code { get; set; } = "";','public Value Code { get; set; } = new Value();').replace(
                'public class Receipt','public class Value { public static string operator +(string left,Value right) => left; } public class Receipt')),
            (SOURCE,TARGET.replace('public string Code','public static string Code')),
            (SOURCE.replace('using N.Models;','using Receipt=N.Models.Receipt;'),TARGET),
            (SOURCE.replace('Receipt row = new Receipt();', 'Receipt row = new Receipt();').replace(
                'default: break;', 'default: Notice.Show("outside " + row.Code); break;'),TARGET),
            (SOURCE,TARGET+' namespace Other { public class Receipt {} }')]
        for source,target in variants:
            with tempfile.TemporaryDirectory() as d:
                project,export,index,raw=self.fixture(d,source,target)
                result=indexed_named_preview(project,export,'Reader.cs',index)
                after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
                if 'outside ' in source:
                    self.assertIn('Notice.Show("outside " + row.Code)',after,result)
                else:
                    self.assertNotIn('Notice.Show(message:',after,result)
        with tempfile.TemporaryDirectory() as d:
            project,export,index,raw=self.fixture(d,SOURCE.replace('int count =','var count ='))
            result=indexed_named_preview(project,export,'Reader.cs',index)
            after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
            self.assertIn('this.Write(count)',after)
            self.assertIn('service.Write(count)',after)

    @unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                         'Requires genuine Roslyn oracle')
    def test_genuine_roslyn_validates_exact_named_formals_without_apply(self):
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
            self.assertEqual(len(result['edits']),4,result)
            source=root/'Reader.cs'
            _,_,fingerprint=compiler_evidence(root/'analysis-out/index.json',project)
            validate(project,validation_plan(Document(source,root),result['edits'],fingerprint),dll)
            cli=subprocess.run(['dotnet',str(dll),'named-preview',str(project),'--evaluated',str(export),
                                '--file','Reader.cs','--syntax-index',str(index)],cwd=root,
                                env=dict(env,XANYLIZER_PYTHON=sys.executable),text=True,capture_output=True,check=True)
            self.assertEqual(json.loads(cli.stdout)['edits'],result['edits'])
            self.assertEqual(source.read_bytes(),raw)

    @unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                         'Requires genuine evaluated compiler references')
    def test_imported_type_with_cli_simple_name_collision_abstains(self):
        from python_index import evaluate_project
        with tempfile.TemporaryDirectory() as d:
            project,export,_,raw=self.fixture(d,SOURCE.replace('Receipt','String'),TARGET.replace('Receipt','String'))
            root=project.parent
            subprocess.run(['dotnet','restore',str(project)],cwd=root,check=True,capture_output=True)
            export.write_text(evaluate_project(project,compiler_inputs=True),encoding='utf-8')
            index=build_index(project,export,replace=True)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
            self.assertEqual(len(result['edits']),2,result)
            self.assertIn('this.Write(size: count)',after)
            self.assertIn('service.Write(count: count)',after)
            self.assertNotIn('Notice.Show(message:',after)
            self.assertEqual((root/'Reader.cs').read_bytes(),raw)

if __name__=='__main__':
    unittest.main()
