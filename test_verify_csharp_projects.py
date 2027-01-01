import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch


module = runpy.run_path(str(Path(__file__).parent / 'tools/verify-csharp-projects.py'))
verify = module['verify_project']


class VerifyCSharpProjectsTests(unittest.TestCase):
    def test_preserves_existing_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.touch()
            (root / 'analysis-out').mkdir()
            with patch('subprocess.run') as run:
                result = verify(project, root / 'Xanylizer.dll')
            self.assertEqual(result['status'], 'failed')
            run.assert_not_called()

    def test_collects_summary_and_strict_options(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.touch()

            def run(command, **kwargs):
                self.assertIn('--memory', command)
                self.assertIn('--require-complete', command)
                self.assertNotIn('--external-oracle', command)
                output = root / 'analysis-out'
                output.mkdir()
                (output / 'csharp-verification-summary.json').write_text(json.dumps({
                    'compiler_inputs': {'verified': True}, 'recall': {'missed_positions': 0},
                    'member_accesses': {'missed_positions': 0}, 'roslyn_cli_seconds': 2,
                    'python_build_index_seconds': 1, 'peak_python_bytes': 100}), encoding='utf-8')
                return subprocess.CompletedProcess(command, 0, '', '')

            with patch('subprocess.run', side_effect=run):
                result = verify(project, root / 'Xanylizer.dll', memory=True, require_complete=True)
            self.assertEqual(result['status'], 'compared')
            self.assertTrue(result['compiler_inputs_verified'])
            self.assertEqual(result['invocations']['missed_positions'], 0)

    def test_collects_only_explicit_external_oracle_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.touch()
            expected = {'verified_snapshot': True, 'targets': 2}
            def run(command, **kwargs):
                self.assertEqual(command.count('--external-oracle'), 1)
                output = root / 'analysis-out'
                output.mkdir()
                (output/'csharp-verification-summary.json').write_text(json.dumps({
                    'compiler_inputs':{'verified':True},'recall':{},'member_accesses':{},
                    'roslyn_cli_seconds':2,'python_build_index_seconds':1,'peak_python_bytes':None,
                    'external_member_oracle':expected}))
                return subprocess.CompletedProcess(command,0,'','')
            with patch('subprocess.run', side_effect=run):
                result = verify(project,root/'Xanylizer.dll',external_oracle=True)
            self.assertEqual(result['status'],'compared')
            self.assertEqual(result['external_member_oracle'],expected)

    def test_reports_failed_process_without_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.touch()
            with patch('subprocess.run', return_value=subprocess.CompletedProcess([], 1, '', 'Build failed')):
                result = verify(project, root / 'Xanylizer.dll')
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['error'], 'Build failed')


if __name__ == '__main__':
    unittest.main()
