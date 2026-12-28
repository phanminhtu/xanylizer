"""Compare Python candidates with a freshly generated Roslyn index."""
import importlib.util
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

from csharp_method_candidates import method_candidates
from csharp_named_preview import apply_insertions, named_preview
from csharp_parameter_refs import parameter_refs
from csharp_type_uses import type_uses
from query_index import Index

compare_methods = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-methods.py'))['compare_methods']
compare_bases = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-bases.py'))['compare_bases']
compare_parameters = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-parameters.py'))['compare_parameters']


@unittest.skipUnless(shutil.which('dotnet') and shutil.which('git') and os.environ.get('XANYLIZER_TEST_DLL') and
                     importlib.util.find_spec('tree_sitter') and importlib.util.find_spec('tree_sitter_c_sharp'),
                     'Requires .NET, Git, Tree-sitter and XANYLIZER_TEST_DLL')
class RoslynPythonBridgeTests(unittest.TestCase):
    def test_overloaded_methods_and_bases_against_roslyn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'Fixture.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                               '<TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>', encoding='utf-8')
            (root / 'global.json').write_bytes(Path(__file__).with_name('global.json').read_bytes())
            (root / '.gitignore').write_text('bin/\nobj/\nanalysis-out/\n', encoding='utf-8')
            (root / 'A.cs').write_text('''namespace N;
public interface IThing {}
public class Base {}
public partial class A : Base, IThing {
    public void F(int x) {}
    public void F(string x) {}
    public void F<T>(T x) {}
    public void H(int number) {}
    public void H(string text) {}
    public void Run(int n, string s) { this.F(1); this.F("x"); this.F<int>(1);
        this.H(1); this.H("x"); this.H(n); this.H(s); }
    public int Echo(int value) { int copy = value; value = value + 1; return copy + value; }
}''', encoding='utf-8')
            (root / 'B.cs').write_text('namespace N; public partial class A { public void G() {} }', encoding='utf-8')

            def run(args):
                return subprocess.run(args, cwd=root, check=True, capture_output=True, text=True).stdout

            run(['git', 'init', '-q'])
            run(['git', 'add', '.'])
            run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture'])
            run(['dotnet', 'restore', str(project), '--nologo'])
            run(['dotnet', str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), 'index', str(project)])
            export = root / 'msbuild.json'
            export.write_text(run(['dotnet', 'msbuild', str(project), '-nologo',
                                   '-getProperty:MSBuildProjectFullPath,TargetFramework',
                                   '-getItem:Compile']), encoding='utf-8')
            index = Index(root / 'analysis-out/index.json')
            methods = method_candidates(project, export)
            result = compare_methods(methods, index, 'N.A')
            self.assertEqual(result['counts'], {'selected_in_candidates': 7}, result)
            self.assertEqual(result['identity_hints'], {'matched': 4}, result)
            self.assertEqual([len(c['candidates']) for c in methods['calls']], [3, 3, 1, 2, 2, 2, 2])
            bases = compare_bases(type_uses(project, export, include_types=True), index.data, 'N.A')
            self.assertEqual(bases['missing'], [], bases)
            self.assertEqual(bases['extra'], [], bases)
            self.assertEqual(bases['uncertain'], [], bases)
            self.assertFalse(bases['preprocessor_present'], bases)
            self.assertEqual(bases['issues'], [], bases)
            parameters = compare_parameters(parameter_refs(project, export), index, 'N.A')
            self.assertEqual(parameters['counts'], {'matched': 6}, parameters)

            source = root / 'A.cs'
            original = source.read_bytes()
            preview = named_preview(project, export, source)
            self.assertEqual(len(preview['edits']), 4, preview)
            proposed = apply_insertions(original, preview['edits'], 'utf-8').decode('utf-8')
            self.assertEqual(source.read_bytes(), original)
            command = ['dotnet', str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), 'replace',
                       '--project', str(project), '--file', str(source), '--named-arguments', 'add']
            output = run(command + ['--preview'])
            run(command + ['--apply', output.split('--apply ')[-1].strip()])
            roslyn = source.read_text(encoding='utf-8')
            for call in ('this.H(number: 1)', 'this.H(text: "x")',
                         'this.H(number: n)', 'this.H(text: s)'):
                self.assertIn(call, proposed)
                self.assertIn(call, roslyn)
            source.write_bytes(proposed.encode('utf-8'))
            run(['dotnet', 'build', str(project), '--no-restore', '--nologo'])
