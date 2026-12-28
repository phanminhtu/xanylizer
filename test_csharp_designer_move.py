import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from csharp_designer_move import apply, fingerprint, plan_move
from csharp_designer_scan import CONTROL


@unittest.skipUnless(shutil.which('git') and importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Git and Tree-sitter C#')
class DesignerMoveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.project = self.root / 'Demo.csproj'
        self.project.write_text('<Project />', encoding='utf-8')
        self.code = self.root / 'Form.cs'
        self.designer = self.root / 'Form.Designer.cs'
        self.code.write_bytes(b'''namespace Demo;
partial class Form : System.Windows.Forms.Control
{
    private System.Windows.Forms.Button button;
    public Form()
    {
        InitializeComponent();
        button = new System.Windows.Forms.Button();
        button.Text = "Save";
        Controls.Add(button);
    }
}
''')
        self.designer.write_bytes(b'''namespace Demo;
partial class Form
{
    private void InitializeComponent()
    {
    }
}
''')
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True, capture_output=True)
        subprocess.run(['git', 'add', '.'], cwd=self.root, check=True, capture_output=True)
        subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                        'commit', '-qm', 'fixture'], cwd=self.root, check=True, capture_output=True)
        self.export = self.root / 'msbuild.json'
        self.export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(self.project)},
                                           'Items': {'Compile': [{'Identity': 'Form.cs'},
                                                                 {'Identity': 'Form.Designer.cs'}]}}), encoding='utf-8')

        class FakeIndex:
            path = self.root / 'analysis-out/index.json'
            data = {'Format': 2, 'Engine': 'Roslyn', 'AnalysisLevel': 'Semantic', 'SourceRoot': '..',
                    'Project': 'Demo.csproj', 'CompilationFingerprint': 'fixture',
                    'TypeNames': [CONTROL], 'TypeBases': {'Demo.Form': CONTROL, 'System.Windows.Forms.Button': CONTROL},
                    'Types': [['Demo.Form', '', 0, [], None, '', 0, 0, ['Form.cs', 'Form.Designer.cs']]]}

            def query(self, command, target='', **kwargs):
                if command == 'status':
                    return {'fresh': True}
                if target == 'Demo.Form#1':
                    return [{'symbol': 'button', 'flags': ['Private'], 'value_type': 'System.Windows.Forms.Button'}]
                return [{'symbol': 'Text', 'flags': []}]

            def at(index, owner, file, line, column, limit=0):
                source = self.root / file
                tail = source.read_text(encoding='utf-8').splitlines()[line - 1][column - 1:]
                if tail.startswith('InitializeComponent'):
                    kind, ident, relation, typ, name = 'Method', 'Demo.Form#0', (
                        'declaration' if file.endswith('.Designer.cs') else 'reference'), 'Demo.Form', 'InitializeComponent'
                elif tail.startswith('button'):
                    kind, ident, relation, typ, name = 'Field', 'Demo.Form#1', (
                        'declaration' if 'private ' in source.read_text().splitlines()[line - 1] else 'reference'), 'Demo.Form', 'button'
                elif tail.startswith('new '):
                    kind, ident, relation, typ, name = 'Method', None, 'reference', 'System.Windows.Forms.Button', 'Button'
                elif tail.startswith('Text'):
                    kind, ident, relation, typ, name = 'Property', 'Demo.Form#2', 'reference', 'System.Windows.Forms.Button', 'Text'
                elif tail.startswith('Controls'):
                    kind, ident, relation, typ, name = 'Property', None, 'reference', CONTROL, CONTROL + '.Controls'
                elif tail.startswith('Add'):
                    kind, ident, relation, typ, name = 'Method', None, 'reference', 'Collection', 'Collection.Add'
                else:
                    return {'items': []}
                return {'items': [{'relation': relation, 'symbol': {'kind': kind, 'id': ident, 'type': typ, 'name': name}}]}

        self.index = FakeIndex()

    def test_plan_apply_and_fingerprint(self):
        original = self.code.read_bytes(), self.designer.read_bytes()
        files, statements = plan_move(self.project, self.export, self.index, 'Demo.Form')
        self.assertEqual(statements, ['this.button = new global::System.Windows.Forms.Button();',
                                      'this.button.Text = "Save";', 'this.Controls.Add(this.button);'])
        self.assertEqual(fingerprint(files), fingerprint(files))
        self.assertEqual(original, (self.code.read_bytes(), self.designer.read_bytes()))
        apply(files)
        self.assertNotIn(b'private System.Windows.Forms.Button button;', self.code.read_bytes())
        self.assertIn(b'private global::System.Windows.Forms.Button button;', self.designer.read_bytes())
        self.assertIn(b'this.Controls.Add(this.button);', self.designer.read_bytes())
        with self.assertRaises(ValueError):
            apply(files)

    def test_rollback_and_reject_unsupported_setup(self):
        files, _ = plan_move(self.project, self.export, self.index, 'Demo.Form')
        original = self.code.read_bytes(), self.designer.read_bytes()
        replace = os.replace
        calls = 0

        def fail_second(source, target):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError('write failed')
            replace(source, target)

        with patch('csharp_designer_move.os.replace', side_effect=fail_second):
            with self.assertRaises(OSError):
                apply(files)
        self.assertEqual(original, (self.code.read_bytes(), self.designer.read_bytes()))
        self.code.write_bytes(original[0].replace(b'"Save"', b'GetText()'))
        with self.assertRaises(ValueError):
            plan_move(self.project, self.export, self.index, 'Demo.Form')

    def test_preserve_bom_and_crlf(self):
        for path in (self.code, self.designer):
            path.write_bytes(b'\xef\xbb\xbf' + path.read_bytes().replace(b'\n', b'\r\n'))
        subprocess.run(['git', 'add', 'Form.cs', 'Form.Designer.cs'], cwd=self.root, check=True, capture_output=True)
        subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                        'commit', '-qm', 'encoding'], cwd=self.root, check=True, capture_output=True)
        files, _ = plan_move(self.project, self.export, self.index, 'Demo.Form')
        for _, after in files:
            self.assertTrue(after.startswith(b'\xef\xbb\xbf'))
            self.assertNotIn(b'\n', after.replace(b'\r\n', b''))


if __name__ == '__main__':
    unittest.main()
