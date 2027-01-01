import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from csharp_designer_scan import CONTROL, designer_scan


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class DesignerScanTests(unittest.TestCase):
    @patch('csharp_designer_scan.verify_tracked_source')
    def test_hierarchy_and_creation_evidence(self, verify_source):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'T.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = '''namespace Demo;
class Button : System.Windows.Forms.Control {}
class Form : System.Windows.Forms.Control {
    Button button;
    void InitializeComponent() { button = new Button(); }
    void Run() { button = new Button(); var local = new Button(); var ext = new ExternalButton(); var x = new Unknown(); }
}
class Other { void Run() { var x = new Button(); } }
'''
            (root / 'T.cs').write_text(source, encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'T.cs'}]}}), encoding='utf-8')

            class FakeIndex:
                path = root / 'analysis-out/index.json'
                data = {'Format': 2, 'Engine': 'Roslyn', 'AnalysisLevel': 'Semantic', 'SourceRoot': '..',
                        'TypeNames': [CONTROL, 'object'], 'TypeBases': {'Vendor.ExternalButton': CONTROL}, 'Types': [
                            ['Demo.Button', '', 0], ['Demo.Form', '', 0], ['Demo.Other', '', 1]]}

                def query(self, command):
                    return {'fresh': True}

                def at(self, owner, file, line, column, limit=0):
                    token = source.splitlines()[line - 1][column - 1:]
                    if token.startswith('new Button'):
                        return {'items': [{'relation': 'reference', 'symbol': {'kind': 'Method', 'type': 'Demo.Button'}}]}
                    if token.startswith('new Unknown'):
                        return {'items': [{'relation': 'reference', 'symbol': {'kind': 'Method', 'type': 'External.Unknown'}}]}
                    if token.startswith('new ExternalButton'):
                        return {'items': [{'relation': 'reference', 'symbol': {'kind': 'Method', 'type': 'Vendor.ExternalButton'}}]}
                    if token.startswith('button'):
                        return {'items': [{'relation': 'reference', 'symbol': {'kind': 'Field', 'type': 'Demo.Form'}}]}
                    return {'items': []}

            result = designer_scan(project, export, FakeIndex(), file='T.cs')
            self.assertEqual([c['Target'] for c in result['controls']], ['button', 'local', 'ext'])
            self.assertEqual([c['Review'] for c in result['controls']],
                             ['Review with designer-move', 'Review local lifetime and uses',
                              'Review local lifetime and uses'])
            self.assertEqual(result['unresolved'][0]['reason'], 'creation_hierarchy_unknown')
            self.assertEqual(result['issues'], [])
            self.assertFalse(result['writes_source'])
            verify_source.assert_called_once()
            # Regions and their trailing labels do not change the compiled
            # source; conditional directives still prohibit raw-syntax scan.
            source = source.replace('    void Run() { button', '    #region Build controls\n    void Run() { button').replace(
                'var x = new Unknown(); }','var x = new Unknown(); }\n    #endregion Build controls')
            (root / 'T.cs').write_text(source, encoding='utf-8')
            region = designer_scan(project, export, FakeIndex(), file='T.cs')
            self.assertEqual([c['Target'] for c in region['controls']], ['button','local','ext'])
            self.assertEqual([u['reason'] for u in region['unresolved']], ['creation_hierarchy_unknown'])
            source = source.replace('#region Build controls','#if DEBUG').replace('#endregion Build controls','#endif')
            (root / 'T.cs').write_text(source, encoding='utf-8')
            conditional = designer_scan(project, export, FakeIndex(), file='T.cs')
            self.assertEqual(conditional['controls'],[])
            self.assertTrue(conditional['unresolved'])
            self.assertTrue(all(u['reason']=='conditional_source' for u in conditional['unresolved']))
            with self.assertRaises(ValueError):
                designer_scan(project, export, FakeIndex(), file='../outside.cs')


if __name__ == '__main__':
    unittest.main()
