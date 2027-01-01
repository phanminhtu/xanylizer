"""Genuine combined constructor, static, nominal and inherited external identity gate."""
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
class ExpandedExternalUsageIntegrationTests(unittest.TestCase):
    def test_independent_combined_exact_external_groups(self):
        from python_index import evaluate_project
        from csharp_syntax_index import build_index
        for target in ('net48','net9.0'):
            with self.subTest(target=target), tempfile.TemporaryDirectory(prefix='xany-expanded-') as d:
                base=Path(d).resolve()
                lib,root=base/'Library',base/'Consumer'
                lib.mkdir();root.mkdir()
                (base/'global.json').write_bytes((ROOT/'global.json').read_bytes())
                sdk=f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>{target}</TargetFramework></PropertyGroup>'
                (lib/'Library.csproj').write_text(sdk+'</Project>')
                (lib/'Api.cs').write_text('''namespace ExternalDemo {
                    public class Coordinate {
                        public Coordinate(int value) {}
                        public Coordinate(Coordinate other) {}
                        public static Coordinate Make(int value) => new Coordinate(value);
                        public static Coordinate Make(Coordinate other) => other;
                    }
                    public class Widget { public string Name { get; set; } public Coordinate Location { get; set; } }
                    public class Derived : Widget {}
                }''')
                project=root/'Fixture.csproj'
                project.write_text(sdk+f'<ItemGroup><Reference Include="Library"><HintPath>../Library/bin/Release/{target}/Library.dll</HintPath></Reference></ItemGroup></Project>')
                (root/'.gitignore').write_text('bin/\nobj/\nanalysis-out/\n')
                (root/'Case.cs').write_text('''class Reader : ExternalDemo.Widget {
                    void Run(ExternalDemo.Widget widget, ExternalDemo.Derived derived) {
                        this.Name = "a";
                        base.Name = "b";
                        derived.Name = "c";
                        widget.Location = new global::ExternalDemo.Coordinate(1);
                        var old = widget.Location;
                        var point = global::ExternalDemo.Coordinate.Make(2);
                    }
                }''')
                env=dict(os.environ,XANYLIZER_CSHARP_CACHE='0',XANYLIZER_UPDATE_AGENTS='0',XANYLIZER_PYTHON=sys.executable)
                dll=str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve())
                def run(cwd,*args):
                    p=subprocess.run(args,cwd=cwd,env=env,capture_output=True,text=True)
                    self.assertEqual(p.returncode,0,p.stdout+'\n'+p.stderr)
                    return p.stdout
                run(lib,'dotnet','build','-c','Release','--nologo')
                run(root,'git','init','-q')
                run(root,'git','add','.')
                run(root,'git','-c','user.name=Test','-c','user.email=test@example.invalid','-c','commit.gpgsign=false','commit','-qm','fixture')
                run(root,'dotnet','restore',str(project),'--nologo')
                run(root,'dotnet',dll,'index',str(project),'--external-oracle')
                out=root/'analysis-out'
                evaluated=out/'msbuild-python.json'
                evaluated.write_text(evaluate_project(project,compiler_inputs=True,env=env),encoding='utf-8')
                build_index(project,evaluated)
                def hashes():return {p.relative_to(out).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
                before=hashes()
                sidecar=base/'external.json'
                run(root,sys.executable,str(ROOT/'xanylizer.py'),'external-index',
                    '--project',str(project),'--msbuild-json',str(evaluated),
                    '--resolve-forwarders','--nominal-properties','--inherit-property','Name',
                    '--member','ExternalDemo.Widget::Name','--member','ExternalDemo.Widget::Location',
                    '--member','ExternalDemo.Coordinate::.ctor','--member','ExternalDemo.Coordinate::Make',
                    '--output',str(sidecar))
                self.assertEqual(hashes(),before)
                c=json.loads(run(root,sys.executable,str(ROOT/'tools/compare-external-member-usage.py'),
                                 str(out/'external-member-oracle.json'),str(sidecar),'--require-complete-supported'))
                self.assertEqual((c['supported_exact_expected'],c['emitted'],c['matched'],c['wrong'],c['unverified'],c['missing_supported']),
                                 (7,7,7,0,0,0),c)

if __name__=='__main__':
    unittest.main()
