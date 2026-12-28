import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from csharp_type_catalog import type_catalog


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class TypeCatalogTests(unittest.TestCase):
    def test_partial_nested_generic_and_file_local_types(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('''namespace N;
partial class Outer<T> { class Inner<U,V> {} }
class Outer {}
file class Local { class Nested {} }
''', encoding='utf-8')
            (root / 'b.cs').write_text('''namespace N {
partial class Outer<T> {}
file class Local {}
class Dup {} class Dup {}
}''', encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}, {'Identity': 'b.cs'}]}}),
                              encoding='utf-8')
            result = type_catalog(project, export)
            rows = {row['key']: row for row in result['types']}
            self.assertEqual(len(rows['N.Outer`1']['declarations']), 2)
            self.assertFalse(rows['N.Outer`1']['conflict'])
            self.assertIn('N.Outer`1+Inner`2', rows)
            self.assertIn('N.Outer', rows)
            self.assertIn('file:a.cs::N.Local+Nested', rows)
            self.assertIn('file:b.cs::N.Local', rows)
            self.assertTrue(rows['N.Dup']['conflict'])
            self.assertFalse(result['semantic'])
            output = subprocess.check_output([sys.executable, str(Path(__file__).with_name('xanylizer.py')),
                                              'type-catalog', str(project), '--evaluated', str(export),
                                              '--type', 'N.Outer`1'])
            self.assertEqual(json.loads(output)['total_types'], 1)

    def test_missing_outside_and_invalid_sources_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'bad.cs').write_text('class {', encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': '../outside.cs'},
                                                                {'Identity': 'missing.cs'},
                                                                {'Identity': 'bad.cs'}]}}), encoding='utf-8')
            result = type_catalog(project, export)
            self.assertEqual(len(result['issues']), 3)
            self.assertEqual(result['types'], [])
            self.assertIn('parser_errors', [issue['reason'] for issue in result['issues']])

    def test_preprocessor_and_duplicate_compile_items(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('#if X\nclass A {}\n#else\nclass A {}\n#endif\n', encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}, {'Identity': 'a.cs'}]}}),
                              encoding='utf-8')
            result = type_catalog(project, export)
            self.assertTrue(result['files'][0]['preprocessor_present'])
            self.assertFalse(result['types'][0]['conflict'])
            self.assertEqual({issue['reason'] for issue in result['issues']},
                             {'opaque_preprocessor_branch', 'duplicate_compile_item'})


if __name__ == '__main__':
    unittest.main()
