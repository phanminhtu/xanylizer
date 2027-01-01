"""Genuine end-to-end external FindUsage parity; opt-in SDK/oracle test."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


@unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                     'Requires genuine Roslyn oracle')
class ExternalUsageIntegrationTests(unittest.TestCase):
    def test_exact_independent_usage_and_unchanged_source_index(self):
        from python_index import evaluate_project
        from csharp_external_usage import query_group, query_usage
        from csharp_syntax_index import build_index

        for framework in ('net48', 'net9.0'):
            with self.subTest(framework=framework), tempfile.TemporaryDirectory(prefix='xany-external-usage-') as directory:
                base = Path(directory).resolve()
                lib, root = base/'Library', base/'Consumer'
                lib.mkdir()
                root.mkdir()
                (base/'global.json').write_bytes((ROOT/'global.json').read_bytes())
                sdk = f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>{framework}</TargetFramework></PropertyGroup>'
                (lib/'Library.csproj').write_text(sdk+'</Project>')
                (lib/'Api.cs').write_text('namespace ExternalDemo { public class Widget { public int Size { get; set; } public int Read() => 1; public int Read(int count) => count; public int Unused() => 0; } }')
                project = root/'Fixture.csproj'
                project.write_text(sdk+'<ItemGroup><Reference Include="Library"><HintPath>'
                                   f'../Library/bin/Release/{framework}/Library.dll'
                                   '</HintPath></Reference></ItemGroup></Project>')
                (root/'.gitignore').write_text('bin/\nobj/\nanalysis-out/\n')
                (root/'Case.cs').write_text('''class Reader {
    int Run(ExternalDemo.Widget widget) {
        int a = widget.Read(1);
        int b = widget.Read();
        int size = widget.Size;
        widget.Size = 1;
        widget.Size += 2;
        ++widget.Size;
        ExternalDemo.Widget local = widget;
        return a + b + size + local.Size;
    }
}''')
                env = dict(os.environ, XANYLIZER_CSHARP_CACHE='0', XANYLIZER_UPDATE_AGENTS='0',
                           XANYLIZER_PYTHON=sys.executable)
                dll = str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve())
                def run(cwd, *args):
                    p = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True)
                    self.assertEqual(p.returncode, 0, p.stdout+'\n'+p.stderr)
                    return p.stdout
                run(lib, 'dotnet', 'build', '-c', 'Release', '--nologo')
                run(root, 'git', 'init', '-q')
                run(root, 'git', 'add', '.')
                run(root, 'git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                    '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
                run(root, 'dotnet', 'restore', str(project), '--nologo')
                run(root, 'dotnet', dll, 'index', str(project), '--external-oracle')
                output = root/'analysis-out'
                evaluated = output/'msbuild-python.json'
                evaluated.write_text(evaluate_project(project, compiler_inputs=True, env=env), encoding='utf-8')
                manifest = build_index(project, evaluated)
                before = {p.relative_to(output).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in output.rglob('*') if p.is_file()}
                sidecar = base/'external-usage.json'
                run(root, sys.executable, str(ROOT/'xanylizer.py'), 'external-index',
                    '--project', str(project), '--msbuild-json', str(evaluated),
                    '--member', 'ExternalDemo.Widget::Read', '--member', 'ExternalDemo.Widget::Size',
                    '--member', 'ExternalDemo.Widget::Unused', '--output', str(sidecar))
                self.assertEqual(before, {p.relative_to(output).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                          for p in output.rglob('*') if p.is_file()})
                self.assertTrue(manifest.is_file())
                report = json.loads(run(root, sys.executable, str(ROOT/'tools/compare-external-member-usage.py'),
                                        str(output/'external-member-oracle.json'), str(sidecar),
                                        '--require-complete-supported'))
                self.assertEqual((report['supported_exact_expected'], report['emitted'], report['matched'],
                                  report['wrong'], report['unverified'], report['missing_supported']),
                                 (7, 7, 7, 0, 0, 0), report)
                data = json.loads(sidecar.read_bytes())
                expected_group = query_group(data, 'ExternalDemo.Widget', 'Read')
                cli_group = json.loads(run(root, sys.executable, str(ROOT/'xanylizer.py'), 'external-findusage',
                                           '--sidecar', str(sidecar), '--member', 'ExternalDemo.Widget::Read'))
                self.assertEqual(cli_group, expected_group)
                packaged_group = json.loads(run(root, 'dotnet', dll, 'external-findusage',
                                                '--sidecar', str(sidecar), '--member', 'ExternalDemo.Widget::Read'))
                self.assertEqual(packaged_group, expected_group)
                members = query_group(data, 'ExternalDemo.Widget', 'Read')['Members']
                self.assertEqual(len(members), 2)
                for member in members:
                    found = query_usage(data, member['DefiningReference']['Sha256'], member['ModuleMvid'],
                                        member['MetadataToken'], member['Kind'], member['MetadataOwner'])
                    self.assertEqual(found['Status'], 'observed_matches')
                    self.assertEqual(len(found['Positions']), 1)
                zero = query_group(data, 'ExternalDemo.Widget', 'Unused')['Members'][0]
                self.assertEqual(query_usage(data, zero['DefiningReference']['Sha256'], zero['ModuleMvid'],
                                             zero['MetadataToken'], zero['Kind'], zero['MetadataOwner'])['Status'],
                                 'cataloged_zero_observed')


if __name__ == '__main__':
    unittest.main()
