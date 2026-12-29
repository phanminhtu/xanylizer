"""Safety checks for the C# project verification runner."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


RUNNER = Path(__file__).resolve().parent / 'tools' / 'verify-csharp-project.py'


class VerifyCSharpProjectTests(unittest.TestCase):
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
