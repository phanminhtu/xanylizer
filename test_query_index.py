import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from query_index import Index, query_index, query_strings, PATHS_SOURCE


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

    def test_findusage_exact_postings_and_cli(self):
        index = Index(self.path)
        first = index.findusage('Star.A.P')
        self.assertEqual(first['status'], 'found')
        self.assertEqual(first['total'], 2)
        self.assertEqual(first['kinds'], {'Read': 1, 'Write': 1})
        self.assertEqual(first['items'][1]['member'], 'Star.B.Use()')
        self.assertEqual(first['source_freshness'], 'unverified')
        self.assertEqual(first['index_digest'], hashlib.sha256(self.path.read_bytes()).hexdigest())
        with patch.object(Path, 'open', side_effect=AssertionError('unexpected file read')):
            write = index.findusage('Star.A#1', kind='Write')
            self.assertEqual(write['total'], 1)
            self.assertEqual(write['items'][0]['file'], 'b.cs')
            self.assertEqual(index.findusage('Star.A.P', limit=1, offset=1)['items'], first['items'][1:])
        self.assertEqual(index.verified_shard.cache_info().misses, 1)
        self.assertGreater(index.usage_shard.cache_info().hits, 0)
        self.assertEqual(index.query('findusage', 'Star.A.Run()')['total'], 0)
        self.assertEqual(index.findusage('A.P')['status'], 'not_found')
        self.assertEqual(index.findusage('Star.A.p')['status'], 'not_found')
        self.assertEqual(index.findusage('Star.A.Nested')['total'], 1)
        self.assertEqual(self.query('findusage', 'Star.A.P', kind='Read')['total'], 1)
        command = [sys.executable, str(Path(__file__).with_name('xanylizer.py')), 'findusage',
                   'Star.A.P', '--path', str(self.path), '--kind', 'Read']
        self.assertEqual(json.loads(subprocess.check_output(command))['total'], 1)

    def test_findusage_python_reference_kind_aliases(self):
        self.data.update(Engine='PythonTreeSitter', AnalysisLevel='Syntax',
                         Kinds=['Unknown', 'SyntaxRead', 'SyntaxWrite', 'SyntaxReadWrite', 'SyntaxInvocation'],
                         ReferenceOrder='target')
        self.save()
        index = Index(self.path)
        result = index.findusage('Star.A.P', kind='Write')
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['reference_confidence'], 'inferred')
        self.assertEqual(result['items'][0]['kind'], 'SyntaxWrite')
        self.assertEqual(result['items'][0]['operation'], 'Write')
        self.assertEqual(index.findusage('Star.A.P', kind='SyntaxRead')['total'], 1)

    def test_findusage_overload_ambiguity_and_integrity(self):
        path = self.folder / 'types/a.json'
        shard = json.loads(path.read_bytes())
        shard['Members'].append(['.Run(int)', 'Method', [[0, 9, 1]]])
        shard['References'].append([3, 1, 10, 5, -1, 4])
        raw = json.dumps(shard).encode()
        path.write_bytes(raw)
        self.entries[0][5] = hashlib.sha256(raw).hexdigest()
        self.save()
        index = Index(self.path)
        ambiguous = index.findusage('Star.A.Run')
        self.assertEqual(ambiguous['status'], 'ambiguous')
        self.assertEqual(ambiguous['candidate_count'], 2)
        self.assertEqual(ambiguous['items'], [])
        self.assertEqual(index.findusage('Star.A.Run(int)')['total'], 1)
        self.assertEqual(index.findusage('Star.A.Run()')['total'], 0)
        self.assertEqual(index.findusage('Star.A#999')['status'], 'not_found')
        with self.assertRaisesRegex(ValueError, 'Unknown reference kind'):
            index.findusage('Star.A.P', kind='bad')
        with self.path.open('a') as stream:
            stream.write(' ')
        with self.assertRaisesRegex(ValueError, 'Reopen'):
            index.findusage('Star.A.P')
        path.write_text('{}')
        with self.assertRaisesRegex(ValueError, 'Shard hash mismatch'):
            Index(self.path).findusage('Star.A.P')

    def test_findusage_batch_order_exact_results_and_errors(self):
        path = self.folder / 'types/a.json'
        shard = json.loads(path.read_bytes())
        shard['Members'].append(['.Run(int)', 'Method', [[0, 9, 1]]])
        shard['References'].append([3, 1, 10, 5, -1, 4])
        raw = json.dumps(shard).encode()
        path.write_bytes(raw)
        self.entries[0][5] = hashlib.sha256(raw).hexdigest()
        self.save()
        requests = [
            {'target': 'Star.A.P'},
            {'target': 'Star.A#1', 'kind': 'Write', 'limit': 0},
            {'target': 'Star.A.P', 'offset': 1, 'limit': 1},
            {'target': 'Star.A.Run'},
            {'target': 'Star.A.Missing'},
            {'target': 'Star.A.Run()'},
            {'target': 'Star.A.P', 'kind': 'bad'},
            {'target': 'Star.A.P', 'limit': True},
            {'target': 'Star.A.P', 'offset': -1},
            {'target': 'Star.A.P', 'kind': 1},
            {'target': 'Star.A.P', 'unknown': 1},
            {'target': ''},
            'not an object',
            {'target': 'Star.A.P', 'limit': 1},
        ]
        index = Index(self.path)
        expected = [index.findusage(**r) for r in requests[:6]]
        expected.append(index.findusage(**requests[-1]))
        with patch.object(Path, 'open', side_effect=AssertionError('unexpected file read')):
            actual = index.findusage_batch(requests)
        self.assertEqual(actual[:6] + actual[-1:], expected)
        self.assertEqual([row['status'] for row in actual[:6]],
                         ['found', 'found', 'found', 'ambiguous', 'not_found', 'found'])
        self.assertEqual(actual[5]['total'], 0)
        self.assertEqual([row['request_index'] for row in actual[6:-1]], list(range(6, 13)))
        self.assertTrue(all(row['status'] == 'error' for row in actual[6:-1]))
        self.assertTrue(all(row['source_freshness'] == 'unverified' for row in expected))
        self.assertEqual(index.verified_shard.cache_info().misses, 1)
        self.assertEqual(index.findusage_batch([]), [])
        with self.assertRaisesRegex(ValueError, 'array'):
            index.findusage_batch({'target': 'Star.A.P'})
        # Both CLI entry points preserve exact results and ordered error records.
        request_file = self.root / 'requests.json'
        request_file.write_text(json.dumps(requests), encoding='utf-8')
        for entry in ('query_index.py', 'xanylizer.py'):
            command = [sys.executable, str(Path(__file__).with_name(entry)),
                       'findusage-batch', str(request_file), '--path', str(self.path)]
            run = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(run.returncode, 1, run.stderr)
            self.assertEqual(json.loads(run.stdout), actual)
            command[3] = '-'
            run = subprocess.run(command, input=json.dumps(requests[:6]), capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout), actual[:6])
            run = subprocess.run(command, input='{}', capture_output=True, text=True)
            self.assertEqual(run.returncode, 2)
            self.assertIn('array', run.stderr)
            run = subprocess.run(command, input='invalid', capture_output=True, text=True)
            self.assertEqual(run.returncode, 2)
        # A changed manifest is still rejected, never silently reopened.
        with self.path.open('a', encoding='utf-8') as stream:
            stream.write(' ')
        self.assertEqual(index.findusage_batch(requests[:1])[0]['status'], 'error')
        self.assertIn('Reopen', index.findusage_batch(requests[:1])[0]['error'])
        path.write_text('{}', encoding='utf-8')
        corrupt = Index(self.path).findusage_batch(requests[:1])[0]
        self.assertEqual(corrupt['status'], 'error')
        self.assertIn('Shard hash mismatch', corrupt['error'])

    def test_index_session_reuses_shards(self):
        session = Index(self.path)
        for _ in range(2):
            self.assertEqual(session.query('members', 'A'), self.query('members', 'A'))
        self.assertGreater(session.read_shard.cache_info().hits, 0)
        self.assertLessEqual(session.read_shard.cache_info().currsize, 32)

    def test_index_session_rejects_changed_manifest(self):
        session = Index(self.path)
        with self.path.open('a', encoding='utf-8') as stream:
            stream.write(' ')
        with self.assertRaisesRegex(ValueError, 'Reopen'):
            session.query('stats')
        self.assertEqual(Index(self.path).query('stats'), self.query('stats'))

    def test_index_session_rejects_negative_paging(self):
        with self.assertRaises(ValueError):
            Index(self.path).query('stats', offset=-1)

    def test_at_exact_position_and_foreign_overload(self):
        path = self.folder / 'types/a.json'
        shard = json.loads(path.read_bytes())
        shard['References'].append([-1, 0, 8, 4, 2, 4])
        raw = json.dumps(shard).encode()
        path.write_bytes(raw)
        self.entries[0][5] = hashlib.sha256(raw).hexdigest()
        self.save()
        index = Index(self.path)
        declaration = index.at('Star.A', 'a.cs', 3, 1)['items'][0]
        self.assertEqual(declaration['symbol']['id'], 'Star.A#2')
        reference = index.at('Star.A', 'a.cs', 8, 4)['items'][0]
        self.assertEqual(reference['symbol']['name'], 'Star.B.Use()')
        self.assertEqual(reference['owner']['id'], 'Star.A#2')
        self.assertEqual(reference['kind'], 'Invocation')
        self.assertEqual(index.at('Star.A', 'a.cs', 8, 5)['total'], 0)
        command = [sys.executable, str(Path(__file__).with_name('query_index.py')), 'at', 'Star.A',
                   '--path', str(self.path), '--file', 'a.cs', '--line', '8', '--column', '4']
        self.assertEqual(json.loads(subprocess.check_output(command))['items'][0], reference)

    def test_at_rejects_corrupt_shards_and_invalid_positions(self):
        index = Index(self.path)
        with self.assertRaises(ValueError):
            index.at('Star.A', 'a.cs', 0, 1)
        with self.assertRaises(ValueError):
            index.at('Missing', 'a.cs', 1, 1)
        (self.folder / 'types/a.json').write_text('{}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            index.at('Star.A', 'a.cs', 1, 1)

    def test_status_without_git_reports_unavailable(self):
        status = self.query('status')
        self.assertFalse(status['fresh'])
        self.assertFalse(status['complete'])
        self.assertIn('source_status_unavailable', status['reasons'])

    def source_span(self, file='a.cs', span=None):
        path = self.folder / 'types/a.json'
        shard = json.loads(path.read_text(encoding='utf-8'))
        shard['Strings'] = []
        shard['Files'][0] = file
        shard['Members'][2] += [None, 0, None, None, [], None, span or [[0, 3, 1, 5, 1]]]
        raw = json.dumps(shard).encode()
        path.write_bytes(raw)
        self.entries[0][5] = hashlib.sha256(raw).hexdigest()
        self.save()

    def test_source_paging_and_cli(self):
        self.source_span()
        (self.root / 'a.cs').write_text('one\ntwo\nthree\nfour\nfive\n', encoding='utf-8')
        result = Index(self.path).source('Star.A#2', limit=1, offset=1)
        self.assertEqual(result['total_lines'], 2)
        self.assertEqual(result['items'], [dict(symbol='Star.A#2', file='a.cs', start=4, end=4, content='four')])
        self.assertEqual(result['freshness'], 'unverified')
        self.assertEqual(result['warnings'], [])
        command = [sys.executable, str(Path(__file__).with_name('query_index.py')), 'source', 'Star.A#2',
                   '--path', str(self.path), '--limit', '1', '--offset', '1']
        self.assertEqual(json.loads(subprocess.check_output(command)), result)

    def test_source_rejects_outside_root(self):
        self.source_span('../outside.cs')
        result = Index(self.path).source('Star.A#2')
        self.assertEqual(result['items'], [])
        self.assertEqual(result['warnings'][0]['reason'], 'outside_source_root')

    def test_source_reports_missing_spans_and_files(self):
        self.assertEqual(Index(self.path).source('Star.A#2')['warnings'][0]['reason'], 'missing_source_spans')
        self.source_span()
        self.assertTrue(Index(self.path).source('Star.A#2')['warnings'])

    def test_source_reports_truncated_file(self):
        self.source_span()
        (self.root / 'a.cs').write_text('one\ntwo\nthree\n', encoding='utf-8')
        result = Index(self.path).source('Star.A#2')
        self.assertEqual(result['warnings'][0]['reason'], 'source_span_out_of_range')

    def add_dependency(self, other='Star.B'):
        path = self.folder / 'types/a.json'
        shard = json.loads(path.read_text(encoding='utf-8'))
        shard['Types'][0] = other
        shard['References'].append([-1, 0, 6, 2, 2, 4])
        raw = json.dumps(shard).encode()
        path.write_bytes(raw)
        self.entries[0][5] = hashlib.sha256(raw).hexdigest()
        self.save()

    def test_dependencies_traverse_both_directions_and_cycles(self):
        self.add_dependency()
        session = Index(self.path)
        result = session.dependencies('Star.A', depth=3, limit=0)
        self.assertEqual([(e['from'], e['to'], e['depth']) for e in result['items']],
                         [('Star.A', 'Star.B', 1), ('Star.B', 'Star.A', 2)])
        incoming = session.dependencies('Star.A', direction='in')['items']
        self.assertEqual([(e['from'], e['to']) for e in incoming], [('Star.B', 'Star.A')])
        self.assertTrue(session.dependencies('Star.A', depth=2, limit=1)['truncated'])
        with self.assertRaisesRegex(ValueError, 'exact indexed type'):
            session.dependencies('A')

    def test_dependencies_do_not_traverse_external_types(self):
        self.add_dependency('External.X')
        result = Index(self.path).dependencies('Star.A', depth=5)
        self.assertEqual(len(result['items']), 1)
        self.assertFalse(result['items'][0]['indexed'])
        self.assertFalse(result['truncated'])

    def test_dependencies_cli(self):
        self.add_dependency()
        command = [sys.executable, str(Path(__file__).with_name('query_index.py')), 'dependencies', 'Star.A',
                   '--path', str(self.path), '--direction', 'in', '--depth', '2']
        result = json.loads(subprocess.check_output(command))
        self.assertEqual(result, Index(self.path).dependencies('Star.A', direction='in', depth=2))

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

    def test_derived_legacy_and_paging(self):
        self.assertEqual(self.query('derived', 'Star.A')[0]['derived']['items'],
                         [{'type': 'Star.B', 'depth': 1, 'files': ['b.cs']}])
        self.write_shard('Star.C', 'c', [['Star.C', 'NamedType', [[0, 8, 1]]]],
                         [], [], [], base='Star.B')
        self.save()
        result = self.query('derived', 'A', transitive=True, limit=1, offset=1)[0]['derived']
        self.assertEqual(result, {'total': 2, 'offset': 1,
                                  'items': [{'type': 'Star.C', 'depth': 2, 'files': ['a.cs']}]})

    def test_derived_manifest_only(self):
        self.write_shard('Star.C', 'c', [], [], [], [], base='Star.B')
        self.write_shard('Other.B', 'other', [], [], [], [], base='External.I')
        names = ['Star.A', 'Star.B', 'External.I']
        for entry in self.entries:
            entry[2] = names.index(entry[2]) if entry[2] else None
            entry[3] = []
            entry[4] = names.index(entry[4]) if entry[4] else None
            entry.append([entry[0] + '.cs'])
        self.entries[1][3] = [2]
        self.data.update(Revision=4, TypeNames=names)
        self.save()
        for shard in (self.folder / 'types').glob('*.json'):
            shard.unlink()
        rows = self.query('derived', 'Star.A', transitive=True, limit=0)[0]['derived']['items']
        self.assertEqual([(r['type'], r['depth']) for r in rows], [('Star.B', 1), ('Star.C', 2)])
        self.assertEqual(self.query('derived', 'External.I')[0]['derived']['total'], 1)
        self.assertEqual(self.query('derived', 'External.I', include_interfaces=True)[0]
                         ['derived']['total'], 2)
        self.assertEqual(len(self.query('derived', 'B')), 2)

    def test_derived_cli(self):
        script = Path(__file__).with_name('query_index.py')
        command = [sys.executable, str(script), '--derived-from', 'Star.A', '--path', str(self.path)]
        result = json.loads(subprocess.check_output(command, text=True))
        self.assertEqual(result[0]['derived']['items'][0]['type'], 'Star.B')
        invalid = subprocess.run(command + ['inheritance', 'A'], capture_output=True)
        self.assertNotEqual(invalid.returncode, 0)

    def test_derived_v1(self):
        self.path.write_text(json.dumps(dict(Format=1, Files=['a.cs', 'b.cs'], Kinds=[], References=[],
            Symbols=[dict(Name='One.A', Kind='NamedType', Declarations=[[0, 1, 1]]),
                     dict(Name='One.B', Kind='NamedType', Base='One.A', Declarations=[[1, 1, 1]])])),
            encoding='utf-8')
        self.assertEqual(self.query('derived', 'One.A')[0]['derived']['items'],
                         [{'type': 'One.B', 'depth': 1, 'files': ['b.cs']}])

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
