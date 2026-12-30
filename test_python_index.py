import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from python_index import evaluate_project, index_project


class PythonIndexTests(unittest.TestCase):
    def test_explicit_msbuild_matches_roslyn_host(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / 'A.csproj'
            export = json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)}, 'Items': {'Compile': []}})
            with patch('python_index.subprocess.run', return_value=subprocess.CompletedProcess([], 0, export, '')) as run:
                evaluate_project(project, env={'XANYLIZER_MSBUILD': 'MSBuild.exe'})
            self.assertEqual(run.call_args.args[0][:2], ['MSBuild.exe', str(project)])

    def test_compiler_inputs_build_and_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / 'A.csproj'
            export = json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                 'DefineConstants': 'DEBUG;NET9_0_OR_GREATER'},
                                 'Items': {'Compile': [{'Identity': 'obj/Generated.cs'}]}})
            results = [subprocess.CompletedProcess([], 0, export, ''),
                       subprocess.CompletedProcess([], 0, 'Build warning\n' + export, '')]
            with patch('python_index.subprocess.run', side_effect=results) as run:
                self.assertEqual(json.loads(evaluate_project(project, compiler_inputs=True)), json.loads(export))
                self.assertNotIn('-target:Build', run.call_args_list[0].args[0])
                self.assertIn('-target:Build', run.call_args_list[1].args[0])

    def test_msbuild_configuration_and_framework(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            export = json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                 'TargetFrameworks': 'net8.0;net9.0'},
                                 'Items': {'Compile': []}})
            result = subprocess.CompletedProcess([], 0, export, '')
            with patch('python_index.subprocess.run', return_value=result) as run, \
                    patch('python_index.build_index', return_value=Path('index.json')) as build:
                with self.assertRaisesRegex(ValueError, 'Select a target framework'):
                    index_project(project)
                path = index_project(project, configuration='Release', framework='net9.0', replace=True)
                self.assertEqual(path, Path('index.json'))
                self.assertIn('-p:Configuration=Release', run.call_args.args[0])
                self.assertIn('-p:TargetFramework=net9.0', run.call_args.args[0])
                self.assertTrue(build.call_args.args[2])

    def test_evaluated_input_cannot_override_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'supplied MSBuild export'):
                index_project(project, evaluated='export.json', framework='net9.0')
