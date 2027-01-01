import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
import subprocess
import tempfile
import unittest

from csharp_oracle_cache import canonical, digest, evidence, publish, restore, verified_manifest


class OracleCacheTests(unittest.TestCase):
    def test_identity_and_immutable_restore(self):
        with tempfile.TemporaryDirectory() as temp:
            # Match the verifier's canonical project path, including Windows 8.3 temp aliases.
            temp = Path(temp).resolve()
            root = temp / 'source'
            root.mkdir()
            project = root / 'Fixture.csproj'
            project.write_text('<Project/>')
            source = root / 'Case.cs'
            source.write_text('class C {}')
            reference = temp / 'Ref.dll'
            reference.write_bytes(b'reference')
            dll = temp / 'Analyzer.dll'
            dll.write_bytes(b'analyzer')
            (root / '.gitignore').write_text('analysis-out/\n')
            def git(*args):
                return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.PIPE).decode().strip()
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            evaluated = {'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': 'TRACE'},
                         'Items': {'Compile': [{'Identity': 'Case.cs'}],
                                   'ReferencePath': [{'Identity': str(reference)}]}}
            def identity():
                return evidence(project, dll, json.dumps(evaluated))
            key, proof, git_cache = identity()
            self.assertEqual(key, identity()[0])
            source.write_text('class Modified {}')
            with self.assertRaises(ValueError):
                identity()
            source.write_text('class C {}')
            reference.write_bytes(b'other')
            self.assertNotEqual(key, identity()[0])
            reference.write_bytes(b'reference')
            dll.write_bytes(b'other')
            self.assertNotEqual(key, identity()[0])
            dll.write_bytes(b'analyzer')
            evaluated['Properties']['DefineConstants'] = 'DEBUG'
            self.assertNotEqual(key, identity()[0])
            evaluated['Properties']['DefineConstants'] = 'TRACE'
            evaluated['Items']['ReferencePath'][0]['Aliases'] = 'alternate'
            self.assertNotEqual(key, identity()[0])
            del evaluated['Items']['ReferencePath'][0]['Aliases']
            self.assertEqual(key, identity()[0])
            git('update-index', '--assume-unchanged', 'Case.cs')
            with self.assertRaises(ValueError):
                identity()
            git('update-index', '--no-assume-unchanged', 'Case.cs')

            output = root / 'analysis-out'
            (output / 'types').mkdir(parents=True)
            shard = output / 'types' / 'C.json'
            shard.write_text('{}')
            compilation = hashlib.sha256(('R:Ref.dll:' + digest(reference).upper() +
                  '\nS:Case.cs:' + digest(source)).encode()).hexdigest()
            manifest = {'Format': 2, 'Engine': 'Roslyn', 'AnalysisLevel': 'Semantic',
                        'Project': project.name, 'SourceRoot': '..', 'SourceCommit': proof['commit'],
                        'IsDirty': False, 'CompilerErrors': [], 'WorkspaceDiagnostics': [],
                        'CSharpOptions': {'UnmappedTrees': 0, 'PreprocessorSymbols': ['TRACE'],
                                          'Sources': [{'Path': 'Case.cs', 'TextSha256': digest(source)}]},
                        'CompilationFingerprint': compilation, 'SourceFingerprint': 'source',
                        'Types': [['C', 'types/C.json', None, [], None, digest(shard)]]}
            (output / 'index.json').write_bytes(canonical(manifest))
            git_cache.parent.mkdir(parents=True)
            git_cache.write_bytes(canonical({'Key': 'test', 'SourceFingerprint': 'source',
                                             'ManifestHash': digest(output / 'index.json')}))
            cache = temp / 'cache'
            self.assertTrue(publish(cache, key, proof, project, output, git_cache))
            self.assertFalse(publish(cache, key, proof, project, output, git_cache))
            output.rename(temp / 'cold')
            self.assertTrue(restore(cache, key, proof, project, output, git_cache))
            self.assertEqual(digest(output / 'index.json'), digest(temp / 'cold' / 'index.json'))
            output.rename(temp / 'warm')
            (cache / key / 'types' / 'C.json').write_text('tampered')
            self.assertFalse(restore(cache, key, proof, project, output, git_cache))
            self.assertFalse(output.exists())
            # A new exact source commit cannot select the previous oracle.
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '--allow-empty', '-qm', 'new commit')
            self.assertNotEqual(key, identity()[0])

    def test_external_bundle_seals_exact_sidecar_and_compiler_reference_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory).resolve()
            root=base/'source';root.mkdir()
            project=root/'Fixture.csproj';project.write_text('<Project/>')
            source=root/'Case.cs';source.write_text('class C {}')
            (root/'.gitignore').write_text('analysis-out/\n')
            ref=base/'Ref.dll';ref.write_bytes(b'reference')
            dll=base/'Analyzer.dll';dll.write_bytes(b'analyzer')
            def git(*args):
                subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)
            git('init','-q');git('add','.')
            git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture')
            evaluated=json.dumps({'Properties':{'MSBuildProjectFullPath':str(project),'DefineConstants':'TRACE'},
                 'Items':{'Compile':[{'Identity':'Case.cs'}],
                          'ReferencePath':[{'Identity':str(ref),'Aliases':'global','EmbedInteropTypes':'false'}]}})
            normal=evidence(project,dll,evaluated)
            key,proof,git_cache=evidence(project,dll,evaluated,external=True)
            self.assertNotEqual(normal[0],key)
            self.assertNotEqual(normal[2],git_cache)
            output=root/'analysis-out';(output/'types').mkdir(parents=True)
            shard=output/'types/C.json';shard.write_text('{}')
            compilation=hashlib.sha256(('R:Ref.dll:'+digest(ref).upper()+'\nS:Case.cs:'+digest(source)).encode()).hexdigest()
            manifest={'Format':2,'Engine':'Roslyn','AnalysisLevel':'Semantic','Project':project.name,'SourceRoot':'..',
                      'SourceCommit':proof['commit'],'IsDirty':False,'CompilerErrors':[],'WorkspaceDiagnostics':[],
                      'CSharpOptions':{'UnmappedTrees':0,'PreprocessorSymbols':['TRACE'],
                                       'Sources':[{'Path':'Case.cs','TextSha256':digest(source)}]},
                      'CompilationFingerprint':compilation,'SourceFingerprint':'source','Kinds':['Read'],
                      'Types':[['C','types/C.json',None,[],None,digest(shard)]]}
            (output/'index.json').write_bytes(canonical(manifest))
            manifest_hash=digest(output/'index.json')
            compiler_key='a'*64
            git_cache.parent.mkdir(parents=True)
            git_cache.write_bytes(canonical({'Key':compiler_key,'SourceFingerprint':'source','ManifestHash':manifest_hash}))
            oracle={'Schema':1,'RoslynManifestSha256':manifest_hash,'CompilerInputKey':compiler_key,
                    **{k:manifest[k] for k in ('Project','SourceCommit','SourceFingerprint','CompilationFingerprint')},
                    'ReferenceInputs':[{'AssemblyIdentity':'Ref','Status':'observed_reference_file',
                    'File':{'FileName':'Ref.dll','Sha256':digest(ref),'ModuleMvid':'12345678-1234-1234-1234-123456789abc',
                           'Aliases':['global'],'EmbedInteropTypes':False,'Kind':'Assembly'}}],
                    'Targets':[],'Positions':[]}
            sidecar=output/'external-member-oracle.json';sidecar.write_bytes(canonical(oracle))
            external_sha=digest(sidecar)
            cache=base/'cache'
            self.assertTrue(publish(cache,key,proof,project,output,git_cache))
            self.assertFalse(publish(cache,key,proof,project,output,git_cache))
            output.rename(base/'cold')
            self.assertEqual(restore(cache,key,proof,project,output,git_cache),external_sha)
            self.assertEqual(digest(output/'external-member-oracle.json'),external_sha)
            output.rename(base/'warm')
            entry=cache/key
            seal=json.loads((entry/'seal.json').read_bytes())
            for mutation in ('bytes','key','alias','extra'):
                original=canonical(oracle)
                changed=json.loads(original)
                new_seal=dict(seal)
                if mutation=='bytes':
                    (entry/'external-member-oracle.json').write_bytes(original+b' ')
                elif mutation=='key':
                    changed['CompilerInputKey']='b'*64
                elif mutation=='alias':
                    changed['ReferenceInputs'][0]['File']['Aliases']=['different']
                else:
                    (entry/'foreign.txt').write_text('unexpected')
                if mutation in ('key','alias'):
                    (entry/'external-member-oracle.json').write_bytes(canonical(changed))
                    new_seal['external_oracle']=digest(entry/'external-member-oracle.json')
                    (entry/'seal.json').write_bytes(canonical(new_seal))
                with self.subTest(mutation=mutation):
                    self.assertFalse(restore(cache,key,proof,project,output,git_cache))
                    self.assertFalse(output.exists())
                (entry/'external-member-oracle.json').write_bytes(original)
                (entry/'seal.json').write_bytes(canonical(seal))
                if mutation=='extra':(entry/'foreign.txt').unlink()

    @unittest.skipUnless(os.environ.get('XANYLIZER_TEST_DLL'),'Requires built Xanylizer DLL and .NET SDK')
    def test_genuine_external_cache_warm_and_actual_compiler_key_guard(self):
        tool=Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(prefix='xany-external-cache-') as directory:
            base=Path(directory).resolve()
            root=base/'source';root.mkdir()
            project=root/'Fixture.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>')
            (root/'Case.cs').write_text('class C { int Read(string text) => text.Length; }')
            (root/'global.json').write_bytes((tool/'global.json').read_bytes())
            (root/'.gitignore').write_text('bin/\nobj/\nanalysis-out/\n')
            cache=base/'oracle';output=root/'analysis-out'
            def run(*args):
                result=subprocess.run(args,cwd=root,capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
                return result.stdout
            run('git','init','-q');run('git','add','.')
            run('git','-c','user.name=Test','-c','user.email=test@example.invalid','-c','commit.gpgsign=false','commit','-qm','fixture')
            run('dotnet','restore',str(project),'--nologo')
            def verify():
                log=run(sys.executable,str(tool/'tools/verify-csharp-project.py'),'--project',str(project),
                        '--dll',str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()),
                        '--external-oracle-cache',str(cache),'--require-complete')
                summary=json.loads((output/'csharp-verification-summary.json').read_bytes())
                artifacts=((output/'index.json').read_bytes(),(output/'external-member-oracle.json').read_bytes(),
                           {p.name:p.read_bytes() for p in (output/'types').glob('*.json')})
                shutil.rmtree(output)
                return summary,artifacts,log
            cold,baseline,_=verify()
            self.assertEqual(cold['roslyn_oracle_cache'],'full')
            self.assertGreater(cold['external_member_oracle']['position_targets'],0)
            warm,artifacts,log=verify()
            self.assertEqual(warm['roslyn_oracle_cache'],'reused',log)
            self.assertEqual(baseline,artifacts)
            entry=next(p for p in cache.iterdir() if p.is_dir())
            for name,field in (('external-member-oracle.json','CompilerInputKey'),('csharp-cache.json','Key')):
                file=entry/name
                payload=json.loads(file.read_bytes());payload[field]='0'*64
                file.write_bytes(canonical(payload))
            file=entry/'seal.json';seal=json.loads(file.read_bytes())
            seal['external_oracle']=digest(entry/'external-member-oracle.json')
            seal['cache']=digest(entry/'csharp-cache.json')
            file.write_bytes(canonical(seal))
            stale,artifacts,log=verify()
            self.assertIn('Verified local oracle restored',log)
            self.assertEqual(stale['roslyn_oracle_cache'],'full')
            self.assertEqual(baseline,artifacts)


if __name__ == '__main__':
    unittest.main()
