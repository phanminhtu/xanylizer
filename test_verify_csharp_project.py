"""Safety checks for the C# project verification runner."""
from pathlib import Path
import hashlib
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest


RUNNER = Path(__file__).resolve().parent / 'tools' / 'verify-csharp-project.py'
module = runpy.run_path(str(RUNNER))
compare_compiler_inputs = module['compare_compiler_inputs']
verify_external_member_oracle = module['verify_external_member_oracle']


class VerifyCSharpProjectTests(unittest.TestCase):
    def test_external_oracle_validates_snapshot_identity_and_positions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = {'Engine':'Roslyn','AnalysisLevel':'Semantic','IsDirty':False,'CompilerErrors':[],
                        'WorkspaceDiagnostics':[],'Project':'Fixture.csproj','SourceCommit':'commit',
                        'SourceFingerprint':'source','CompilationFingerprint':'compilation','Kinds':['Invocation','Read'],
                        'CSharpOptions':{'Sources':[{'Path':'Case.cs'}]}}
            raw = json.dumps(manifest).encode()
            (root/'index.json').write_bytes(raw)
            mvid = '12345678-1234-1234-1234-123456789012'
            reference = {'FileName':'Library.dll','Sha256':'a'*64,'ModuleMvid':mvid}
            target = {'AssemblyIdentity':'Library, Version=1.0.0.0','MetadataOwner':'N.C','MetadataName':'M',
                      'Kind':'Method','Attribution':'exact_definition_reference','MetadataToken':0x06000001,
                      'ModuleMvid':mvid,'DefiningReference':reference}
            position = {'File':'Case.cs','Line':3,'Column':4,'Operation':'Invocation','TargetId':0}
            oracle = {key:manifest[key] for key in ('Project','SourceCommit','SourceFingerprint','CompilationFingerprint')}
            oracle.update(Schema=1, RoslynManifestSha256=hashlib.sha256(raw).hexdigest(), CompilerInputKey='b'*64,
                          ReferenceInputs=[{'AssemblyIdentity':target['AssemblyIdentity'],'Status':'observed_reference_file','File':reference}],
                          Targets=[target], Positions=[position])
            path = root/'external-member-oracle.json'
            def check():
                path.write_text(json.dumps(oracle))
                return verify_external_member_oracle(root)
            self.assertEqual(check()['exact_identity_targets'],1)
            self.assertEqual(check()['position_targets'],1)
            position['File'] = 'outside.cs'
            with self.assertRaisesRegex(ValueError,'outside'):
                check()
            position['File'] = 'Case.cs'
            oracle['Positions'].append(position)
            with self.assertRaisesRegex(ValueError,'Duplicate'):
                check()
            oracle['Positions'].pop()
            target['MetadataToken'] = 0x17000001
            with self.assertRaisesRegex(ValueError,'identity'):
                check()
            target['MetadataToken'] = 0x06000001
            oracle['ReferenceInputs'].clear()
            with self.assertRaisesRegex(ValueError,'identity'):
                check()
            oracle['RoslynManifestSha256'] = 'wrong'
            with self.assertRaisesRegex(ValueError,'does not match'):
                check()

    def test_external_oracle_and_cached_oracle_are_explicitly_incompatible(self):
        result = subprocess.run([sys.executable,str(RUNNER),'--dll','unused.dll','--project','unused.csproj',
                                 '--external-oracle','--oracle-cache','unused-cache'],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('not allowed with argument',result.stderr)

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
    public string Format(System.DateTime value) => value.ToString("yyyyMMdd");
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
            self.assertNotIn('external_member_oracle', summary)
            self.assertFalse((root / 'analysis-out' / 'external-member-oracle.json').exists())
            # Run the same ordinary verifier with the opt-in flag. Keep the
            # previous immutable output outside the project checkout.
            output = root / 'analysis-out'
            before = (output / 'index.json').read_bytes()
            python_before = (output / 'python-syntax' / 'index.json').read_bytes()
            shards = {p.name:p.read_bytes() for p in (output/'types').glob('*.json')}
            with tempfile.TemporaryDirectory() as preserved:
                output.rename(Path(preserved)/'analysis-out')
                run(sys.executable, str(RUNNER), '--project', str(project), '--dll',
                    str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), '--require-complete', '--external-oracle',
                    '--receiver-hints',str(output/'receiver-hints.json'))
                self.assertEqual((output/'index.json').read_bytes(),before)
                self.assertEqual((output/'python-syntax'/'index.json').read_bytes(),python_before)
                self.assertEqual({p.name:p.read_bytes() for p in (output/'types').glob('*.json')},shards)
                hints=json.loads((output/'receiver-hints.json').read_bytes())
                self.assertEqual(hints['IndexDigest'],hashlib.sha256(python_before).hexdigest())
                self.assertEqual(hints['EvidenceSha256'],hashlib.sha256((output/'msbuild-python.json').read_bytes()).hexdigest())
                self.assertIn({'Request':'System.DateTime::ToString','Count':1},hints['Suggestions'])
                compared = json.loads((output/'csharp-verification-summary.json').read_text())
                for key in ('invocations','recall','member_accesses','compiler_inputs'):
                    self.assertEqual(compared[key],summary[key])
                oracle = compared['external_member_oracle']
                self.assertTrue(oracle['verified_snapshot'])
                self.assertGreater(oracle['exact_identity_targets'],0)
                payload = json.loads((output/'external-member-oracle.json').read_text())
                self.assertTrue(any(t['MetadataOwner']=='System.DateTime' and t['MetadataName']=='ToString'
                                    for t in payload['Targets']))

    def test_receiver_hints_destination_is_new_and_outside_v2(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            project=root/'Sample.csproj'
            project.write_text('<Project />')
            with tempfile.TemporaryDirectory() as other:
                existing=Path(other)/'existing.json'
                existing.write_text('preserve')
                for bad in (existing,root/'analysis-out'/'python-syntax'/'hints.json',root/'untracked.json'):
                    result=subprocess.run([sys.executable,str(RUNNER),'--project',str(project),
                                           '--dll',str(root/'missing.dll'),'--receiver-hints',str(bad)],
                                          capture_output=True,text=True)
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn('Receiver hints must be a new .json file',result.stderr)
                self.assertEqual(existing.read_text(),'preserve')
                self.assertFalse((root/'analysis-out').exists())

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
