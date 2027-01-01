"""Read-only external reference audit tests (no source files required)."""
import hashlib
import json
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest

EXPORT = runpy.run_path(str(Path(__file__).parent / 'tools/export-external-reference-oracle.py'))


class ExternalOracleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.sources = {'Case.cs': 'fake-source-hash'}
        self.common = {'Format':2,'Project':'Fixture.csproj','SourceCommit':'commit',
                       'SourceFingerprint':'tree','IsDirty':False}
        self.roslyn = self.root / 'roslyn' / 'index.json'
        self.python = self.root / 'python' / 'index.json'
        self.python.parent.mkdir()
        self.python.write_text(json.dumps(dict(self.common, Engine='PythonTreeSitter',
            PythonSyntaxSources=self.sources, PythonDefineConstants=['DEBUG'],
            Types=[['Source.Own', 'unused',None,[],None,'unused',0,0,['Case.cs']]])))
        self.roslyn.parent.mkdir()
        entries = []
        def member(name,kind,flags=0,decl=None):
            return [name,kind,decl or [],None,flags,None,None,[],None,[]]
        def add(owner,members,references,decl_files=()):
            filename = f'type-{len(entries)}.json'
            data = {'Type':owner,'Files':['Case.cs'],'Members':members,'References':references,
                    'Strings':[],'Types':[],'Foreign':[]}
            raw = json.dumps(data).encode()
            (self.roslyn.parent / filename).write_bytes(raw)
            entries.append([owner,filename,None,[],None,hashlib.sha256(raw).hexdigest(),
                            len(members),len(references),list(decl_files)])
        add('System.DateTime',[member('.ToString(string)','Method')],
            [[0,0,1,5,None,0],[0,0,1,5,None,0],[-1,0,1,5,None,0]])
        add('System.IO.Stream',[member('.Position','Property')],[[0,0,2,6,None,1],[0,0,3,6,None,2]])
        add('Source.Own',[member('Source.Own','NamedType',decl=[[0,4,1]]),
            member('.Generated()','Method',128),member('.Own()','Method',128,[[0,4,1]])],
            [[1,0,4,5,None,0],[2,0,4,8,None,1]],['Case.cs'])
        add('<anonymous type: int P>',[member('.P','Property',128)],[[0,0,5,5,None,1]])
        add('Unknown.Owner',[member('.Method()','Method'),member('.Method()','Method')],
            [[0,0,6,5,None,0],[1,0,6,5,None,0]])
        add('(int X, int Y)',[member('.P','Property')],[[0,0,7,5,None,1]])
        self.roslyn.write_text(json.dumps(dict(self.common, Engine='Roslyn',AnalysisLevel='Semantic',
            CompilerErrors=[], WorkspaceDiagnostics=[], Flags={'Implicit':128}, Kinds=['Invocation','Read','Write'],
            CSharpOptions={'UnmappedTrees':0,'Sources':[{'Path':'Case.cs'}],'PreprocessorSymbols':['DEBUG']},
            Types=entries)))

    def test_exact_positions_target_copy_artifact_separation(self):
        result = EXPORT['export'](self.roslyn,self.python)
        self.assertEqual(result['distinct_positions'],7)
        self.assertEqual(result['distinct_position_targets'],8)
        self.assertEqual(result['classification']['external_owner_candidate'],{'positions':3,'targets':2})
        self.assertEqual(result['classification']['source_owner_artifact']['positions'],1)
        self.assertEqual(result['classification']['implicit_artifact']['positions'],1)
        self.assertEqual(result['classification']['ambiguous_display'],{'positions':1,'targets':2})
        self.assertEqual(result['classification']['uncertain_owner']['positions'],1)
        self.assertEqual(result['excluded_rows']['source_implicit_declared_rows'],1)
        self.assertEqual(EXPORT['metadata_owner']('string'),'System.String')
        self.assertEqual(EXPORT['metadata_owner']('System.Collections.Generic.List<T>'),'System.Collections.Generic.List`1')
        self.assertIsNone(EXPORT['metadata_owner']('<anonymous type: int Key>'))

    def test_candidate_join_requires_same_snapshot_and_never_reads_payload(self):
        path = self.root / 'candidates.sqlite'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE meta(key TEXT,value TEXT)')
            db.executemany('INSERT INTO meta VALUES(?,?)', [(k,json.dumps(v)) for k,v in {
                'model':'PythonStructuralCandidates','complete':True,'index_digest':hashlib.sha256(self.python.read_bytes()).hexdigest(),
                'source_commit':'commit','source_fingerprint':'tree'}.items()])
            db.execute('CREATE TABLE candidates(file,line,column_no,operation,binding_status,form,expression_kind,payload)')
            db.execute("INSERT INTO candidates VALUES('Case.cs',1,5,'Invocation','unbound_candidate','member','identifier','not-json')")
        result = EXPORT['export'](self.roslyn,self.python,path)
        self.assertEqual(result['rows'][0]['candidate_evidence'],[('unbound_candidate','member','identifier')])
        self.assertEqual(result['rows'][1]['candidate_evidence'],[])
        with sqlite3.connect(path) as db:
            db.execute("UPDATE meta SET value='\"wrong\"' WHERE key='index_digest'")
        with self.assertRaisesRegex(ValueError,'exact Python snapshot'):
            EXPORT['export'](self.roslyn,self.python,path)

    def test_rejects_changed_shard_and_compiler_projection(self):
        manifest = json.loads(self.roslyn.read_text())
        manifest['CSharpOptions']['PreprocessorSymbols'] = []
        self.roslyn.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError,'Compiler file list'):
            EXPORT['export'](self.roslyn,self.python)
        manifest['CSharpOptions']['PreprocessorSymbols'] = ['DEBUG']
        self.roslyn.write_text(json.dumps(manifest))
        (self.roslyn.parent / manifest['Types'][0][1]).write_text('{}')
        with self.assertRaisesRegex(ValueError,'Shard hash'):
            EXPORT['export'](self.roslyn,self.python)


if __name__ == '__main__':
    unittest.main()
