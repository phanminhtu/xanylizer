import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from csharp_structural_index import build_structural_index, collect_file, query, write_structural_index


def position(source, token, start=0):
    index = source.index(token, start)
    return source[:index].count('\n') + 1, len(source[source.rfind('\n', 0, index) + 1:index].encode('utf-16-le')) // 2 + 1


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class StructuralIndexTests(unittest.TestCase):
    def test_five_facets_for_switch_foreach_initializer_and_named_argument(self):
        source = '''class A {
            Item field;
            void M(Item parameter) {
                var table = Table;
                foreach(var cols in table.ListColumns) { cols.Name.ToString(); }
                Item Cancel = new Item();
                switch (v) { case 1: Cancel.Name = ""; Cancel.UpdateDB(value: ref result); break; }
                var item = new Item { Name = "abc" };
                field.Name++;
                parameter?.UpdateDB(ref result);
                var x = table[2];
            }
        }'''
        first = position(source, 'Name.ToString')
        switch = position(source, 'Name = ""')
        call = position(source, 'UpdateDB(value:')
        initializer = position(source, 'Name = "abc"')
        field = position(source, 'Name++')
        conditional = position(source, 'UpdateDB(ref')
        indexer = position(source, 'table[2]')
        positions = {first: {'Read': 'identifier'}, switch: {'Write': 'identifier'},
                     call: {'Invocation': 'identifier'}, initializer: {'Write': 'identifier'},
                     field: {'ReadWrite': 'identifier'}, conditional: {'Invocation': 'identifier'},
                     indexer: {'Read': 'indexer'}}
        result = collect_file(source.encode(), 'a.cs', positions)
        self.assertEqual(len(result), 7)
        self.assertTrue(all(row['anchor'] == 'matched' for row in result.values()), result)
        row = result[first + ('Read',)]
        self.assertEqual(row['identifier'], {'name': 'Name', 'receiver': 'cols'})
        self.assertEqual(row['expression']['kind'], 'identifier')
        self.assertEqual(row['type']['evidence'], 'foreach_candidate')
        self.assertEqual(row['type']['mode'], 'implicit')
        self.assertEqual(row['type']['initializer_kind'], 'member_access_expression')
        self.assertIn('foreach_statement', row['statement']['scopes'])
        row = result[switch + ('Write',)]
        self.assertEqual(row['type']['declared'], 'Item')
        self.assertEqual(row['type']['evidence'], 'local_candidate')
        self.assertIn('switch_statement', row['statement']['scopes'])
        row = result[call + ('Invocation',)]
        self.assertEqual(row['argument']['count'], 1)
        self.assertEqual(row['argument']['items'], [{'name': 'value', 'mode': 'ref', 'expression_kind': 'identifier'}])
        row = result[initializer + ('Write',)]
        self.assertEqual(row['expression']['form'], 'object_initializer')
        self.assertEqual(row['type']['evidence'], 'object_creation_syntax')
        self.assertEqual(row['type']['declared'], 'Item')
        self.assertEqual(result[field + ('ReadWrite',)]['type']['evidence'], 'field_candidate')
        row = result[conditional + ('Invocation',)]
        self.assertEqual(row['expression']['form'], 'conditional')
        self.assertEqual(row['type']['evidence'], 'parameter_candidate')
        row = result[indexer + ('Read',)]
        self.assertEqual(row['expression']['form'], 'indexer')
        self.assertEqual(row['argument']['count'], 1)
        self.assertEqual(row['identifier']['receiver'], 'table')

    def test_preprocessing_and_utf16_positions_preserve_unmatched(self):
        source = '''class A {
            void M() {
        #if ACTIVE
                var emoji = "😀"; item.Run();
        #else
                item.Run();
        #endif
            }
        }'''
        first = position(source, 'Run()')
        second = position(source, 'Run()', source.index('Run()') + 1)
        positions = {first: {'Invocation': 'identifier'}, second: {'Invocation': 'identifier'}}
        for raw in (source.encode(), b'\xff\xfe' + source.encode('utf-16-le')):
            result = collect_file(raw, 'a.cs', positions, ['ACTIVE'])
            self.assertEqual(result[first + ('Invocation',)]['anchor'], 'matched')
            self.assertEqual(result[second + ('Invocation',)]['anchor'], 'unmatched')

    def test_unsupported_projection_keeps_exact_missed_position(self):
        raw = b'class A { void M() { x.Run(); } }'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'a.cs').write_bytes(raw)
            syntax = SimpleNamespace(path=root / 'analysis-out/index.json',
                                     data={'SourceRoot': '..', 'SourceFingerprint': 'snapshot',
                                           'PythonSyntaxSources': {'a.cs': hashlib.sha256(raw).hexdigest()}})
            roslyn = SimpleNamespace(data={'CSharpOptions': {'PreprocessorSymbols': ['invalid-symbol']}})
            key = ('a.cs', 1, raw.index(b'Run') + 1)
            data = build_structural_index(syntax, roslyn, {key}, {key: {('A', '.Run()', 0)}}, set(), {})
            self.assertEqual(data['records'][0]['anchor'], 'unavailable')
            self.assertEqual(data['records'][0]['targets'][0]['name'], '.Run()')
            self.assertEqual(query(data)['total'], 1)

    def test_build_query_only_verified_files_and_filter_counts(self):
        source = 'class A { void M() { int n = 0; n.Run(1, 2); n.Value++; } }'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw = source.encode()
            (root / 'a.cs').write_bytes(raw)
            (root / 'unrelated.cs').write_bytes(b'not read')
            syntax = SimpleNamespace(path=root / 'analysis-out/index.json',
                                     data={'SourceRoot': '..', 'SourceFingerprint': 'snapshot',
                                           'PythonSyntaxSources': {'a.cs': hashlib.sha256(raw).hexdigest(),
                                                                   'unrelated.cs': 'invalid'}})
            roslyn = SimpleNamespace(data={'CSharpOptions': {'PreprocessorSymbols': []}})
            run = ('a.cs', *position(source, 'Run('))
            value = ('a.cs', *position(source, 'Value++'), 'ReadWrite')
            data = build_structural_index(syntax, roslyn,
                                          {run}, {run: {('A', '.Run(int,int)', 0)}},
                                          {value}, {value: {('A', '.Value', 0)}})
            self.assertEqual(len(data['records']), 2)
            self.assertEqual(query(data, operation='Invocation', argument_min=2,
                                   argument_max=2, identifier='^Run$', statement='expression_statement',
                                   declared_type='int', type_category='value', type_mode='explicit',
                                   target_owner='A')['total'], 1)
            self.assertEqual(query(data, argument_min=3)['total'], 0)
            self.assertEqual(query(data, statement_min=2)['total'], 2)
            self.assertEqual(query(data, type_category='reference')['total'], 0)
            self.assertEqual(query(data, limit=1, offset=1)['items'][0]['operation'], 'ReadWrite')
            self.assertEqual(query(data, group_limit=1)['group_total'], 2)
            path = root / 'structure.json'
            write_structural_index(path, data)
            with self.assertRaises(FileExistsError):
                write_structural_index(path, data)
            # Published queries do not open source; even deletion does not change snapshot.
            (root / 'a.cs').unlink()
            command = [sys.executable, str(Path(__file__).with_name('xanylizer.py')), 'structural-query',
                       str(path), '--identifier', 'Run']
            result = json.loads(subprocess.check_output(command))
            self.assertEqual(result['total'], 1)
            self.assertEqual(result['source_freshness'], 'unverified_since_build')
            (root / 'a.cs').write_bytes(raw + b' ')
            with self.assertRaisesRegex(ValueError, 'Source changed'):
                build_structural_index(syntax, roslyn, {run}, {run: set()}, set(), {})


if __name__ == '__main__':
    unittest.main()
