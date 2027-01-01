"""Read-only designer scan parity with harmless labelled region directives."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from csharp_designer_scan import designer_scan
from query_index import Index

CODE='''using System.Windows.Forms;
namespace Demo {
    public class ChildEditor : Control {}
    public class BaseMaster : Control {}
    public class Form : BaseMaster {
        private Panel panel;
        public Button GridDetail {get; set;}
        private void InitializeComponent() { panel = new Panel(); }
        #region Build controls
        public void BuildControl() {
            panel = new Panel();
            GridDetail = new Button();
            var label = new Label();
            var ignored = new object();
        }
        #endregion Build controls
        #region Editor factory
        public Control CreateEditor(int mode) {
            switch(mode) { case 1: return new ChildEditor(); default: return new Button(); }
        }
        #endregion Editor factory
    }
}
'''


@unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                     'Requires genuine Roslyn oracle')
class DesignerRegionOracleTests(unittest.TestCase):
    def check(self, framework_root=None):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            project=root/'Fixture.csproj'
            if framework_root:
                ref=Path(framework_root).resolve()
                project.write_text(f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net48</TargetFramework>'
                    f'<LangVersion>latest</LangVersion><AutomaticallyUseReferenceAssemblyPackages>false</AutomaticallyUseReferenceAssemblyPackages>'
                    f'<FrameworkPathOverride>{ref}</FrameworkPathOverride><TargetFrameworkRootPath>{ref.parent.parent}</TargetFrameworkRootPath>'
                    f'</PropertyGroup><ItemGroup><Reference Include="System.Windows.Forms"/></ItemGroup></Project>')
            else:
                project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>')
                (root/'Controls.cs').write_text('''namespace System.Windows.Forms {
                    public class Control {}
                    public class Panel : Control {}
                    public class Button : Control {}
                    public class Label : Control {}
                }''')
            source=root/'Form.cs'
            source.write_text(CODE,encoding='utf-8')
            (root/'.gitignore').write_text('bin/\nobj/\nanalysis-out/\nmsbuild.json\n')
            dll=Path(os.environ['XANYLIZER_TEST_DLL']).resolve()
            env=dict(os.environ,XANYLIZER_UPDATE_AGENTS='0',XANYLIZER_CSHARP_CACHE='0')
            def run(*args):
                result=subprocess.run(args,cwd=root,env=env,text=True,capture_output=True)
                self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
                return result.stdout
            run('git','init','-q')
            run('git','add','.')
            run('git','-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
            original={p.name:p.read_bytes() for p in root.glob('*.cs')}
            run('dotnet','build',str(project),'--nologo')
            run('dotnet',str(dll),str(project),'index')
            run('dotnet',str(dll),str(project),'designer')
            oracle=json.loads((root/'analysis-out/designer/index.json').read_text())
            expected=[r for r in oracle['ControlsOutsideInitializeComponent'] if r['File']=='Form.cs']
            self.assertEqual(len(expected),5,expected)
            export=root/'msbuild.json'
            export.write_text(run('dotnet','msbuild',str(project),'-nologo',
                  '-getProperty:MSBuildProjectFullPath,TargetFramework','-getItem:Compile'),encoding='utf-8')
            index=Index(root/'analysis-out/index.json')
            actual=designer_scan(project,export,index,file='Form.cs')
            self.assertEqual(actual['controls'],expected,actual)
            self.assertFalse(actual['unresolved'],actual)
            self.assertFalse(actual['issues'],actual)
            self.assertFalse(actual['writes_source'])
            cli=subprocess.run(['dotnet',str(dll),'designer-scan',str(project),'--evaluated',str(export),
                                 '--index',str(index.path),'--file','Form.cs'],cwd=root,
                               env=dict(env,XANYLIZER_PYTHON=sys.executable),text=True,capture_output=True,check=True)
            self.assertEqual(json.loads(cli.stdout)['controls'],expected)
            self.assertEqual({p.name:p.read_bytes() for p in root.glob('*.cs')},original)

    def test_regions_oracle_fixture(self):
        self.check()

    @unittest.skipUnless(os.environ.get('XANYLIZER_NET48_ROOT'),'Requires genuine .NET Framework reference assemblies')
    def test_regions_real_framework_winforms(self):
        self.check(os.environ['XANYLIZER_NET48_ROOT'])

if __name__=='__main__':
    unittest.main()
