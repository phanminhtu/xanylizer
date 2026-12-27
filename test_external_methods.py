import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(shutil.which("dotnet") and shutil.which("git"), "Requires .NET SDK and Git")
class ExternalMethodIndexTests(unittest.TestCase):
    def test_external_methods_are_searchable(self):
        tool = Path(__file__).resolve().with_name("StarAnalyzer.csproj")
        query = tool.with_name("query_index.py")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def run(*args):
                return subprocess.run(args, cwd=root, check=True, capture_output=True,
                                      text=True, encoding="utf-8").stdout

            (root / "Sample.csproj").write_text(
                '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                '<TargetFramework>net9.0</TargetFramework>'
                '</PropertyGroup></Project>', encoding="utf-8")
            (root / "Sample.cs").write_text(
                'using System;\n'
                'using VB = Microsoft.VisualBasic.Information;\n'
                'class Sample {\n'
                '    static bool Check(object value) => VB.IsNothing(value);\n'
                '    static int Abs(int value) => Math.Abs(value);\n'
                '    static bool Run(object value) => Check(value) || Microsoft.VisualBasic.Information.IsNothing(value);\n'
                '}\n', encoding="utf-8")
            (root / ".gitignore").write_text("bin/\nobj/\nanalysis-out/\n", encoding="utf-8")
            run("git", "init")
            run("git", "add", ".")
            run("git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "Fixture")
            run("dotnet", "restore", "Sample.csproj", "--nologo")
            run("dotnet", "run", "--project", str(tool), "--", str(root / "Sample.csproj"), "index")
            index = root / "analysis-out" / "index.json"

            def lookup(name):
                return json.loads(run(sys.executable, str(query), "lookup", name, "--kind", "Method",
                                      "--detail", "--path", str(index)))

            vb = lookup("Microsoft.VisualBasic.Information.IsNothing")
            self.assertEqual(vb["references"], 2)
            self.assertEqual(vb["by_file"], {"Sample.cs": 2})
            self.assertEqual(lookup("System.Math.Abs")["references"], 1)
            self.assertEqual(lookup("Sample.Check")["references"], 1)


if __name__ == "__main__":
    unittest.main()
