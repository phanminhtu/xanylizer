"""Opt-in verifier model cache: cold defaults, exact artifacts, invalidation."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
RUNNER = ROOT / 'tools' / 'verify-csharp-project.py'
CACHE_KEYS = {'PythonFileModelCache', 'PythonAssemblyMetadataCache'}


class VerifierModelCacheTests(unittest.TestCase):
    def test_model_cache_rejected_inside_project_and_on_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            outside = Path(directory).resolve()
            root = outside / 'project'
            root.mkdir()
            project = root / 'Sample.csproj'
            project.write_text('<Project />')
            link = outside / 'linked.sqlite'
            try:
                link.symlink_to(outside / 'actual.sqlite')
            except (OSError, NotImplementedError):
                link = None
            for path in (root / 'models.sqlite', root / 'analysis-out' / 'models.sqlite', link):
                if path is None:
                    continue
                with self.subTest(path=path):
                    result = subprocess.run([sys.executable, str(RUNNER), '--project', str(project),
                                             '--dll', str(outside / 'dummy.dll'), '--model-cache', str(path)],
                                            capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('outside the project checkout', result.stderr)

    @unittest.skipUnless(os.environ.get('XANYLIZER_TEST_DLL'), 'Requires built Xanylizer DLL and .NET SDK')
    def test_real_verifier_cold_warm_exact_semantics_and_invalidation(self):
        from csharp_file_model_cache import PersistentFileModels
        with tempfile.TemporaryDirectory() as directory:
            outside = Path(directory).resolve()
            root = outside / 'project'
            root.mkdir()
            project = root / 'Sample.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                               '<TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>')
            (root / 'global.json').write_bytes((ROOT / 'global.json').read_bytes())
            (root / '.gitignore').write_text('bin/\nobj/\nanalysis-out/\n')
            (root / 'A.cs').write_text('namespace N; public class A { public void Run(B b) { b.Touch(); } }')
            (root / 'B.cs').write_text('namespace N; public class B { public void Touch() {} }')
            cache = outside / 'models.sqlite'
            output = root / 'analysis-out'
            syntax = output / 'python-syntax'

            def run(*command, check=True):
                result = subprocess.run(command, cwd=root, capture_output=True, text=True)
                if check:
                    self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)
                return result
            def commit():
                run('git', 'add', '.')
                run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                    '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
            def snapshot():
                manifest = json.loads((syntax / 'index.json').read_text())
                return ({k:v for k,v in manifest.items() if k not in CACHE_KEYS},
                        {p.name:p.read_bytes() for p in sorted((syntax / 'types').glob('*.json'))})
            def verify(cached):
                args = [sys.executable, str(RUNNER), '--project', str(project), '--dll',
                        str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), '--require-complete']
                if cached:
                    args.extend(['--model-cache', str(cache)])
                run(*args)
                summary = json.loads((output / 'csharp-verification-summary.json').read_text())
                result = snapshot()
                shutil.rmtree(output)
                return summary, result

            run('git', 'init', '-q'); commit()
            run('dotnet', 'restore', str(project), '--nologo')
            uncached, expected = verify(False)
            self.assertNotIn('python_model_cache', uncached)
            self.assertFalse(cache.exists())
            cold, cold_artifacts = verify(True)
            warm, warm_artifacts = verify(True)
            self.assertEqual(expected, cold_artifacts)
            self.assertEqual(expected, warm_artifacts)
            source_count = len(expected[0]['PythonSyntaxSources'])
            self.assertGreaterEqual(source_count, 2)  # MSBuild may include generated Compile entries.
            self.assertEqual(cold['python_model_cache']['misses'], source_count)
            self.assertEqual(warm['python_model_cache']['hits'], source_count)
            self.assertGreater(cold['python_assembly_metadata_cache']['misses'], 0)
            self.assertEqual(warm['python_assembly_metadata_cache']['hits'],
                             cold['python_assembly_metadata_cache']['misses'])
            self.assertEqual(warm['python_assembly_metadata_cache']['misses'], 0)
            for k in ('invocations', 'recall', 'member_accesses', 'compiler_inputs'):
                self.assertEqual(uncached[k], cold[k])
                self.assertEqual(uncached[k], warm[k])
            print('Verifier Python index seconds (uncached/cold-cache/warm-cache):',
                  uncached['python_build_index_seconds'], cold['python_build_index_seconds'],
                  warm['python_build_index_seconds'])

            # Source hash invalidation and rebinding run in the same verifier.
            (root / 'A.cs').write_text('namespace N; public class A { public void Run(B b) { b.Touch(); b.Touch(); } }')
            commit()
            changed, changed_artifacts = verify(True)
            self.assertGreaterEqual(changed['python_model_cache']['hits'], 1)
            self.assertGreaterEqual(changed['python_model_cache']['misses'], 1)
            self.assertEqual(changed['python_model_cache']['hits'] + changed['python_model_cache']['misses'],
                             len(changed_artifacts[0]['PythonSyntaxSources']))
            self.assertEqual(changed['invocations'], {'matched': 2})
            # A cache engine fingerprint mismatch must rebuild declarations,
            # without changing the published semantic artifact.
            with closing(sqlite3.connect(cache)) as con, con:
                con.execute("UPDATE models SET engine='stale'")
            refreshed, refreshed_artifacts = verify(True)
            self.assertEqual(refreshed['python_model_cache']['misses'], len(changed_artifacts[0]['PythonSyntaxSources']))
            self.assertEqual(changed_artifacts, refreshed_artifacts)
            # Unknown model-cache schema must fail closed rather than reuse.
            with closing(sqlite3.connect(cache)) as con, con:
                con.execute("UPDATE owner SET format='unknown'")
            with self.assertRaisesRegex(ValueError, 'different project or format'):
                with PersistentFileModels(cache, project):
                    pass


if __name__ == '__main__':
    unittest.main()
