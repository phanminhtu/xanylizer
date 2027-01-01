"""Regression checks for read-only actual Roslyn warm-probe mode."""
from pathlib import Path
import hashlib
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parent
probe=runpy.run_path(str(ROOT/'tools/probe-external-oracle-cache.py'))['probe']


class ExternalOracleProbeTests(unittest.TestCase):
    def test_requires_both_actual_markers_and_unchanged_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'Fixture.csproj';p.write_text('<Project/>')
            dll=p.with_name('Analyzer.dll');dll.write_bytes(b'dll')
            data={'cache_key':'k','proof':{'commit':'c','dll':'d'},
                  'compiler_input_key':'i','manifest_sha256':'m','external_oracle_sha256':'a'*64,
                  'type_shards':1,'position_targets':2,'cold_roslyn_cli_seconds':9}
            success='C#: external oracle cache hit; exact sidecar verified\nC#: external oracle probe only; no output publication'
            ns=probe.__globals__
            for log,status,after,valid in (
                (success,0,data,True),(success,1,data,False),
                ('C#: whole index cache hit',0,data,False),
                (success,0,{**data,'manifest_sha256':'changed'},False)):
                with self.subTest(log=log,status=status,valid=valid),patch.dict(ns,{'snapshot':lambda *a:data}):
                    with patch.object(ns['subprocess'],'run',return_value=subprocess.CompletedProcess([],status,'',log)) as run:
                        # Return different evidence only on the second read.
                        with patch.dict(ns,{'snapshot':unittest.mock.Mock(side_effect=[data,after])}):
                            if valid:
                                result=probe(p,dll,'a'*64)
                                self.assertTrue(result['Verified'])
                                self.assertFalse(result['PythonIndexRebuilt'])
                            else:
                                with self.assertRaises(ValueError): probe(p,dll,'a'*64)
                            self.assertEqual(run.call_count,1)
                            self.assertEqual(run.call_args.kwargs['env']['XANYLIZER_EXTERNAL_ORACLE_PROBE_ONLY'],'1')
            with self.assertRaises(ValueError): probe(p,dll,'not-a-hash')

    @unittest.skipUnless(os.environ.get('XANYLIZER_TEST_DLL'),'Requires built Xanylizer DLL and SDK with external probe mode')
    def test_genuine_probe_only_keeps_cold_artifact_bytes_and_fails_closed(self):
        with tempfile.TemporaryDirectory(prefix='xany-external-probe-') as directory:
            base=Path(directory).resolve();root=base/'source';root.mkdir()
            project=root/'Fixture.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>')
            (root/'Case.cs').write_text('class C { int Read(string s) => s.Length; }')
            (root/'global.json').write_bytes((ROOT/'global.json').read_bytes())
            (root/'.gitignore').write_text('bin/\nobj/\nanalysis-out/\n')
            dll=Path(os.environ['XANYLIZER_TEST_DLL']).resolve()
            def run(*args,env=None,success=True):
                value=subprocess.run(args,cwd=root,env=env,capture_output=True,text=True)
                self.assertEqual(value.returncode==0,success,value.stdout+'\n'+value.stderr)
                return value
            run('git','init','-q');run('git','add','.')
            run('git','-c','user.name=Test','-c','user.email=test@example.invalid','-c','commit.gpgsign=false','commit','-qm','fixture')
            run('dotnet','restore',str(project),'--nologo')
            run(sys.executable,str(ROOT/'tools/verify-csharp-project.py'),'--project',str(project),
                '--dll',str(dll),'--external-oracle-cache',str(base/'cache'),'--require-complete')
            output=root/'analysis-out'
            def snapshot():
                return {p.relative_to(output).as_posix():p.read_bytes() for p in output.rglob('*') if p.is_file()}
            prior=snapshot()
            sha=hashlib.sha256(prior['external-member-oracle.json']).hexdigest()
            report=probe(project,dll,sha)
            self.assertTrue(report['ByteIdentical'])
            self.assertEqual(prior,snapshot())
            env=dict(os.environ,XANYLIZER_EXTERNAL_ORACLE_CACHE='1',
                XANYLIZER_EXTERNAL_ORACLE_PROBE_ONLY='1',XANYLIZER_EXTERNAL_ORACLE_EXPECTED_SHA256='0'*64,
                XANYLIZER_UPDATE_AGENTS='0',XANYLIZER_CSHARP_CACHE='0')
            value=run('dotnet',str(dll),'index',str(project),'--external-oracle',env=env,success=False)
            self.assertIn('External oracle probe cache miss; no semantic export',value.stderr)
            self.assertEqual(prior,snapshot())


if __name__=='__main__':unittest.main()
