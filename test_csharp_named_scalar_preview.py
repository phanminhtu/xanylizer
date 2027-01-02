"""Exact scalar getter and own-field named-argument hint evidence."""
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
        private bool enabled;
        public void Run(int mode) {
            switch (mode) {
              case 1:
                Receipt row = new Receipt();
                enabled = Notice.Check(row.ShiftID, enabled, "Delete " + row.Code);
                break;
              default: break;
            }
        }
    }
}'''
TARGET='''namespace N {
    public static class Notice {
        public static bool Check(int shift,bool active,string message) { return active; }
    }
}
namespace N.Models {
    public class Receipt {
        public int ShiftID { get; set; }
        public string Code { get; set; } = "";
    }
}'''


class ScalarNamedPreviewTests(unittest.TestCase):
    def fixture(self,d,source=SOURCE,target=TARGET):
        return base.IndexedNamedPreviewTests().fixture(d,source,target)

    def test_scalar_own_field(self):
        with tempfile.TemporaryDirectory() as d:
            project,export,index,raw=self.fixture(d)
            result=indexed_named_preview(project,export,'Reader.cs',index)
            self.assertEqual(len(result['edits']),3,result)
            after=apply_insertions(raw,result['edits'],'utf-8').decode('utf-8')
            self.assertIn('Notice.Check(shift: row.ShiftID, active: enabled, message: "Delete " + row.Code)',after)
            self.assertEqual((project.parent/'Reader.cs').read_bytes(),raw)

    def test_abstentions(self):
        variants=[
            (SOURCE,TARGET.replace('public int ShiftID','public long ShiftID')),
            (SOURCE,TARGET.replace('public int ShiftID','public static int ShiftID')),
            (SOURCE,TARGET.replace('get; set; }\n','private get; set; }\n',1)),
            (SOURCE.replace('private bool enabled;','private bool enabled { get; set; }'),TARGET),
            (SOURCE.replace('private bool enabled;', 'private bool enabled;').replace('Receipt row =', 'int enabled = 0; Receipt row ='),TARGET),
            (SOURCE.replace('public class Reader','public partial class Reader'),TARGET),
            (SOURCE.replace('private bool enabled;','private object enabled;'),TARGET),
            (SOURCE.replace('private bool enabled;','private bool enabled;').replace('public void Run','public static void Run'),TARGET),
            (SOURCE.replace('Receipt row =','var row ='),TARGET)]
        for source,target in variants:
            with self.subTest(source=source,target=target), tempfile.TemporaryDirectory() as d:
                project,export,index,raw=self.fixture(d,source,target)
                result=indexed_named_preview(project,export,'Reader.cs',index)
                self.assertFalse(result['edits'],result)

    @unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                         'Requires genuine Roslyn oracle')
    def test_genuine_roslyn_validates_without_apply(self):
        for framework in ['net9.0','net48']:
            with self.subTest(framework=framework):
                self.genuine(framework)

    def genuine(self,framework):
        from csharp_named_apply import validation_plan,validate
        from csharp_designer_move import Document
        from csharp_index_evidence import compiler_evidence
        from python_index import evaluate_project
        with tempfile.TemporaryDirectory() as d:
            project,export,_,raw=self.fixture(d)
            root=project.parent
            project.write_text(project.read_text().replace('net9.0',framework).replace(
                '</PropertyGroup>','<LangVersion>latest</LangVersion></PropertyGroup>'))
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
            self.assertEqual(len(result['edits']),3,result)
            _,_,fingerprint=compiler_evidence(root/'analysis-out/index.json',project)
            validate(project,validation_plan(Document(root/'Reader.cs',root),result['edits'],fingerprint),dll)
            cli=subprocess.run(['dotnet',str(dll),'named-preview',str(project),'--evaluated',str(export),
                                '--file','Reader.cs','--syntax-index',str(index)],cwd=root,
                                env=dict(env,XANYLIZER_PYTHON=sys.executable),text=True,capture_output=True,check=True)
            self.assertEqual(json.loads(cli.stdout)['edits'],result['edits'])
            self.assertEqual((root/'Reader.cs').read_bytes(),raw)
