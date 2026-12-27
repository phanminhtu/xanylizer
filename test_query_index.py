import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from query_index import query_index, query_strings, PATHS_SOURCE


class QueryIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.folder = self.root / 'analysis-out'
        (self.folder / 'types').mkdir(parents=True)
        self.path = self.folder / 'index.json'
        self.entries = []
        self.write_shard('Star.A', 'a', [['Star.A', 'NamedType', [[0, 1, 1]]],
                                       ['.P', 'Property', [[0, 2, 1]]],
                                       ['.Run()', 'Method', [[0, 3, 1]]]],
                         ['Star.B'], [[0, '.Use()', 'Method', None]],
                         [[1, 0, 4, 2, 2, 1], [1, 1, 5, 3, -1, 2]])
        self.write_shard('Star.B', 'b', [['Star.B', 'NamedType', [[1, 1, 1]]],
                                       ['.Use()', 'Method', [[1, 2, 1]]]],
                         ['Star.A'], [[0, '.P', 'Property', None]],
                         [[-1, 1, 5, 3, 1, 2]], base='Star.A')
        self.write_shard('Star.A.Nested', 'n', [['Star.A.Nested', 'NamedType', [[0, 6, 1]]]],
                         [], [], [[0, 0, 7, 2, None, 1]], owner='Star.A')
        self.data = dict(Format=2, Revision=2, SourceCommit='abc', SourceFingerprint='',
                         IsDirty=False, CompilerErrors=[], WorkspaceDiagnostics=[],
                         UnresolvedCandidates=0, FileCount=2, SymbolCount=6, ReferenceCount=3,
                         SymbolKinds={'NamedType': 3, 'Property': 1, 'Method': 2},
                         Kinds=['Unknown', 'Read', 'Write', 'ReadWrite', 'Invocation'],
                         Types=self.entries)
        self.save()

    def write_shard(self, name, key, members, types, foreign, refs, base=None, owner=None):
        path = 'types/' + key + '.json'
        shard = dict(Type=name, Files=['a.cs', 'b.cs'], Types=types, Members=members,
                     Foreign=foreign, References=refs)
        content = json.dumps(shard).encode()
        (self.folder / path).write_bytes(content)
        self.entries.append([name, path, base, [], owner, hashlib.sha256(content).hexdigest(),
                             len(members), len(refs)])

    def save(self):
        self.path.write_text(json.dumps(self.data), encoding='utf-8')

    def query(self, command, target='', **kwargs):
        return query_index(self.path, command, target, **kwargs)

    def test_references(self):
        rows = self.query('refs', 'A.P', detail=True)[0]['items']
        self.assertEqual([r['member'] for r in rows], ['Star.A.Run()', 'Star.B.Use()'])
        self.assertEqual(self.query('refs', 'Star.A.P', kind='Write')[0]['references'], 1)
        self.assertEqual(self.query('refs', 'Star.A#1', limit=1)[0]['total'], 2)

    def test_calls(self):
        self.assertEqual(self.query('calls', 'B.Use', detail=True)[0]['items'][0]['member'], 'Star.A.P')
        self.assertEqual(self.query('calls', 'A.Run')[0]['references'], 1)

    def test_types(self):
        self.assertEqual(self.query('refs', 'A.Nested', detail=True)[0]['items'][0]['member'], '')
        self.assertEqual(self.query('inheritance', 'A')[0]['direct_derived']['items'], ['Star.B'])
        self.assertIn('Nested', [r['name'] for r in self.query('members', 'A')[0]['items']])
        self.assertEqual(self.query('search', 'Use')['total'], 1)
        self.assertEqual(self.query('stats')['references'], 3)

    def test_status(self):
        def git(*args):
            return subprocess.check_output(['git', '-C', str(self.root), *args]).decode().strip()

        git('init', '-q')
        git('config', 'user.email', 'test@example.invalid')
        git('config', 'user.name', 'Test')
        (self.root / 'Star.csproj').write_text('project')
        git('add', 'Star.csproj')
        git('commit', '-qm', 'source')
        raw = git('-c', 'core.quotePath=true', 'ls-tree', '-r', 'HEAD', '--', *PATHS_SOURCE)
        self.data['SourceFingerprint'] = hashlib.sha256(raw.encode()).hexdigest()
        self.save()
        self.assertTrue(self.query('status')['fresh'])
        git('add', 'analysis-out')
        git('commit', '-qm', 'index only')
        self.assertTrue(self.query('status')['fresh'])
        (self.root / 'Star.csproj').write_text('changed')
        self.assertIn('dirty_source', self.query('status')['reasons'])
        git('restore', 'Star.csproj')
        (self.folder / 'types/a.json').write_text('{}')
        self.assertFalse(self.query('status')['fresh'])

    def test_v1_compatibility(self):
        self.path.write_text(json.dumps(dict(Format=1, Files=['a.cs'], Kinds=['Read'],
            Symbols=[dict(Name='Star.A.P', Kind='Property', Owner='Star.A', Declarations=[[0, 1, 1]])],
            References=[[0, 0, 2, 1, -1, 0]])), encoding='utf-8')
        self.assertEqual(self.query('refs', 'A.P')[0]['references'], 1)


    def test_encoding_errors_without_index(self):
        subprocess.check_call(['git', 'init', '-q', str(self.root)])
        original = '\u00d0\u00e3ng Ky\u00ec Kha\u00ecch M\u00f5\u00eci'
        expected = '\u0110\u0103ng K\u00fd Kh\u00e1ch M\u1edbi'
        (self.root / 'dialog.cs').write_text(
            'Title = "' + original + '";\nTitle = "' + expected + '";\n',
            encoding='utf-8')
        (self.root / 'bad.resx').write_text('<value>' + original + '</value>', encoding='utf-8')
        (self.root / 'analysis-out' / 'ignored.cs').write_text(original, encoding='utf-8')
        result = query_strings(self.root, 0)
        self.assertEqual(result['files_scanned'], 2)
        self.assertEqual(result['total'], 2)
        self.assertEqual({row['file'] for row in result['items']}, {'dialog.cs', 'bad.resx'})
        self.assertTrue(all(expected in row['suggested'] for row in result['items']))
        self.assertEqual(len(query_strings(self.root, 1, 1)['items']), 1)
        self.assertTrue(result['complete'])


if __name__ == '__main__':
    unittest.main()
