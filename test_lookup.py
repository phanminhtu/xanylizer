import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from query_index import build_lookup, lookup, query_index, read_lookup, symbol_bucket


class LookupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.index = self.root / 'index.json'
        data = dict(Format=2, SourceCommit='abc', IsDirty=False, Engine='Roslyn',
                    AnalysisLevel='Semantic', Flags={'Extension': 8}, Types=[],
                    UnresolvedCandidates=0, CompilerErrors=[], WorkspaceDiagnostics=[])
        for owner, names, refs in [
                ('A', ['.Run(int)', '.Run(string)', '.Unused()', '.NhoHon()', '.NhỏHơn()', '.Đặt_Phòng()', '.kiemtraphongtrong()'], [(0, 0), (0, 1), (1, 0)]),
                ('B', ['.Run(int)', '.Read<T>()'], [(-1, 0), (0, 0)])]:
            members = [[name, 'Method', [], None, 8 if owner == 'A' else 0] for name in names]
            content = json.dumps(dict(Type=owner, Files=['a.cs', 'b.cs'], Members=members,
                                      References=[[t, f, 1, 1, 0, 4] for t, f in refs])).encode()
            file = self.root / (owner + '.json')
            file.write_bytes(content)
            data['Types'].append([owner, file.name, None, [], None, hashlib.sha256(content).hexdigest()])
        self.index.write_text(json.dumps(data))
        build_lookup(self.index)

    def test_compact_page_and_legacy(self):
        page = self.root / 'lookup' / (symbol_bucket('nhohon') + '.json')
        self.assertIn('NhỏHơn', page.read_text(encoding='utf-8'))
        page = self.root / 'lookup' / (symbol_bucket('run') + '.json')
        data = json.loads(page.read_bytes())
        self.assertEqual(data['version'], 2)
        self.assertIn('Method', data['strings'])
        result = lookup(self.index, 'Run', detail=True)
        self.assertNotIn('strings', result)
        strings = data.pop('strings')
        for table in ('symbols', 'vi'):
            for group in data[table].values():
                for row in group:
                    for col in (0, 2, 3):
                        if type(row[col]) is int:
                            row[col] = strings[row[col]]
                    row[4] = bool(row[4])
        data['version'] = 1
        page.write_bytes(json.dumps(data).encode())
        result['version'] = 1
        self.assertEqual(lookup(self.index, 'Run', detail=True), result)

    def test_type_ids(self):
        data = json.loads(self.index.read_bytes())
        data.update(Revision=3, SourceFingerprint='test', TypeNames=['A', 'I'], Kinds=[], SymbolCount=5,
                    SymbolKinds={}, ReferenceCount=3, FileCount=2)
        data['Types'][1][2:5] = [0, [1], 0]
        self.index.write_text(json.dumps(data))
        row = query_index(self.index, 'inheritance', 'B')[0]
        self.assertEqual((row['base'], row['interfaces']), ('A', ['I']))
        self.assertIn('B', query_index(self.index, 'inheritance', 'A')[0]['direct_derived']['items'])
        self.assertIn('B', [r['name'] for r in query_index(self.index, 'members', 'A')[0]['items']])

    def test_vietnamese(self):
        import unicodedata
        for term in ['ĐẶT PHÒNG', 'dat phong', unicodedata.normalize('NFD', 'ĐặtPhòng')]:
            self.assertEqual(lookup(self.index, term, vi=True)['items'][0]['symbol'], 'A.Đặt_Phòng()')
        self.assertEqual(lookup(self.index, 'kiểm tra phòng trống', vi=True)['total'], 1)
        self.assertEqual(lookup(self.index, 'dat phong')['total'], 0)
        self.assertEqual(lookup(self.index, 'A.NhỏHơn()', vi=True)['total'], 1)
        self.assertEqual(lookup(self.index, 'NhoHon', vi=True)['items'][0]['symbol'], 'A.NhoHon()')
        result = lookup(self.index, 'nho hon', vi=True)
        self.assertTrue(result['ambiguous'])
        self.assertEqual(result['total'], 2)

    def test_counts_and_paging(self):
        result = lookup(self.index, 'run', limit=1, detail=True)
        self.assertEqual((result['total'], result['references'], result['files']), (3, 4, 2))
        self.assertEqual(result['by_file'], {'a.cs': 3, 'b.cs': 1})
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(lookup(self.index, 'Run', extension=True)['references'], 3)
        self.assertEqual(lookup(self.index, 'A.Run(string)')['references'], 1)
        self.assertEqual(lookup(self.index, 'Run', kind='Property')['total'], 0)

    def test_zero_and_missing(self):
        self.assertEqual(lookup(self.index, 'Read')['total'], 1)
        self.assertEqual(lookup(self.index, 'Unused')['references'], 0)
        self.assertEqual(lookup(self.index, 'Unused')['total'], 1)
        self.assertEqual(lookup(self.index, 'Missing')['total'], 0)

    def test_single_page_and_cache(self):
        self.index.unlink()
        page = self.root / 'lookup' / (symbol_bucket('run') + '.json')
        for file in self.root.rglob('*.json'):
            if file != page:
                file.unlink()
        read_lookup.cache_clear()
        self.assertEqual(lookup(self.index, 'Run')['files'], 2)
        self.assertEqual(lookup(self.index, 'B.Run')['references'], 1)
        self.assertEqual(read_lookup.cache_info().hits, 1)
        page.write_text('{}')
        with self.assertRaises(ValueError):
            lookup(self.index, 'Run')

    def test_mismatch(self):
        (self.root / 'A.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'Changed shard'):
            build_lookup(self.index)
        self.index.write_text('{}')
        with self.assertRaisesRegex(ValueError, 'index differ'):
            lookup(self.index, 'Run')


if __name__ == '__main__':
    unittest.main()
