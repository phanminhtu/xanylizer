import codecs
import importlib.util
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

from csharp_method_candidates import method_candidates


compare = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-methods.py'))['compare_methods']


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class MethodCandidateTests(unittest.TestCase):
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


class CompareMethodTests(unittest.TestCase):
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
