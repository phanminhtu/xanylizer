import codecs
import importlib.util
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

from csharp_parameter_refs import parameter_refs

compare = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-parameters.py'))['compare_parameters']


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class ParameterRefsTests(unittest.TestCase):
    def test_contexts_and_nested_functions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = '''namespace N;
class A {
    int value;
    int F(int value) {
        int copy = value;
        value = value + 1;
        System.Func<int, int> f = x => x + value;
        int Local(int value) => value;
        this.value = copy;
        return copy + value;
    }
}'''
            (root / 'a.cs').write_bytes(codecs.BOM_UTF16_BE + source.encode('utf-16-be'))
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}]}}), encoding='utf-8')
            result = parameter_refs(project, export)
            self.assertEqual(result['issues'], [])
            self.assertEqual([u['name'] for u in result['uses']], ['value'] * 4)
            self.assertEqual({u['owner'] for u in result['uses']}, {'N.A'})
            self.assertEqual(len({tuple(u['declaration'].values()) for u in result['uses']}), 1)
            output = subprocess.check_output([sys.executable, str(Path(__file__).with_name('xanylizer.py')),
                                              'parameter-refs', str(project), '--evaluated', str(export),
                                              '--limit', '1'])
            self.assertEqual(json.loads(output)['total'], 4)

    def test_compare_reports_wrong_declaration(self):
        class FakeIndex:
            def at(self, owner, file, line, column, limit):
                return {'items': [{'relation': 'reference', 'symbol': {'id': 'N.A#1', 'kind': 'Parameter'}}]}

            def query(self, command, target, limit):
                return [{'declarations': [['a.cs', 2, 3]]}]

        use = {'owner': 'N.A', 'name': 'x', 'position': {'file': 'a.cs', 'line': 4, 'column': 2},
               'declaration': {'file': 'a.cs', 'line': 2, 'column': 3}}
        usage = {'uses': [use], 'issues': []}
        self.assertEqual(compare(usage, FakeIndex(), 'N.A')['counts'], {'matched': 1})
        use['declaration']['column'] = 4
        self.assertEqual(compare(usage, FakeIndex(), 'N.A')['counts'], {'mismatched': 1})


if __name__ == '__main__':
    unittest.main()
