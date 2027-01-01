import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from csharp_oracle_cache import canonical, digest, evidence, publish, restore, verified_manifest


class OracleCacheTests(unittest.TestCase):
    def test_identity_and_immutable_restore(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'source'
            root.mkdir()
            project = root / 'Fixture.csproj'
            project.write_text('<Project/>')
            source = root / 'Case.cs'
            source.write_text('class C {}')
            reference = Path(temp) / 'Ref.dll'
            reference.write_bytes(b'reference')
            dll = Path(temp) / 'Analyzer.dll'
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
            cache = Path(temp) / 'cache'
            self.assertTrue(publish(cache, key, proof, project, output, git_cache))
            self.assertFalse(publish(cache, key, proof, project, output, git_cache))
            output.rename(Path(temp) / 'cold')
            self.assertTrue(restore(cache, key, proof, project, output, git_cache))
            self.assertEqual(digest(output / 'index.json'), digest(Path(temp) / 'cold' / 'index.json'))
            output.rename(Path(temp) / 'warm')
            (cache / key / 'types' / 'C.json').write_text('tampered')
            self.assertFalse(restore(cache, key, proof, project, output, git_cache))
            self.assertFalse(output.exists())
            # A new exact source commit cannot select the previous oracle.
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '--allow-empty', '-qm', 'new commit')
            self.assertNotEqual(key, identity()[0])


if __name__ == '__main__':
    unittest.main()
