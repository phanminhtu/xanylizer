"""Integration tests. Build Xanylizer first and set XANYLIZER_DLL if needed."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from csharp_designer_scan import designer_scan
from query_index import Index

DLL = Path(os.environ.get("XANYLIZER_DLL") or os.environ.get("XANYLIZER_TEST_DLL") or
           Path(__file__).parent / "bin/Debug/net9.0/Xanylizer.dll").resolve()


@unittest.skipUnless(shutil.which("dotnet") and DLL.is_file(), "Requires .NET SDK and built Xanylizer")
class DesignerControlsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / "Demo.csproj"
        self.project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>', encoding="utf-8")
        (self.root / "Controls.cs").write_text("""
namespace System.Windows.Forms
{
    public class Control
    {
        public string Text { get; set; }
        public ControlCollection Controls { get; } = new ControlCollection();
        public class ControlCollection
        {
            public void Add(Control control) { }
        }
    }
    public class Button : Control { }
}
""", encoding="utf-8")
        self.code = self.root / "Form.cs"
        self.code.write_text("""using System.Windows.Forms;
namespace Demo
{
    public partial class Form : Control
    {
        private Button button;
        public Form()
        {
            InitializeComponent();
            button = new Button();
            button.Text = "Save";
            Controls.Add(button);
        }
    }
}
""", encoding="utf-8")
        self.designer = self.root / "Form.Designer.cs"
        self.designer.write_text("""namespace Demo
{
    public partial class Form
    {
        private void InitializeComponent()
        {
        }
    }
}
""", encoding="utf-8")
        (self.root / ".gitignore").write_text("bin/\nobj/\nanalysis-out/\n", encoding="utf-8")
        self.run_command("git", "init", "-q")
        self.run_command("git", "add", ".")
        self.run_command("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                         "commit", "-qm", "Fixture")
        self.run_command("dotnet", "build", str(self.project))

    def run_command(self, *args, success=True):
        result = subprocess.run(args, cwd=self.root, text=True, capture_output=True)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result.stdout

    def analyzer(self, *args, success=True):
        return self.run_command("dotnet", str(DLL), str(self.project), *args, success=success)

    def report(self):
        self.analyzer("designer")
        return json.loads((self.root / "analysis-out/designer/index.json").read_text(encoding="utf-8"))

    def test_scan_preview_apply(self):
        found = self.report()["ControlsOutsideInitializeComponent"]
        self.assertEqual([(c["Target"], c["Type"]) for c in found], [("button", "System.Windows.Forms.Button")])
        self.analyzer("index")
        export = self.root / "analysis-out/msbuild.json"
        export.write_text(self.run_command("dotnet", "msbuild", str(self.project), "-nologo",
                                           "-getProperty:MSBuildProjectFullPath,TargetFramework",
                                           "-getItem:Compile"), encoding="utf-8")
        scan = designer_scan(self.project, export, Index(self.root / "analysis-out/index.json"))
        self.assertEqual(scan["controls"], found, scan)
        original = self.code.read_bytes(), self.designer.read_bytes()
        preview = json.loads(self.analyzer("designer-move", "Demo.Form"))
        self.assertEqual(original, (self.code.read_bytes(), self.designer.read_bytes()))
        self.analyzer("designer-move", "Demo.Form", "--apply", "invalid", success=False)
        self.assertEqual(original, (self.code.read_bytes(), self.designer.read_bytes()))
        self.analyzer("designer-move", "Demo.Form", "--apply", preview["SHA256"])
        self.assertIn("this.button = new global::System.Windows.Forms.Button();", self.designer.read_text(encoding="utf-8"))
        self.assertNotIn("new Button()", self.code.read_text(encoding="utf-8"))
        self.run_command("dotnet", "build", str(self.project))
        self.assertEqual(self.report()["ControlsOutsideInitializeComponent"], [])

    def test_dynamic_local_is_reported_and_move_is_rejected(self):
        source = self.code.read_text(encoding="utf-8")
        source = source.replace("        public Form()", """        private void CreateOptions()
        {
            Button local = new() { Text = "Dynamic" };
            Controls.Add(local);
        }
        public Form()""")
        source = source.replace("            Controls.Add(button);", "            Controls.Add(button);\n            CreateOptions();")
        self.code.write_text(source, encoding="utf-8")
        found = self.report()["ControlsOutsideInitializeComponent"]
        self.assertEqual({c["Target"] for c in found}, {"button", "local"})
        self.analyzer("designer-move", "Demo.Form", success=False)

    def test_external_control_hierarchy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            library, app = root / "lib", root / "app"
            library.mkdir()
            app.mkdir()

            def run(cwd, *args):
                result = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result.stdout

            (library / "Controls.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                '<TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>', encoding="utf-8")
            (library / "Controls.cs").write_text('namespace System.Windows.Forms; '
                'public class Control {} public class Button : Control {}', encoding="utf-8")
            run(library, "dotnet", "build", "Controls.csproj")
            project = app / "App.csproj"
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                '<TargetFramework>net9.0</TargetFramework></PropertyGroup><ItemGroup>'
                '<Reference Include="Controls"><HintPath>../lib/bin/Debug/net9.0/Controls.dll</HintPath>'
                '</Reference></ItemGroup></Project>', encoding="utf-8")
            (app / "Form.cs").write_text('''using System.Windows.Forms;
namespace Demo;
public class Form : Control {
    private Button button;
    public Form() { button = new Button(); }
}
''', encoding="utf-8")
            (app / ".gitignore").write_text("bin/\nobj/\nanalysis-out/\n", encoding="utf-8")
            run(app, "git", "init", "-q")
            run(app, "git", "add", ".")
            run(app, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "commit", "-qm", "Fixture")
            run(app, "dotnet", "restore", str(project))
            run(app, "dotnet", str(DLL), str(project), "index")
            run(app, "dotnet", str(DLL), str(project), "designer")
            report = json.loads((app / "analysis-out/designer/index.json").read_text(encoding="utf-8"))
            export = app / "analysis-out/msbuild.json"
            export.write_text(run(app, "dotnet", "msbuild", str(project), "-nologo",
                "-getProperty:MSBuildProjectFullPath,TargetFramework", "-getItem:Compile"), encoding="utf-8")
            index = Index(app / "analysis-out/index.json")
            self.assertEqual(index.data["TypeBases"]["System.Windows.Forms.Button"], "System.Windows.Forms.Control")
            scan = designer_scan(project, export, index)
            self.assertEqual(scan["controls"], report["ControlsOutsideInitializeComponent"], scan)
            self.assertEqual(len(scan["controls"]), 1)
            index.data["TypeBases"] = None
            self.assertEqual(designer_scan(project, export, index)["unresolved"][0]["reason"],
                             "creation_hierarchy_unknown")


if __name__ == "__main__":
    unittest.main()
