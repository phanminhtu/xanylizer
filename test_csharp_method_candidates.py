import codecs
import importlib.util
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from csharp_method_candidates import method_candidates, scalar_best
from csharp_type_catalog import type_catalog


compare = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-methods.py'))['compare_methods']


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class MethodCandidateTests(unittest.TestCase):
    def test_scalar_better_conversion(self):
        self.assertEqual(scalar_best(['int'], [['long'], ['float'], ['double']]), 0)
        self.assertEqual(scalar_best(['float'], [['double'], ['float']]), 1)
        self.assertIsNone(scalar_best(['int'], [['float'], ['decimal']]))
        self.assertIsNone(scalar_best(['int', 'int'], [['int', 'long'], ['long', 'int']]))
        self.assertIsNone(scalar_best(['int'], [['int'], None]))
        self.assertIsNone(scalar_best(['string'], [['long']]))

    def test_indexed_source_base_methods_are_read_only_candidates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('''namespace N;
class Base {
    public void F(int x) {}
    protected void F(string x) {}
    private void Hidden() {}
}
class Derived : Base {
    void Num(long x) {} void Num(float x) {}
    void Run() { this.F(1); this.F("x"); this.Hidden(); this.Num(1); this.Num(1.0f); }
}
''', encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}]}}), encoding='utf-8')
            catalog = type_catalog(project, export)
            catalog['configuration'] = {'define_constants': []}
            class FakeIndex:
                def __init__(self, path):
                    self.data = {'TypeBases': {'N.Derived': 'N.Base', 'N.Base': 'object', 'object': None}}
            with patch('csharp_method_candidates.type_catalog', return_value=catalog), patch('query_index.Index', FakeIndex):
                result = method_candidates(project, export, index='index.json', scalar_hints=True)
            self.assertEqual([len(c['candidates']) for c in result['calls']], [2, 2, 0, 2, 2])
            self.assertEqual(result['calls'][0]['base_chain'], ['N.Base', 'object'])
            self.assertEqual(result['calls'][0]['unavailable_source_bases'], ['object'])
            self.assertTrue(all(c['identity_hint'] is None for c in result['calls']))
            self.assertEqual([c['scalar_hint'] is not None for c in result['calls']], [False, False, False, True, True])
            with self.assertRaisesRegex(ValueError, 'authorize edits'):
                method_candidates(project, export, include_edits=True, index='index.json')

    def test_overloads_partial_types_and_receivers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = '''namespace N;
partial class A {
    void F(int x) {}
    void F(string x) {}
    void H(int x) {}
    void H(string x) {}
    void G() { F(1); this.F("x"); F<int>(1); other.F(2); this.H(1); this.H("x"); this.H(1 + 2); }
    void K(int n, string s) { this.H(n); this.H(s); System.Action f = () => this.H(n); }
}'''
            (root / 'a.cs').write_bytes(codecs.BOM_UTF16_LE + source.encode('utf-16-le'))
            (root / 'b.cs').write_text('namespace N; partial class A { void F<T>(T x) {} }', encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}, {'Identity': 'b.cs'}]}}),
                              encoding='utf-8')
            result = method_candidates(project, export)
            self.assertEqual(result['issues'], [])
            self.assertEqual([len(c['candidates']) for c in result['calls']], [3, 3, 1, 2, 2, 2, 2, 2, 2])
            self.assertEqual(result['calls'][2]['candidates'][0]['arity'], 1)
            self.assertEqual([c['identity_reason'] for c in result['calls'][3:]],
                             ['identity_match', 'identity_match', 'unsupported_types',
                              'identity_match', 'identity_match', 'unsupported_types'])
            self.assertNotEqual(result['calls'][3]['identity_hint'], result['calls'][4]['identity_hint'])
            self.assertTrue(all(c['owner'] == 'N.A' for c in result['calls']))
            self.assertFalse(result['semantic'])
            output = subprocess.check_output([sys.executable, str(Path(__file__).with_name('xanylizer.py')),
                                              'method-candidates', str(project), '--evaluated', str(export),
                                              '--name', 'F'])
            self.assertEqual(json.loads(output)['total'], 3)

    def test_scalar_locals_use_enclosing_blocks_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('''class A {
    void Num(long x) {} void Num(float x) {}
    void Run(int parameter) {
        int outer = 1;
        { float inner = 1f; this.Num(inner); this.Num(outer); }
        { int inner = 1; this.Num(inner); }
        var inferred = 1;
        this.Num(parameter); this.Num(inferred);
        this.Num((long)1); this.Num((float)(1)); this.Num((double)1);
        System.Action action = () => this.Num(outer);
    }
}''', encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}]}}), encoding='utf-8')
            catalog = type_catalog(project, export)
            catalog['configuration'] = {'define_constants': []}
            class FakeIndex:
                def __init__(self, path):
                    self.data = {'TypeBases': {'A': 'object', 'object': None}}
            with patch('csharp_method_candidates.type_catalog', return_value=catalog), patch('query_index.Index', FakeIndex):
                result = method_candidates(project, export, index='index.json', scalar_hints=True)
            self.assertEqual([c['scalar_argument_types'] for c in result['calls']],
                             [['float'], ['int'], ['int'], ['int'], None, ['long'], ['float'], ['double'], None])
            self.assertEqual([c['scalar_hint'] is not None for c in result['calls']],
                             [True, True, True, True, False, True, True, False, False])


