import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from csharp_safe_cast_preview import RUNTIME_HELPERS, safe_cast_preview, verify_tracked_source


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class SafeCastPreviewTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('git'), 'Requires Git')
    def test_tracked_source_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'Nguồn.cs'
            source.write_bytes(b'class A {}\n')

            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)

            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            verify_tracked_source(root, source.name, source.read_bytes())
            git('update-index', '--assume-unchanged', source.name)
            source.write_bytes(b'class B {}\n')
            with self.assertRaises(ValueError):
                verify_tracked_source(root, source.name, source.read_bytes())
            with self.assertRaises(ValueError):
                verify_tracked_source(root, 'untracked.cs', b'')

    @patch('csharp_safe_cast_preview.verify_tracked_source')
    def test_index_evidence_and_unsupported_cases(self, verify_source):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'T.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = '''namespace N;
class T {
    string A(object value) => (string)RuntimeHelpers.GetObjectValue(value);
    string B(object value) {
        object copy = RuntimeHelpers.GetObjectValue(value);
        return (string)copy;
    }
    int C(object value) => (int)RuntimeHelpers.GetObjectValue(value);
    string D(object value) => (string)Other.GetObjectValue(value);
    string E(object value) => (string)RuntimeHelpers.GetObjectValue(/* keep */ value);
    int[] F(object value) => (int[])RuntimeHelpers.GetObjectValue(value);
    string[,] G(object value) => (string[,])RuntimeHelpers.GetObjectValue(value);
}'''
            path = root / 'T.cs'
            path.write_text(source, encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'T.cs'}]}}), encoding='utf-8')

            class FakeIndex:
                data = {'Format': 2, 'Engine': 'Roslyn', 'AnalysisLevel': 'Semantic',
                        'SourceRoot': '..', 'Types': [['N.T']]}
                path = root / 'analysis-out/index.json'
                fresh = True
                same_local = True
                bound = True

                def query(self, command, target='', detail=False):
                    return {'fresh': self.fresh} if command == 'status' else [{'value_type': 'object'}]

                def at(self, owner, file, line, column, limit=0):
                    row = source.splitlines()[line - 1][column - 1:]
                    if row.startswith('GetObjectValue') and self.bound:
                        return {'items': [{'relation': 'reference', 'kind': 'Invocation',
                                           'symbol': {'id': None, 'kind': 'Method', 'type': RUNTIME_HELPERS,
                                                      'name': RUNTIME_HELPERS + '.GetObjectValue(object)'}}]}
                    if row.startswith('value'):
                        return {'items': [{'relation': 'reference',
                                           'symbol': {'id': 'N.T#1', 'kind': 'Parameter'}}]}
                    if row.startswith('copy'):
                        declaration = line == 5
                        return {'items': [{'relation': 'declaration' if declaration else 'reference',
                                           'symbol': {'id': 'N.T#2' if declaration or self.same_local else 'N.T#3',
                                                      'kind': 'Local'}}]}
                    return {'items': []}

            index = FakeIndex()
            result = safe_cast_preview(project, export, index, path, diff=True)
            self.assertEqual([e['shape'] for e in result['edits']], ['cast', 'local_return', 'cast', 'cast'])
            self.assertEqual(len(result['skipped']), 3)
            self.assertIn('(value)', result['diff'])
            self.assertEqual(path.read_text(encoding='utf-8'), source)
            index.same_local = False
            self.assertEqual(len(safe_cast_preview(project, export, index, path)['edits']), 3)
            index.bound = False
            self.assertEqual(safe_cast_preview(project, export, index, path)['edits'], [])
            index.fresh = False
            with self.assertRaises(ValueError):
                safe_cast_preview(project, export, index, path)


if __name__ == '__main__':
    unittest.main()
