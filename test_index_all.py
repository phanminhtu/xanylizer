import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import index_all
from query_index import index_status


class IndexAllTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def file(self, name, content=''):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def test_discovery(self):
        self.file('App/A.csproj')
        self.file('App/B.CSPROJ')
        self.file('App/obj/Generated.csproj')
        self.file('App/analysis-out/projects/A.csproj/Bad.csproj')
        self.file('Firmware/platformio.ini')
        self.file('Firmware/compile_commands.json')
        self.file('Native/compile_commands.json')
        self.file('Phone/Phone.xcodeproj/project.pbxproj')
        projects, errors = index_all.discover(self.root)
        self.assertEqual(errors, [])
        self.assertEqual({p.relative_to(self.root).as_posix() for p in projects},
                         {'App/A.csproj', 'App/B.CSPROJ', 'Firmware/platformio.ini',
                          'Native/compile_commands.json', 'Phone/Phone.xcodeproj'})

    def test_source_discovery_without_git(self):
        self.file('src/A.cs')
        self.file('src/B.CS')
        self.file('src/C.txt')
        self.file('obj/Generated.cs')
        result = index_all.discover_files(self.root, ['.cs'])
        self.assertEqual(result['mode'], 'filesystem')
        self.assertEqual(result['files'], ['src/A.cs', 'src/B.CS'])
        with self.assertRaises(ValueError):
            index_all.discover_files(self.root, ['cs'])

    def test_source_discovery_honors_git_ignores(self):
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        self.file('.gitignore', 'Ignored.cs\n')
        self.file('src/A.cs')
        self.file('src/Ignored.cs')
        self.file('src/obj/Generated.cs')
        result = index_all.discover_files(self.root / 'src', ['.cs'])
        self.assertEqual(result['mode'], 'git')
        self.assertEqual(result['files'], ['A.cs'])

    def test_dry_run_writes_nothing(self):
        self.file('A.csproj')
        with patch.object(sys, 'argv', ['index-all', str(self.root), '--dry-run']), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(index_all.main(), 0)
        self.assertIn('A.csproj', output.getvalue())
        self.assertFalse((self.root / 'analysis-out').exists())

    def test_batch_isolates_projects_and_continues_after_failure(self):
        self.file('App/A.csproj')
        self.file('App/B.csproj')
        dll = self.file('tool.dll')
        calls = []

        def run(command, **kwargs):
            project = Path(command[-1])
            calls.append(kwargs['env']['XANYLIZER_INDEX_PROJECT'])
            if project.name == 'A.csproj':
                return subprocess.CompletedProcess(command, 1)
            self.file('App/analysis-out/projects/B.csproj/index.json', '{}')
            return subprocess.CompletedProcess(command, 0)

        with patch.dict(os.environ, {'XANYLIZER_DLL': str(dll)}), \
                patch.object(sys, 'argv', ['index-all', str(self.root)]), \
                patch.object(index_all.subprocess, 'run', side_effect=run), \
                patch.object(index_all, 'status', return_value={'fresh': True, 'compiler_errors': 0, 'workspace_diagnostics': 0}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(index_all.main(), 1)
        report = json.loads((self.root / 'analysis-out/index-all.json').read_text(encoding='utf-8'))
        self.assertEqual(calls, ['A.csproj', 'B.csproj'])
        self.assertEqual([p['status'] for p in report['projects']], ['failed', 'indexed'])
        self.assertNotEqual(report['projects'][0]['index'], report['projects'][1]['index'])

    def test_status_uses_source_root_for_nested_index(self):
        def git(*args):
            return subprocess.check_output(['git', '-C', str(self.root), *args], stderr=subprocess.DEVNULL)
        git('init', '-q')
        self.file('App/A.csproj')
        git('add', 'App/A.csproj')
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'source')
        app = self.root / 'App'
        tree = subprocess.check_output(['git', '-C', str(app), '-c', 'core.quotePath=true',
                                        'ls-tree', '-r', 'HEAD', '--', '.']).decode().strip()
        manifest = {'Format': 2, 'Revision': 3, 'FingerprintMode': 'project-tree-v2',
                    'SourceRoot': '../../..', 'SourceFingerprint': hashlib.sha256(tree.encode()).hexdigest(),
                    'Types': [], 'UnresolvedCandidates': 0}
        index = self.file('App/analysis-out/projects/A.csproj/index.json', json.dumps(manifest))
        self.assertTrue(index_status(index, manifest)['fresh'])


if __name__ == '__main__':
    unittest.main()
