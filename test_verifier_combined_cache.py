"""Opt-in genuine Roslyn/Python combined cache integration."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
CACHE_INFO = {'PythonFileModelCache', 'PythonAssemblyMetadataCache'}


class VerifierCombinedCacheTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('XANYLIZER_TEST_DLL'), 'Requires built Xanylizer DLL and .NET SDK')
    def test_combined_cold_warm_corrupt_source_and_flag_invalidation(self):
        with tempfile.TemporaryDirectory(prefix='xany-combined-cache-') as temp:
            base = Path(temp).resolve()
            root = base / 'source'
            root.mkdir()
            project = root / 'Fixture.csproj'
            project_text = ('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                            '<TargetFramework>net9.0</TargetFramework><DefineConstants>DEMO</DefineConstants>'
                            '</PropertyGroup></Project>')
            project.write_text(project_text, encoding='utf-8')
            (root / 'global.json').write_bytes((ROOT / 'global.json').read_bytes())
            (root / '.gitignore').write_text('bin/\nobj/\nanalysis-out/\n', encoding='utf-8')
            source = root / 'A.cs'
            source.write_text('namespace N; public class A { public void Run(B b) { b.Touch(); } }', encoding='utf-8')
            (root / 'B.cs').write_text('namespace N; public class B { public void Touch() {} }', encoding='utf-8')
            oracle = base / 'oracle'
            model = base / 'model.sqlite'
            output = root / 'analysis-out'

            def run(*args):
                result = subprocess.run(args, cwd=root, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)
                return result.stdout

            def commit():
                run('git','add','.')
                run('git','-c','user.name=Test','-c','user.email=test@example.invalid',
                    '-c','commit.gpgsign=false','commit','-qm','fixture')

            def snapshot():
                syntax = output / 'python-syntax'
                manifest = json.loads((syntax/'index.json').read_text(encoding='utf-8'))
                return ({k:v for k,v in manifest.items() if k not in CACHE_INFO},
                        {p.name:p.read_bytes() for p in sorted((syntax/'types').glob('*.json'))},
                        (output/'index.json').read_bytes(),
                        {p.name:p.read_bytes() for p in sorted((output/'types').glob('*.json'))},
                        json.loads((output/'csharp-catalog-comparison.json').read_text(encoding='utf-8')),
                        json.loads((output/'csharp-invocation-comparison.json').read_text(encoding='utf-8')))

            def verify(cached):
                args = [sys.executable,str(ROOT/'tools/verify-csharp-project.py'),'--project',str(project),
                        '--dll',str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()),'--require-complete']
                if cached:
                    args.extend(('--oracle-cache',str(oracle),'--model-cache',str(model)))
                log = run(*args)
                summary = json.loads((output/'csharp-verification-summary.json').read_text(encoding='utf-8'))
                artifacts = snapshot()
                shutil.rmtree(output)
                return summary,artifacts,log

            run('git','init','-q');commit()
            run('dotnet','restore',str(project),'--nologo')
            uncached, baseline, _ = verify(False)
            self.assertNotIn('roslyn_oracle_cache',uncached)
            self.assertNotIn('python_model_cache',uncached)
            self.assertFalse(oracle.exists())
            self.assertFalse(model.exists())
            cold, cold_artifacts, cold_log = verify(True)
            self.assertEqual(cold['roslyn_oracle_cache'],'full')
            self.assertEqual(cold_artifacts,baseline)
            warm, warm_artifacts, warm_log = verify(True)
            self.assertEqual(warm['roslyn_oracle_cache'],'reused',warm_log)
            self.assertEqual(warm_artifacts,baseline)
            for key in ('python_model_cache','python_assembly_metadata_cache'):
                self.assertGreater(warm[key]['hits'],0)
                self.assertEqual(warm[key]['misses'],0)
            for key in ('invocations','recall','member_accesses','compiler_inputs'):
                self.assertEqual(uncached[key],cold[key])
                self.assertEqual(uncached[key],warm[key])
            print('Combined verifier seconds (Roslyn, Python):',
                  [(r['roslyn_cli_seconds'],r['python_build_index_seconds']) for r in (uncached,cold,warm)])
            entries = [p for p in oracle.iterdir() if p.is_dir() and (p/'seal.json').is_file()]
            self.assertEqual(len(entries),1,cold_log)
            next((entries[0]/'types').glob('*.json')).write_bytes(b'corrupt shard')
            corrupted, artifacts, _ = verify(True)
            self.assertEqual(corrupted['roslyn_oracle_cache'],'full')
            self.assertEqual(artifacts,baseline)
            source.write_text('namespace N; public class A { public void Run(B b) { b.Touch(); b.Touch(); } }',encoding='utf-8')
            commit()
            changed, _, _ = verify(True)
            self.assertEqual(changed['roslyn_oracle_cache'],'full')
            self.assertEqual(changed['invocations'],{'matched':2})
            self.assertGreater(changed['python_model_cache']['misses'],0)
            project.write_text(project_text.replace('DEMO','DEMO;SECOND'),encoding='utf-8')
            commit()
            flags, flags_artifacts, _ = verify(True)
            self.assertEqual(flags['roslyn_oracle_cache'],'full')
            self.assertTrue(flags['compiler_inputs']['verified'])
            fresh, flags_uncached, _ = verify(False)
            self.assertEqual(flags_artifacts,flags_uncached)


if __name__ == '__main__':
    unittest.main()
