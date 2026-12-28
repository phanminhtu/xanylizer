import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from xanylizer import discover_projects, project_info
import test_query_index


class ProjectInfoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / 'Sample.csproj'
        self.project.write_text('<Project />', encoding='utf-8')

    def test_missing_index_does_not_require_dotnet(self):
        result = project_info(self.root)
        self.assertEqual(result['project'], str(self.project))
        self.assertEqual(result['status'], {'fresh': False, 'reasons': ['missing_index']})

    def test_discovery_reuses_batch_rules(self):
        excluded = self.root / 'build'
        excluded.mkdir()
        (excluded / 'Ignored.csproj').write_text('<Project />', encoding='utf-8')
        (self.root / 'platformio.ini').touch()
        (self.root / 'compile_commands.json').touch()
        result = discover_projects(self.root)
        self.assertEqual(set(result['projects']), {str(self.project), str(self.root / 'platformio.ini')})
        self.assertEqual(result['errors'], [])
        with self.assertRaises(ValueError):
            discover_projects(self.root / 'missing')

    def test_batch_index_is_selected_for_project(self):
        index = self.root / 'analysis-out' / 'projects' / self.project.name / 'index.json'
        index.parent.mkdir(parents=True)
        index.write_text(json.dumps({'Project': self.project.name}), encoding='utf-8')
        with patch('query_index.index_status', return_value={'fresh': True}):
            result = project_info(self.project)
        self.assertEqual(result['index'], str(index))
        self.assertTrue(result['status']['fresh'])

    def test_rejects_index_for_another_project(self):
        index = self.root / 'other.json'
        index.write_text(json.dumps({'Project': 'Other.csproj'}), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'different project'):
            project_info(self.project, index)

    def test_cli_returns_json(self):
        cli = Path(__file__).with_name('xanylizer.py')
        result = subprocess.run([sys.executable, str(cli), 'project-info', str(self.project)],
                                capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), project_info(self.project))

    def test_files_cli_pages_results(self):
        (self.root / 'A.cs').touch()
        (self.root / 'B.cs').touch()
        cli = Path(__file__).with_name('xanylizer.py')
        result = subprocess.run([sys.executable, str(cli), 'files', str(self.root), '--suffix', '.cs',
                                 '--limit', '1', '--offset', '1'], capture_output=True, text=True, check=True)
        data = json.loads(result.stdout)
        self.assertEqual(data['total'], 2)
        self.assertEqual(data['files'], ['B.cs'])


class BenchmarkTests(unittest.TestCase):
    def test_partial_index_requires_explicit_opt_in(self):
        fixture = test_query_index.QueryIndexTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        (fixture.folder / 'types/b.json').unlink()
        benchmark = runpy.run_path(str(Path(__file__).parent / 'tools/benchmark-python-index.py'))['benchmark']
        with self.assertRaisesRegex(ValueError, 'Missing index shards'):
            benchmark(fixture.path, 'members', 'Star.A', 1)
        result = benchmark(fixture.path, 'members', 'Star.A', 1, allow_partial=True)
        self.assertTrue(result['equal'])
        self.assertIsNone(result['index_bytes'])
        self.assertEqual(result['missing_shards'], 1)


if __name__ == '__main__':
    unittest.main()
