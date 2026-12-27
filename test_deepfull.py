import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import deepfull as df
from query_index import index_status


class DeepFullTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name).resolve()
        self.root = self.repo/'nested project'
        self.root.mkdir()
        self.project = self.root/'Sample.csproj'
        self.project.write_text('<Project />')
        (self.root/'Sample.cs').write_text('class Sample {}\n')
        (self.repo/'README.md').write_text('# Sample\n')
        for args in (['init','-q'],['add','.'],['-c','user.name=Test','-c','user.email=test@example.org','commit','-qm','fixture']):
            subprocess.run(['git',*args],cwd=self.repo,check=True)
        self.out = self.root/'analysis-out'
        self.out.mkdir()
        self.old = self.out/'index.json'
        self.old.write_bytes(b'old')
        self.cache = self.repo/'.git/staranalyzer-cache/csharp/manifest.json'
        self.cache.parent.mkdir(parents=True)
        self.cache.write_bytes(b'cached')
        self.note = self.out/'notes.txt'
        self.note.write_text('keep')

    def export(self, project):
        self.assertFalse(self.old.exists())
        self.assertEqual(project,self.project)
        fingerprint = index_status(self.old,dict(
            Format=2,Revision=3,FingerprintMode='project-tree-v2',Types=[]))['source_fingerprint']
        data = dict(Type='Sample',Files=['Sample.cs'],Types=[],Foreign=[],Strings=[],References=[],
                    Members=[['Sample','NamedType',[[0,1,7]],None,0,None,None,[],None,[[0,1,1,1,16]]]])
        content = json.dumps(data).encode()
        rel = 'types/Sample_'+'a'*24+'.json'
        (self.out/'types').mkdir(exist_ok=True)
        (self.out/rel).write_bytes(content)
        (self.out/'designer').mkdir(exist_ok=True)
        (self.out/'designer/index.json').write_text(json.dumps(dict(
            SourceFingerprint=fingerprint, IsDirty=False, DesignerCount=1)))
        self.old.write_text(json.dumps(dict(Format=2,Revision=3,SourceCommit='fixture',IsDirty=False,
            FingerprintMode='project-tree-v2', SourceFingerprint=fingerprint,Engine='Roslyn',AnalysisLevel='Semantic',
            FileCount=1,SymbolCount=1,ReferenceCount=0,UnresolvedCandidates=0,Unresolved=[],CompilerErrors=[],
            WorkspaceDiagnostics=[],Kinds=['Unknown'],SymbolKinds={},Types=[
                ['Sample',rel,None,[],None,hashlib.sha256(content).hexdigest(),1,0]])))

    def test_success_and_repeat(self):
        with patch.object(df,'native_index',self.export):
            for _ in range(2):
                result,path=df.collect(self.project,'Sample')
                self.assertTrue(result['status']['fresh'],result['status'])
                self.assertEqual(result['designer_count'],1)
                self.assertEqual(len(result['context']['results']),6)
                self.assertTrue(result['context']['files'])
                self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['stats']['symbols'],1)
                self.assertEqual(len(list((self.out/'lookup').glob('*.json'))),64)
                self.assertFalse(self.cache.exists())
                self.assertEqual(self.note.read_text(),'keep')

    def test_designer_mismatch(self):
        def mismatch(project):
            self.export(project)
            (self.out/'designer/index.json').write_text(json.dumps(dict(
                SourceFingerprint='different', IsDirty=False, DesignerCount=0)))
        with patch.object(df,'native_index',mismatch), self.assertRaisesRegex(ValueError,'Designer snapshot'):
            df.collect(self.project)
        self.assertEqual(self.old.read_bytes(),b'old')

    def test_rollback(self):
        def fail(project):
            self.export(project)
            raise RuntimeError('simulated failure')
        with patch.object(df,'native_index',fail), self.assertRaises(RuntimeError):
            df.collect(self.project)
        self.assertEqual(self.old.read_bytes(),b'old')
        self.assertEqual(self.cache.read_bytes(),b'cached')
        self.assertEqual(self.note.read_text(),'keep')
        self.assertFalse((self.out/'designer/index.json').exists())

    def test_ambiguous_project(self):
        (self.root/'Second.csproj').touch()
        with self.assertRaises(ValueError):
            df.project_path(str(self.root))

    def test_unrelated_json(self):
        (self.out/'types').mkdir()
        file=self.out/'types/notes.json'
        file.write_text('keep')
        with self.assertRaises(ValueError):
            df.collect(self.project)
        self.assertEqual(file.read_text(),'keep')
        self.assertEqual(self.old.read_bytes(),b'old')

    def test_dirty_source_is_reported(self):
        (self.root/'Sample.cs').write_text('class Sample { int value; }')
        with patch.object(df,'native_index',self.export):
            result,_=df.collect(self.project)
        self.assertIn('dirty_source',result['status']['reasons'])
        self.assertFalse(result['status']['fresh'])

    def test_no_match(self):
        with patch.object(df,'native_index',self.export):
            result,_=df.collect(self.project,'Absent')
        self.assertFalse(result['context']['complete'])
        self.assertIn('No indexed symbol: Absent',result['context']['warnings'])

    def test_native_flags(self):
        with patch.dict(os.environ,STARANALYZER_DLL=str(self.project)), patch.object(df.subprocess,'run') as run:
            df.native_index(self.project)
            env=run.call_args.kwargs['env']
            self.assertEqual(env['STARANALYZER_CSHARP_CACHE'],'0')
            self.assertEqual(env['STARANALYZER_CPP_CACHE'],'0')
            self.assertEqual(run.call_args.args[0][-2:],['index',str(self.project)])


if __name__ == '__main__':
    unittest.main()
