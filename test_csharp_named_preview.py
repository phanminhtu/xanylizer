import codecs
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from csharp_named_apply import run as apply_named, validation_plan
from csharp_named_preview import apply_insertions, named_preview


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class NamedPreviewTests(unittest.TestCase):
    def test_validation_offsets_and_hash_checked_application(self):
        raw = codecs.BOM_UTF8 + '😀 this.F(1);'.encode('utf-8')
        doc = SimpleNamespace(raw=raw, file='a.cs')
        plan = validation_plan(doc, [{'byte': raw.index(b'1'), 'text': 'number: '}], 'compilation')
        self.assertEqual(plan['Edits'], [{'Start': 10, 'Text': 'number: '}])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = root / 'a.cs'
            original = b'class A { void F(int number) {} void Run() { this.F(1); } }'
            source.write_bytes(original)
            for args in (['init', '-q'], ['add', '.'],
                         ['-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}]}}), encoding='utf-8')
            index = SimpleNamespace(path=root / 'analysis-out/index.json',
                                    data={'CompilationFingerprint': 'fixture'})
            with patch('csharp_named_apply.Index', return_value=index), \
                 patch('csharp_named_apply.compiler_evidence', return_value=({}, {}, 'fixture')), \
                 patch('csharp_named_apply.verify_compiler_source'), \
                 patch('csharp_named_apply.validate') as validate:
                preview = apply_named(project, export, index.path, source, Path('validator'))
                self.assertTrue(preview['Validated'])
                self.assertEqual(source.read_bytes(), original)
                with self.assertRaisesRegex(ValueError, 'Preview hash changed'):
                    apply_named(project, export, index.path, source, Path('validator'), '0' * 64)
                validate.side_effect = ValueError('binding changed')
                with self.assertRaisesRegex(ValueError, 'binding changed'):
                    apply_named(project, export, index.path, source, Path('validator'), preview['SHA256'])
                self.assertEqual(source.read_bytes(), original)
                validate.side_effect = None
                apply_named(project, export, index.path, source, Path('validator'), preview['SHA256'])
                self.assertIn(b'this.F(number: 1)', source.read_bytes())

    def test_preview_preserves_source_and_encoding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = '''namespace N;
partial class A {
    void Run(int n) {
        this.F(/* keep */ 1, "x");
        this.F(n, "y");
        this.F(@class: 2, text: "z");
        F(3, "z");
        this.G(1);
    }
    static void G(int value) {}
}'''.replace('\n', '\r\n')
            raw = codecs.BOM_UTF16_BE + source.encode('utf-16-be')
            (root / 'a.cs').write_bytes(raw)
            (root / 'b.cs').write_text('namespace N; partial class A { void F(int @class, string text) {} }',
                                       encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}, {'Identity': 'b.cs'}]}}),
                              encoding='utf-8')
            result = named_preview(project, export, 'a.cs', diff=True)
            self.assertFalse(result['semantic'])
            self.assertEqual(len(result['edits']), 4)
            self.assertEqual(result['skipped_calls'], 3)
            after = apply_insertions(raw, result['edits'], 'utf-16-be')
            self.assertTrue(after.startswith(codecs.BOM_UTF16_BE))
            self.assertIn('this.F(/* keep */ @class: 1, text: "x");', after.decode('utf-16-be'))
            self.assertIn('this.F(@class: n, text: "y");', after.decode('utf-16-be'))
            self.assertIn('\r\n', after.decode('utf-16-be'))
            self.assertIn('+', result['diff'])
            self.assertEqual((root / 'a.cs').read_bytes(), raw)
            cli = subprocess.check_output([sys.executable, str(Path(__file__).with_name('xanylizer.py')),
                                           'named-preview', str(project), '--evaluated', str(export),
                                           '--file', 'a.cs'], text=True)
            self.assertEqual(json.loads(cli)['edits'], result['edits'])
            with self.assertRaises(ValueError):
                named_preview(project, export, '../outside.cs')
            with self.assertRaises(ValueError):
                named_preview(project, export, 'missing.cs')

    def test_conditional_code_is_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('''class A {
    void F(int value) {}
    void Run() { this.F(1); }
#if DEBUG
    void G() {}
#endif
}''', encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}]}}), encoding='utf-8')
            result = named_preview(project, export, 'a.cs')
            self.assertEqual(result['edits'], [])
            self.assertEqual(result['skipped_calls'], 1)


if __name__ == '__main__':
    unittest.main()
