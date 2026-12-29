"""Safety checks for the C# project verification runner."""
from pathlib import Path
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest


RUNNER = Path(__file__).resolve().parent / 'tools' / 'verify-csharp-project.py'
compare_compiler_inputs = runpy.run_path(str(RUNNER))['compare_compiler_inputs']


class VerifyCSharpProjectTests(unittest.TestCase):
    def test_compiler_input_comparison(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            files = {root / 'A.cs': 'hash'}
            properties = {'DefineConstants': 'DEBUG;NET9_0'}
            options = {'PreprocessorSymbols': ['NET9_0', 'DEBUG'], 'UnmappedTrees': 0}
            result = compare_compiler_inputs(root, ['A.cs'], properties, options, files)
            self.assertTrue(result['verified'])
            files[root / 'Generated.cs'] = 'hash'
            options['PreprocessorSymbols'].append('TRACE')
            options['UnmappedTrees'] = 1
            result = compare_compiler_inputs(root, ['A.cs', 'B.cs'], properties, options, files)
            self.assertFalse(result['verified'])
            self.assertEqual(result['python_only_files'], ['B.cs'])
            self.assertEqual(result['roslyn_only_files'], ['Generated.cs'])
            self.assertEqual(result['roslyn_only_symbols'], ['TRACE'])
            self.assertEqual(result['unmapped_roslyn_trees'], 1)

    @unittest.skipUnless(os.environ.get('XANYLIZER_TEST_DLL'), 'Requires the built Xanylizer DLL and .NET SDK')
    def test_clean_project_against_roslyn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'Sample.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                               '<TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>', encoding='utf-8')
            (root / 'global.json').write_bytes((RUNNER.parent.parent / 'global.json').read_bytes())
            (root / '.gitignore').write_text('bin/\nobj/\nanalysis-out/\n', encoding='utf-8')
            (root / 'Node.cs').write_text('''namespace Sample;
public class Node {
    public int Value;
    public void Increment() { Value++; }
    public void Twice() { Increment(); Increment(); }
}
''', encoding='utf-8')

            def run(*command):
                result = subprocess.run(command, cwd=root, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)

            run('git', 'init', '-q')
            run('git', 'add', '.')
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            run('dotnet', 'restore', str(project), '--nologo')
            run(sys.executable, str(RUNNER), '--project', str(project), '--dll',
                str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), '--memory', '--require-complete')
            summary = json.loads((root / 'analysis-out' / 'csharp-verification-summary.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['invocations'], {'matched': 2})
            self.assertEqual(summary['member_accesses']['counts'], {'matched': 1})
            self.assertEqual(summary['recall']['missed_positions'], 0)
            self.assertTrue(summary['compiler_inputs']['verified'])
            self.assertGreater(summary['peak_python_bytes'], 0)

    def test_existing_index_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'Sample.csproj'
            project.write_text('<Project />', encoding='utf-8')
            output = root / 'analysis-out'
            output.mkdir()
            index = output / 'index.json'
            index.write_text('existing index', encoding='utf-8')
            result = subprocess.run([sys.executable, str(RUNNER), '--project', str(project),
                                     '--dll', str(root / 'missing.dll')], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('analysis-out already exists', result.stderr)
            self.assertEqual(index.read_text(encoding='utf-8'), 'existing index')

    def test_missing_project_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run([sys.executable, str(RUNNER), '--project', str(root / 'missing.csproj'),
                                     '--dll', str(root / 'missing.dll')], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('A C# project file is required', result.stderr)
