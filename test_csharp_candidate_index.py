from collections import Counter
import importlib.util
import json
import os
import shutil
from pathlib import Path
import sqlite3
from contextlib import closing
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from csharp_candidate_index import SCHEMA, INDEXES, INSERT, build, db_row, query, decode_payload, discover
from csharp_syntax_index import build_index
from query_index import Index


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class CandidateIndexTests(unittest.TestCase):
    def make_project(self, root):
        project = root / 'A.csproj'
        project.write_text('<Project />', encoding='utf-8')
        source = '''namespace N;
class Item {
    public string Name { get; set; } = "";
    public int this[int index] => index;
    public void Touch(int value) { }
}
class Reader {
    private Item Items = new Item();
    void Run(Item item, dynamic unknown, int[] numbers) {
#if ACTIVE
        item.Name = "active";
        item.Touch(1);
#else
        unknown.Name = "inactive";
#endif
        if (true) { var text = unknown.Name; }
        unknown.Touch(2, 3);
        string Name = "local";
        var lower = Name;
        var number = item[0];
        var shared = Items[0];
        var array = numbers[0];
    }
}
'''
        (root / 'A.cs').write_text(source, encoding='utf-8')
        (root / '.gitignore').write_text('analysis-out/\nmsbuild.json\n', encoding='utf-8')
        for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                      'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
            subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
        evidence = root / 'msbuild.json'
        evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                       'DefineConstants': 'ACTIVE'},
                                        'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
        return build_index(project, evidence), source

    def test_opt_in_qualified_receiver_hint_does_not_reinterpret_chain_root(self):
        raw=b'class C { void M(Vendor.Root x) { x.Child.Read(); global::Vendor.Target.Pick(); } }'
        rows=list(discover(raw,'A.cs',[],set(),set(),{},include_external_names=True))
        read=next(r for r in rows if r['identifier']['name']=='Read')
        pick=next(r for r in rows if r['identifier']['name']=='Pick')
        self.assertEqual(read['expression']['kind'],'member_access_expression')
        self.assertEqual(read['type']['declared'],'Vendor.Root')
        self.assertEqual(pick['type']['evidence'],'qualified_receiver_syntax')
        self.assertEqual(pick['type']['declared'],'global::Vendor.Target')
        self.assertFalse(list(discover(raw,'A.cs',[],set(),set(),{})))

    def test_python_only_candidate_index_exact_name_status_and_facets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            index_path, source = self.make_project(root)
            self.assertEqual(Index(index_path).data['PythonDefineConstants'], ['ACTIVE'])
            output = root / 'analysis-out/candidates.sqlite'
            result = build(index_path, output)
            self.assertEqual(result['model'], 'PythonStructuralCandidates')
            self.assertEqual(result['format'], 2)
            self.assertEqual(result['payload_codec'], 'zlib-1')
            self.assertGreater(result['counts']['indexed_inferred'], 0)
            self.assertGreater(result['counts']['unbound_candidate'], 0)
            self.assertGreater(result['counts']['lexical_local_candidate'], 0)
            current = query(output, name='Name', binding_status='indexed_inferred')
            self.assertEqual(current['total'], 1)
            self.assertEqual(current['items'][0]['operation'], 'Write')
            self.assertEqual(current['items'][0]['targets'][0]['owner'], 'N.Item')
            self.assertEqual(current['items'][0]['expression']['form'], 'member')
            unbound = query(output, name='Name', binding_status='unbound_candidate', statement='if_statement')
            self.assertEqual(unbound['total'], 1)
            self.assertEqual(unbound['items'][0]['identifier']['receiver'], 'unknown')
            self.assertEqual(unbound['items'][0]['targets'], [])
            self.assertEqual(query(output, name='Name', binding_status='lexical_local_candidate')['total'], 1)
            calls = query(output, name='Touch', argument_min=2, argument_max=2, operation='Invocation')
            self.assertEqual(calls['total'], 1)
            self.assertEqual(calls['items'][0]['binding_status'], 'unbound_candidate')
            self.assertEqual(query(output, identifier='^Touch$', argument_min=1, argument_max=1)['total'], 1)
            indices = query(output, name='this[]', argument_min=1, expression='indexer', limit=0)
            self.assertEqual(indices['total'], 3)
            same_position = query(output, name='Items', binding_status='indexed_inferred')['items'][0]
            self.assertTrue(any((row['line'], row['column']) == (same_position['line'], same_position['column'])
                                for row in indices['items']))
            self.assertEqual(query(output, name="Name' OR 1=1--")['total'], 0)
            self.assertEqual(query(output, name='Name', operation='Write')['total'], 1)
            self.assertEqual(query(output, name='Name', file='A.cs', limit=1, offset=1)['total'], 3)
            self.assertEqual(query(output, name='Name', group_limit=1)['group_total'], 3)

            # The database is a new artifact and its queries read no C# source.
            with self.assertRaises(FileExistsError):
                build(index_path, output)
            with patch.object(Path, 'read_bytes', side_effect=AssertionError('unexpected source read')):
                self.assertEqual(query(output, name='Name')['total'], 3)
            self.assertEqual(query(output, name='Name')['source_freshness'], 'unverified_since_build')
            command = [sys.executable, str(Path(__file__).with_name('xanylizer.py')), 'candidate-query',
                       str(output), '--name', 'Touch', '--binding-status', 'unbound_candidate']
            self.assertEqual(json.loads(subprocess.check_output(command))['total'], 1)
            unbound_only = root / 'analysis-out/unbound.sqlite'
            command = [sys.executable, str(Path(__file__).with_name('xanylizer.py')), 'candidate-build',
                       str(index_path), '--output', str(unbound_only), '--unbound-only']
            result = json.loads(subprocess.check_output(command))
            self.assertNotIn('indexed_inferred', result['counts'])
            self.assertEqual(query(unbound_only, name='Name')['total'], 2)
            legacy = Index(index_path).data.copy()
            del legacy['PythonDefineConstants']
            legacy_path = index_path.with_name('legacy.json')
            legacy_path.write_text(json.dumps(legacy), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'preprocessor symbols'):
                build(legacy_path, root / 'analysis-out/legacy.sqlite')
            (root / 'A.cs').write_text(source + '\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'fresh'):
                build(index_path, root / 'analysis-out/stale.sqlite')
            self.assertFalse((root / 'analysis-out/stale.sqlite').exists())

    def test_conditional_calls_without_declared_method_inventory(self):
        raw = ("""class C {
    void Run(dynamic callback, dynamic other) {
        callback?.Invoke(1, 2);
        var label = "😀"; callback?.@Invoke(3);
        callback?.Missing<int>(1);
        callback?.Property;
        other.Invoke(1);
        Unknown();
    }
}""").encode('utf-8')
        rows = list(discover(raw, 'Case.cs', [], set(), set(), {}))
        expected = [(3, 19, 'Invoke', 2), (4, 37, 'Invoke', 1), (5, 19, 'Missing', 1)]
        self.assertEqual([(row['line'], row['column'], row['identifier']['name'], row['argument']['count'])
                          for row in rows], expected)
        self.assertTrue(all(row['operation'] == 'Invocation' and row['anchor'] == 'matched' and
                            row['expression']['form'] == 'conditional' and
                            row['identifier']['receiver'] == 'callback' and
                            row['binding_status'] == 'unbound_candidate' and not row['targets']
                            for row in rows))
        # Only exact target name, operation and UTF-16 position can change
        # an explicit syntax candidate into indexed inference.
        exact = {'id': 'N.Callback#1', 'owner': 'N.Callback', 'name': '.Invoke(int,int)', 'kind': 'Method'}
        wrong = {'id': 'N.Callback#2', 'owner': 'N.Callback', 'name': '.Different()', 'kind': 'Method'}
        bound = {(3, 19, 'Invocation'): [exact], (4, 37, 'Invocation'): [wrong],
                 (5, 19, 'Read'): [exact]}
        rows = list(discover(raw, 'Case.cs', [], set(), set(), bound))
        calls = [row for row in rows if row['operation'] == 'Invocation' and
                 row['identifier']['name'] in ('Invoke', 'Missing')]
        self.assertEqual([row['binding_status'] for row in calls],
                         ['indexed_inferred', 'unbound_candidate', 'unbound_candidate'])
        self.assertEqual(calls[0]['targets'], [exact])
        self.assertEqual([row['line'] for row in discover(raw, 'Case.cs', [], set(), set(), bound,
                                                        unbound_only=True)], [4, 5])
        # Inactive preprocessor branch cannot create a candidate.
        inactive = b'class C { void Run(dynamic x) {\n#if OFF\n x?.Invoke();\n#endif\n } }'
        self.assertEqual(list(discover(inactive, 'Case.cs', [], set(), set(), {})), [])

    def test_conditional_candidates_published_and_queryable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text("""namespace N;
class Item { public void Touch(int x) {} }
class Reader {
    void Run(Item item, dynamic unknown) {
        item?.Touch(1);
        unknown?.Invoke(2, 3);
        unknown?.Other<int>(4);
    }
}""", encoding='utf-8')
            (root / '.gitignore').write_text('analysis-out/\nmsbuild.json\n', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                          'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                           'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            index = build_index(project, evidence)
            output = root / 'analysis-out/candidates.sqlite'
            build(index, output)
            known = query(output, name='Touch', expression='conditional', operation='Invocation')
            self.assertEqual(known['total'], 1)
            self.assertEqual(known['items'][0]['binding_status'], 'indexed_inferred')
            self.assertEqual(known['items'][0]['targets'][0]['owner'], 'N.Item')
            for name, count in (('Invoke', 2), ('Other', 1)):
                found = query(output, name=name, expression='conditional', operation='Invocation',
                              binding_status='unbound_candidate', argument_min=count, argument_max=count)
                self.assertEqual(found['total'], 1)
                self.assertEqual(found['items'][0]['targets'], [])
            with patch.object(Path, 'read_bytes', side_effect=AssertionError('unexpected source read')):
                self.assertEqual(query(output, name='Invoke')['total'], 1)
            previous = root / 'analysis-out/candidates2.sqlite'
            self.assertEqual(build(index, previous, previous=output)['file_model_reuse'], {'hits': 1, 'misses': 0})
            self.assertEqual(query(output, limit=0)['items'], query(previous, limit=0)['items'])

    def test_incremental_candidates_require_source_and_bound_target_parity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / '.gitignore').write_text('analysis-out/\nmsbuild.json\n', encoding='utf-8')
            a, b, c = [root / name for name in ('A.cs', 'B.cs', 'C.cs')]
            a.write_text('class BaseA { public int Name; } class BaseB { public int Name; } class Item : BaseA {}')
            b.write_text('class Reader { int Run(Item item) => item.Name; }')
            c.write_text('class Stable { int Value; int Read() => Value; }')
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            def commit():
                git('add', '.')
                git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            git('init', '-q')
            commit()
            evidence = root / 'msbuild.json'
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                            'Items': {'Compile': [{'Identity': f.name} for f in (a,b,c)]}}), encoding='utf-8')
            index = build_index(project, evidence)
            output = root / 'analysis-out'
            old = output / 'old.sqlite'
            first = build(index, old)
            self.assertEqual(first['file_model_reuse'], {'hits': 0, 'misses': 3})
            self.assertEqual(query(old, name='Name')['items'][0]['targets'][0]['owner'], 'BaseA')
            original_rows = query(old, limit=0)['items']
            original_bytes = old.read_bytes()

            same = output / 'same.sqlite'
            with patch('csharp_candidate_index.discover', side_effect=AssertionError('unchanged file reparsed')):
                result = build(index, same, previous=old)
            self.assertEqual(result['file_model_reuse'], {'hits': 3, 'misses': 0})
            self.assertEqual(query(same, limit=0)['items'], original_rows)
            self.assertEqual(old.read_bytes(), original_bytes)

            # Same source and same global names in B.cs, but a different
            # target ID after Item's base changes. Only C.cs is reusable.
            a.write_text(a.read_text().replace('Item : BaseA', 'Item : BaseB'))
            commit()
            index = build_index(project, evidence, replace=True)
            changed = output / 'changed.sqlite'
            result = build(index, changed, previous=same)
            self.assertEqual(result['file_model_reuse'], {'hits': 1, 'misses': 2})
            self.assertEqual(query(changed, name='Name')['items'][0]['targets'][0]['owner'], 'BaseB')
            fresh = output / 'fresh.sqlite'
            build(index, fresh)
            self.assertEqual(query(changed, limit=0)['items'], query(fresh, limit=0)['items'])
            self.assertEqual(query(changed, limit=0)['groups'], query(fresh, limit=0)['groups'])

            # A corrupted row in C.cs must be reparsed without touching
            # verified files, including when the source itself is unchanged.
            with closing(sqlite3.connect(changed)) as con, con:
                con.execute("UPDATE candidates SET payload=X'0102' WHERE file='C.cs'")
            repaired = output / 'repaired.sqlite'
            result = build(index, repaired, previous=changed)
            self.assertEqual(result['file_model_reuse'], {'hits': 2, 'misses': 1})
            self.assertEqual(query(repaired, limit=0)['items'], query(fresh, limit=0)['items'])

            # Candidate discovery depends on the global name inventory.
            a.write_text(a.read_text().replace('public int Name;', 'public int Name; public int Extra;', 1))
            commit()
            index = build_index(project, evidence, replace=True)
            new_names = output / 'new-names.sqlite'
            result = build(index, new_names, previous=repaired)
            self.assertEqual(result['file_model_reuse'], {'hits': 0, 'misses': 3})

            # A new file using only already-known discovery names should not
            # invalidate unrelated files. Removing it must remove every old
            # candidate row even though the global names remain identical.
            d = root / 'D.cs'
            d.write_text('class Alternate { int Value; int Read() => Value; }', encoding='utf-8')
            config = json.loads(evidence.read_text())
            config['Items']['Compile'].append({'Identity': d.name})
            evidence.write_text(json.dumps(config), encoding='utf-8')
            commit()
            index = build_index(project, evidence, replace=True)
            added = output / 'added.sqlite'
            result = build(index, added, previous=new_names)
            self.assertEqual(result['file_model_reuse'], {'hits': 3, 'misses': 1})
            self.assertGreater(query(added, file='D.cs')['total'], 0)
            d.unlink()
            config['Items']['Compile'].pop()
            evidence.write_text(json.dumps(config), encoding='utf-8')
            commit()
            index = build_index(project, evidence, replace=True)
            deleted = output / 'deleted.sqlite'
            result = build(index, deleted, previous=added)
            self.assertEqual(result['file_model_reuse'], {'hits': 3, 'misses': 0})
            self.assertEqual(query(deleted, file='D.cs')['total'], 0)
            self.assertEqual(query(deleted, limit=0)['items'], query(new_names, limit=0)['items'])

            # Even unchanged active code cannot share snapshots across a
            # different evaluated preprocessor-symbol context.
            config['Properties']['DefineConstants'] = 'NEW_CONFIGURATION'
            evidence.write_text(json.dumps(config), encoding='utf-8')
            index = build_index(project, evidence, replace=True)
            changed_defines = output / 'changed-defines.sqlite'
            result = build(index, changed_defines, previous=deleted)
            self.assertEqual(result['file_model_reuse'], {'hits': 0, 'misses': 3})
            self.assertEqual(query(changed_defines, limit=0)['items'], query(deleted, limit=0)['items'])

    @unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                         'Requires built Xanylizer DLL')
    def test_packaged_python_command_routing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            index_path, _ = self.make_project(root)
            output = root / 'analysis-out/packaged.sqlite'
            dll = str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve())
            env = dict(os.environ, XANYLIZER_PYTHON=sys.executable)
            def run(*args):
                return json.loads(subprocess.check_output(['dotnet', dll, *args], env=env, text=True, encoding='utf-8'))
            result = run('candidate-build', str(index_path), '--output', str(output))
            self.assertEqual(result['model'], 'PythonStructuralCandidates')
            self.assertEqual(run('candidate-query', str(output), '--name', 'Touch',
                                 '--binding-status', 'unbound_candidate')['total'], 1)
            self.assertEqual(run('findusage', 'N.Item.Name', '--path', str(index_path))['total'], 1)

    def test_legacy_text_and_compressed_rows_are_query_equivalent(self):
        row = {'file':'a.cs','line':1,'column':2,'operation':'Read','targets':[],
               'binding_status':'unbound_candidate','anchor':'matched',
               'identifier':{'name':'Name','receiver':'item'},'expression':{'form':'member','kind':'identifier'},
               'statement':{'kind':'expression_statement','scopes':['block']},'type':{'evidence':'unknown'}}
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory)/'old.sqlite',Path(directory)/'new.sqlite']
            values = db_row(row)
            self.assertIsInstance(values[-1], bytes)
            self.assertEqual(decode_payload(values[-1]), row)
            for version, path in enumerate(paths,1):
                with closing(sqlite3.connect(path)) as con, con:
                    con.executescript(SCHEMA)
                    legacy = (*values[:-1], json.dumps(row)) if version == 1 else values
                    con.execute(INSERT, legacy)
                    con.executescript(INDEXES)
                    meta = {'format':version,'model':'PythonStructuralCandidates','complete':True}
                    con.executemany('INSERT INTO meta VALUES(?,?)', ((k,json.dumps(v)) for k,v in meta.items()))
            self.assertEqual(query(paths[0], name='Name')['items'], query(paths[1], name='Name')['items'])

    def test_conditional_condition_is_candidate_value(self):
        from csharp_candidate_index import discover
        raw = b'class C { void Run() { _ = Child?.Name; Child?.Touch(); } }'
        rows = list(discover(raw, 'C.cs', [], {'Touch'}, {'Child', 'Name'}, {}))
        names = Counter((r['identifier']['name'], r['operation']) for r in rows)
        self.assertEqual(names[('Child', 'Read')], 2)
        self.assertEqual(names[('Name', 'Read')], 1)
        self.assertEqual(names[('Touch', 'Invocation')], 1)

    def test_readonly_query_rejects_incomplete_model_and_bad_ranges(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bad.sqlite'
            with closing(sqlite3.connect(path)) as con, con:
                con.execute('CREATE TABLE meta(key TEXT,value TEXT)')
                con.execute('INSERT INTO meta VALUES(?,?)', ('format','1'))
            with self.assertRaisesRegex(ValueError, 'Incomplete'):
                query(path)
            with self.assertRaisesRegex(ValueError, 'Invalid count range'):
                query(path, argument_min=2, argument_max=1)


if __name__ == '__main__':
    unittest.main()
