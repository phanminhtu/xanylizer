#!/usr/bin/env python3
"""Measure one warm actual Roslyn cache check, without a second Python index.

Requires a trusted cold --external-oracle-cache verification in the same
clean checkout. The probe-only C# path must fail before semantic export on
any cache miss; it deliberately skips lookup/agent publication.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from csharp_oracle_cache import digest,evidence,verified_manifest,verified_external


def snapshot(project,dll,expected_sha):
    output=project.parent/'analysis-out'
    if output.is_symlink() or not output.is_dir():
        raise ValueError('Expected existing ordinary cold verification output.')
    files={name:output/name for name in ('csharp-verification-summary.json','msbuild-python.json',
                                         'external-member-oracle.json','index.json')}
    if any(p.is_symlink() or not p.is_file() for p in files.values()):
        raise ValueError('Cold verification artifacts missing or linked.')
    cold=json.loads(files['csharp-verification-summary.json'].read_bytes())
    evaluated=files['msbuild-python.json'].read_bytes()
    key,proof,git_cache=evidence(project,dll,evaluated,external=True)
    if git_cache.is_symlink() or not git_cache.is_file():
        raise ValueError('Missing dedicated external compiler cache metadata.')
    if (cold.get('project')!=str(project) or cold.get('roslyn_oracle_cache')!='full' or
            (cold.get('compiler_inputs') or {}).get('verified') is not True or
            type(cold.get('roslyn_cli_seconds')) not in (int,float) or cold['roslyn_cli_seconds']<=0 or
            not math.isfinite(cold['roslyn_cli_seconds'])):
        raise ValueError('Expected a trusted cold full Roslyn verification summary.')
    data,manifest_sha=verified_manifest(output,project,proof)
    metadata=json.loads(git_cache.read_bytes())
    if (metadata.get('ManifestHash')!=manifest_sha or metadata.get('SourceFingerprint')!=data['SourceFingerprint']):
        raise ValueError('Cold compiler cache metadata differs from manifest.')
    actual_sha=verified_external(output,project,proof,data,metadata,manifest_sha)
    summary=cold.get('external_member_oracle') or {}
    oracle_raw=files['external-member-oracle.json'].read_bytes()
    if hashlib.sha256(oracle_raw).hexdigest()!=actual_sha:
        raise ValueError('External oracle bytes changed during probe snapshot.')
    positions=len(json.loads(oracle_raw)['Positions'])
    if (summary.get('position_targets')!=positions or actual_sha!=expected_sha or summary.get('verified_snapshot') is not True or
            summary.get('sha256')!=expected_sha or summary.get('roslyn_manifest_sha256')!=manifest_sha):
        raise ValueError('Expected trusted cold external oracle SHA does not match.')
    # The manifest digest commits to all exact shard paths and byte hashes;
    # verified_manifest hashes every shard and rejects extra/missing files.
    return {'cache_key':key,'proof':proof,'compiler_input_key':metadata['Key'],
            'metadata_sha256':digest(git_cache),'cold_summary_sha256':digest(files['csharp-verification-summary.json']),
            'evaluated_sha256':hashlib.sha256(evaluated).hexdigest(),'manifest_sha256':manifest_sha,
            'external_oracle_sha256':actual_sha,'type_shards':len(data['Types']),
            'position_targets':summary['position_targets'],'cold_roslyn_cli_seconds':cold['roslyn_cli_seconds']}


def probe(project,dll,expected_sha):
    project=project.resolve()
    dll=dll.resolve()
    if not project.is_file() or project.suffix.lower()!='.csproj' or not dll.is_file():
        raise ValueError('Exact project and analyzer DLL required.')
    if not isinstance(expected_sha,str) or not re.fullmatch(r'[0-9a-f]{64}',expected_sha):
        raise ValueError('Trusted expected sidecar SHA-256 required.')
    before=snapshot(project,dll,expected_sha)
    env=dict(os.environ,XANYLIZER_CSHARP_CACHE='0',XANYLIZER_UPDATE_AGENTS='0',
             XANYLIZER_EXTERNAL_ORACLE_CACHE='1',XANYLIZER_EXTERNAL_ORACLE_PROBE_ONLY='1',
             XANYLIZER_EXTERNAL_ORACLE_EXPECTED_SHA256=expected_sha)
    env.pop('XANYLIZER_INDEX_PROJECT',None)
    env.pop('XANYLIZER_DEEPFULL',None)
    started=time.perf_counter()
    process=subprocess.run(['dotnet',str(dll),'index',str(project),'--external-oracle'],
                           cwd=project.parent,env=env,capture_output=True,text=True,encoding='utf-8')
    elapsed=time.perf_counter()-started
    after=snapshot(project,dll,expected_sha)
    if before!=after:
        raise ValueError('Cold verification source/reference evidence or output bytes changed during warm probe.')
    if (process.returncode or 'C#: external oracle cache hit; exact sidecar verified' not in process.stderr or
            'C#: external oracle probe only; no output publication' not in process.stderr):
        raise ValueError('Actual Roslyn warm probe did not prove a cache hit: '+(process.stdout+process.stderr)[-3000:])
    # Do not expose absolute compiler input paths or source text in this report.
    return {'Format':'ExternalOracleWarmProbe/v1','Verified':True,
            'ByteIdentical':True,'PythonIndexRebuilt':False,'ColdRoslynCliSeconds':before['cold_roslyn_cli_seconds'],
            'WarmRoslynCliSeconds':round(elapsed,3),'Speedup':round(before['cold_roslyn_cli_seconds']/elapsed,3),
            'ManifestSha256':before['manifest_sha256'],'ExternalOracleSha256':expected_sha,
            'CompilerInputKey':before['compiler_input_key'],'CacheKey':before['cache_key'],
            'TypeShards':before['type_shards'],'PositionTargets':before['position_targets'],
            'SourceCommit':before['proof']['commit'],'AnalyzerDllSha256':before['proof']['dll']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',required=True,type=Path)
    parser.add_argument('--dll',required=True,type=Path)
    parser.add_argument('--expected-sidecar-sha256',required=True)
    args=parser.parse_args()
    try:
        print(json.dumps(probe(args.project,args.dll,args.expected_sidecar_sha256),indent=2))
    except (OSError,ValueError,TypeError,KeyError,IndexError,subprocess.CalledProcessError) as err:
        parser.error(str(err))


if __name__=='__main__':
    main()
