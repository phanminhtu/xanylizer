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
from csharp_designer_inventory import python_designer_inventory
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
            from python_index import evaluate_project
            export=root/'msbuild.json'
            export.write_text(evaluate_project(project,compiler_inputs=True,env=env),encoding='utf-8')
            actual_python=python_designer_inventory(project,export,'Form.cs')
            self.assertFalse((root/'analysis-out').exists())
            self.assertFalse(actual_python['writes_source'])
            self.assertTrue(actual_python['compiler_validation_required'])
            self.assertFalse(actual_python['unresolved'],actual_python)
            self.assertFalse(actual_python['issues'])
            if framework_root:
                # Synthetic reference-metadata variation on genuine NET48
                # inputs: an embedded unrelated reference stays in the
                # manifest, while embedding the defining Control assembly
                # must block every positive control ancestry.
                original_export=json.loads(export.read_text())
                refs=original_export['Items']['ReferencePath']
                unrelated=next(r for r in refs if Path(r.get('FullPath') or r['Identity']).name.lower()=='system.dll')
                unrelated['EmbedInteropTypes']='true'
                export.write_text(json.dumps(original_export),encoding='utf-8')
                embedded_unrelated=python_designer_inventory(project,export,'Form.cs')
                self.assertEqual(embedded_unrelated['controls'],actual_python['controls'])
                self.assertEqual(embedded_unrelated['input_manifest']['references'],actual_python['input_manifest']['references'])
                forms=next(r for r in refs if Path(r.get('FullPath') or r['Identity']).name.lower()=='system.windows.forms.dll')
                forms['EmbedInteropTypes']='true'
                export.write_text(json.dumps(original_export),encoding='utf-8')
                embedded_control=python_designer_inventory(project,export,'Form.cs')
                self.assertFalse(embedded_control['controls'],embedded_control)
                self.assertTrue(embedded_control['unresolved'],embedded_control)
                export.write_text(evaluate_project(project,compiler_inputs=True,env=env),encoding='utf-8')
            run('dotnet',str(dll),str(project),'index')
            run('dotnet',str(dll),str(project),'designer')
            oracle=json.loads((root/'analysis-out/designer/index.json').read_text())
            expected=[r for r in oracle['ControlsOutsideInitializeComponent'] if r['File']=='Form.cs']
            self.assertEqual(len(expected),5,expected)
            self.assertEqual(actual_python['controls'],expected,actual_python)
            cli_python=subprocess.run(['dotnet',str(dll),'designer-scan',str(project),'--evaluated',str(export),
                                        '--python-ancestry','--file','Form.cs'],cwd=root,
                                        env=dict(env,XANYLIZER_PYTHON=sys.executable),text=True,capture_output=True,check=True)
            self.assertEqual(json.loads(cli_python.stdout)['controls'],expected)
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

    def test_python_inventory_guard_target_typed_shadow_and_missing_inputs(self):
        from python_index import evaluate_project
        code = """namespace System.Windows.Forms {
          public class Control {}
          public class Panel : Control {}
        }
        namespace Demo {
          public class Panel {}
          public class Generic<T> : System.Windows.Forms.Control {}
          public class Form : System.Windows.Forms.Control {
            private System.Windows.Forms.Panel field;
            public void Build() {
              var real = new System.Windows.Forms.Panel();
              var shadow = new Panel();
              System.Windows.Forms.Panel targetTyped = new();
              var generic = new Generic<int>();
              System.Windows.Forms.Panel field = new System.Windows.Forms.Panel();
              field = new System.Windows.Forms.Panel();
              this.field = new System.Windows.Forms.Panel();
            }
            public void Other() {
              System.Action<System.Windows.Forms.Panel> nested = field => { field = new System.Windows.Forms.Panel(); };
            }
          }
        }"""
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            project=root/'Fixture.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>')
            source=root/'Form.cs'
            source.write_text(code)
            (root/'.gitignore').write_text('bin/\nobj/\nmsbuild.json\n')
            def git(*args):
                subprocess.run(['git',*args],cwd=root,check=True,capture_output=True)
            git('init','-q')
            git('add','.')
            git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
            subprocess.run(['dotnet','restore',str(project)],cwd=root,check=True,capture_output=True)
            export=root/'msbuild.json'
            export.write_text(evaluate_project(project,compiler_inputs=True),encoding='utf-8')
            actual=python_designer_inventory(project,export,'Form.cs')
            self.assertEqual(len(actual['controls']),5,actual)
            self.assertEqual([r['Target'] for r in actual['controls']],['real','field','field','this.field','field'])
            self.assertEqual([r['Review'] for r in actual['controls'][-3:]],
                             ['Review creation and ownership','Review with designer-move','Review creation and ownership'])
            self.assertEqual({r['reason'] for r in actual['unresolved']},
                             {'target_typed_creation_unsupported','creation_type_unknown'})
            self.assertTrue(actual['input_manifest']['references'])
            self.assertFalse((root/'analysis-out').exists())
            self.assertEqual(source.read_text(),code)
            original=json.loads(export.read_text())
            missing=json.loads(export.read_text())
            del missing['Items']['ReferencePath']
            export.write_text(json.dumps(missing))
            with self.assertRaisesRegex(ValueError,'compiler ReferencePath'):
                python_designer_inventory(project,export,'Form.cs')
            export.write_text(json.dumps(original))
            source.write_text(code+'\n// changed after tracked input')
            with self.assertRaisesRegex(ValueError,'Source differs from the indexed Git tree'):
                python_designer_inventory(project,export,'Form.cs')

    def test_regions_oracle_fixture(self):
        self.check()

    @unittest.skipUnless(os.environ.get('XANYLIZER_NET48_ROOT'),'Requires genuine .NET Framework reference assemblies')
    def test_regions_real_framework_winforms(self):
        self.check(os.environ['XANYLIZER_NET48_ROOT'])

if __name__=='__main__':
    unittest.main()
