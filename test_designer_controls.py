"""Integration tests. Build Xanylizer first and set XANYLIZER_DLL if needed."""
import json
import base64
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from csharp_designer_scan import designer_scan
from csharp_designer_move import plan_move, validate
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
        python_command = [sys.executable, str(Path(__file__).with_name("xanylizer.py")), "designer-move-python",
                          str(self.project), "--evaluated", str(export), "--index",
                          str(self.root / "analysis-out/index.json"), "--form", "Demo.Form",
                          "--validator-dll", str(DLL)]
        python_preview = json.loads(self.run_command(*python_command))
        self.assertTrue(python_preview["Preview"])
        self.assertEqual(original, (self.code.read_bytes(), self.designer.read_bytes()))
        self.run_command(*python_command, "--apply", "invalid", success=False)
        self.assertEqual(original, (self.code.read_bytes(), self.designer.read_bytes()))
        invalid_plan = self.root / "analysis-out/invalid-plan.json"
        invalid_plan.write_text(json.dumps({"CompilationFingerprint": Index(
            self.root / "analysis-out/index.json").data["CompilationFingerprint"], "Files": [
            {"Path": path.name, "Before": hashlib.sha256(raw).hexdigest(),
             "After": base64.b64encode(raw + b"\\ninvalid syntax here").decode("ascii")}
            for path, raw in zip((self.code, self.designer), original)
        ]}), encoding="utf-8")
        invalid = subprocess.run(["dotnet", str(DLL), str(self.project), "designer-validate", "--plan", str(invalid_plan)],
                                 cwd=self.root, text=True, capture_output=True)
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("Move does not compile", invalid.stderr)
        self.assertEqual(original, (self.code.read_bytes(), self.designer.read_bytes()))
        preview = json.loads(self.analyzer("designer-move", "Demo.Form"))
        self.assertEqual(original, (self.code.read_bytes(), self.designer.read_bytes()))
        self.analyzer("designer-move", "Demo.Form", "--apply", "invalid", success=False)
        self.assertEqual(original, (self.code.read_bytes(), self.designer.read_bytes()))
        self.analyzer("designer-move", "Demo.Form", "--apply", preview["SHA256"])
        roslyn_result = self.code.read_bytes(), self.designer.read_bytes()
        self.assertIn("this.button = new global::System.Windows.Forms.Button();", self.designer.read_text(encoding="utf-8"))
        self.assertNotIn("new Button()", self.code.read_text(encoding="utf-8"))
        self.run_command("dotnet", "build", str(self.project))
        self.assertEqual(self.report()["ControlsOutsideInitializeComponent"], [])
        self.code.write_bytes(original[0])
        self.designer.write_bytes(original[1])
        applied = json.loads(self.run_command(*python_command, "--apply", python_preview["SHA256"]))
        self.assertFalse(applied["Preview"])
        self.assertEqual(roslyn_result, (self.code.read_bytes(), self.designer.read_bytes()))
        self.run_command("dotnet", "build", str(self.project))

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
                'public class Control { public string Text { get; set; } '
                'public Collection Controls { get; } = new Collection(); } '
                'public class Collection { public void Add(Control c) {} } '
                'public class Button : Control {}', encoding="utf-8")
            run(library, "dotnet", "build", "Controls.csproj")
            project = app / "App.csproj"
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                '<TargetFramework>net9.0</TargetFramework></PropertyGroup><ItemGroup>'
                '<Reference Include="Controls"><HintPath>../lib/bin/Debug/net9.0/Controls.dll</HintPath>'
                '</Reference></ItemGroup></Project>', encoding="utf-8")
            (app / "Form.cs").write_text('''using System.Windows.Forms;
namespace Demo;
public partial class Form : Control {
    private Button button;
    public Form() {
        InitializeComponent();
        button = new Button();
        button.Text = "Save";
        Controls.Add(button);
    }
}
''', encoding="utf-8")
            (app / "Form.Designer.cs").write_text('''namespace Demo;
public partial class Form
{
    private void InitializeComponent()
    {
    }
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
            index = Index(app / "analysis-out/index.json")
            files, statements = plan_move(project, export, index, "Demo.Form")
            self.assertEqual(len(statements), 3)
            validate(project, files, DLL, index.data["CompilationFingerprint"])
            command = ["dotnet", str(DLL), "designer-move-python", str(project), "--evaluated", str(export),
                       "--index", str(app / "analysis-out/index.json"), "--form", "Demo.Form"]
            preview = json.loads(run(app, *command))
            self.assertTrue(preview["Preview"])
            run(app, *command, "--apply", preview["SHA256"])
            run(app, "dotnet", "build", str(project))


if __name__ == "__main__":
    unittest.main()