class CompareMethodTests(unittest.TestCase):
    def test_all_scalar_hints_compare_multiple_owners(self):
        class FakeIndex:
            def at(self, owner, file, line, column, limit):
                return {'items': [{'relation': 'reference', 'kind': 'Invocation',
                                   'symbol': {'type': owner, 'id': owner + '#1', 'kind': 'Method',
                                              'name': owner + '.F(int)'}}]}

            def query(self, command, target, limit):
                return [{'declarations': [['a.cs', 2 if target == 'A#1' else 4, 3]]}]

        def call(owner, line):
            position = {'file': 'a.cs', 'line': line, 'column': 3}
            return {'owner': owner, 'name': 'F', 'position': {'file': 'a.cs', 'line': 8, 'column': 2},
                    'candidates': [{'position': position}], 'scalar_hint': position}

        usage = {'issues': [], 'calls': [call('A', 2), call('B', 5), {'owner': 'C', 'scalar_hint': None}]}
        result = compare(usage, FakeIndex(), None, include_inherited=True, scalar_hints=True, hints_only=True)
        self.assertEqual(result['scalar_hints'], {'matched': 1, 'mismatched': 1})
        self.assertEqual(result['examples'][0]['owner'], 'B')
        self.assertEqual(result['examples'][0]['scalar_status'], 'mismatched')

    def test_inherited_index_target_uses_declaring_type(self):
        class FakeIndex:
            def at(self, owner, file, line, column, limit):
                return {'items': [{'relation': 'reference', 'kind': 'Invocation',
                                   'symbol': {'type': 'N.Base', 'name': 'N.Base.F(int)',
                                              'kind': 'Method', 'id': None}}]}

            def query(self, command, target, limit):
                return [{'id': 'N.Base#1', 'symbol': 'N.Base.F(int)', 'declarations': [['base.cs', 2, 3]]}]

        usage = {'issues': [], 'calls': [{'owner': 'N.Derived', 'name': 'F',
                 'position': {'file': 'a.cs', 'line': 5, 'column': 2},
                 'candidates': [{'position': {'file': 'base.cs', 'line': 2, 'column': 3}}]}]}
        self.assertEqual(compare(usage, FakeIndex(), 'N.Derived')['counts'], {'outside_owner': 1})
        self.assertEqual(compare(usage, FakeIndex(), 'N.Derived', include_inherited=True)['counts'],
                         {'selected_in_candidates': 1})

    def test_selected_declaration_and_missing_target(self):
        class FakeIndex:
            def at(self, owner, file, line, column, limit):
                return {'items': [{'relation': 'reference', 'kind': 'Invocation',
                                   'symbol': {'type': owner, 'id': owner + '#1', 'kind': 'Method',
                                              'name': owner + '.F(int)'}}]}

            def query(self, command, target, limit):
                return [{'declarations': [['a.cs', 2, 3]]}]

        call = {'owner': 'N.A', 'name': 'F', 'position': {'file': 'a.cs', 'line': 5, 'column': 2},
                'candidates': [{'position': {'file': 'a.cs', 'line': 2, 'column': 3}},
                               {'position': {'file': 'a.cs', 'line': 3, 'column': 3}}]}
        usage = {'calls': [call], 'issues': []}
        result = compare(usage, FakeIndex(), 'N.A')
        self.assertEqual(result['counts'], {'selected_in_candidates': 1})
        call['candidates'].clear()
        result = compare(usage, FakeIndex(), 'N.A')
        self.assertEqual(result['counts'], {'selected_missing': 1})


if __name__ == '__main__':
    unittest.main()
