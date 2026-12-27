import json
from pathlib import Path
import tempfile
import unittest

from query_index import query_index


class MetadataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'index.json'
        shard = dict(Type='Star.A', Files=['A.cs'], Types=[], Foreign=[],
                     Strings=['Star.Table?', 'Star.Base.Run()', 'Star.I.Run()', 'Class', 'void'],
                     Members=[['Star.A', 'NamedType', [[0, 1, 1]], None, 1, None, None, [], 3],
                              ['.Table', 'Property', [[0, 2, 1]], 0, 16385, None, None, [], None],
                              ['.Run()', 'Method', [[0, 3, 1]], 4, 513, None, 1, [2], None],
                              ['x', 'Local', [[0, 4, 1]], 0, 0, 2, None, [], None]],
                     References=[[1, 0, 5, 1, 2, 1]])
        (self.path.parent / 'A.json').write_text(json.dumps(shard), encoding='utf-8')
        self.data = dict(Format=2, Revision=1, SourceCommit='abc', SourceFingerprint='abc',
                         IsDirty=False, CompilerErrors=[], WorkspaceDiagnostics=[],
                         UnresolvedCandidates=1, Unresolved=[dict(File='A.cs', Line=6, Column=1,
                             Reason='OverloadResolutionFailure', Candidates=['Star.A.Run()'])],
                         Kinds=['Unknown', 'Read'], Flags=dict(Public=1, Override=512, HasGetter=16384),
                         Types=[['Star.A', 'A.json', 'Star.Base', [], None, '', 4, 1]])
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.data), encoding='utf-8')

    def query(self, command, target='', **kwargs):
        return query_index(self.path, command, target, **kwargs)

    def test_symbol(self):
        row = self.query('symbol', 'A.Run')[0]
        self.assertEqual(row['value_type'], 'void')
        self.assertEqual(row['overrides'], 'Star.Base.Run()')
        self.assertEqual(row['implements'], ['Star.I.Run()'])
        self.assertIn('Override', row['flags'])

    def test_typed(self):
        self.assertEqual(self.query('typed', 'Table', kind='Property')['total'], 1)
        row = self.query('typed', 'Star.Table', kind='Local', detail=True)['items'][0]
        self.assertEqual(row['containing_member'], 'Star.A.Run()')
        self.assertEqual(row['containing_member_id'], 'Star.A#2')

    def test_members_references_diagnostics(self):
        row = next(r for r in self.query('members', 'A', detail=True)[0]['items'] if r['name'] == 'Table')
        self.assertEqual(row['flags'], ['Public', 'HasGetter'])
        self.assertEqual(self.query('refs', 'A.Table', detail=True)[0]['value_type'], 'Star.Table?')
        self.assertEqual(self.query('diagnostics')['unresolved']['total'], 1)

    def test_v20(self):
        self.data.pop('Revision')
        self.save()
        self.assertEqual(self.query('refs', 'A.Table')[0]['references'], 1)
        with self.assertRaises(ValueError):
            self.query('typed', 'Table')


if __name__ == '__main__':
    unittest.main()
