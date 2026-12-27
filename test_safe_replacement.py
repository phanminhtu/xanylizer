"""Integration tests. Set STARANALYZER_TEST_DLL to the built StarAnalyzer.dll."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("dotnet") and os.environ.get("STARANALYZER_TEST_DLL"),
                     "Requires .NET and STARANALYZER_TEST_DLL")
class SafeReplacementTests(unittest.TestCase):
    def test_semantic_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "Test.csproj"
            source = root / "Test.cs"
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                               '<TargetFramework>net9.0</TargetFramework>'
                               '</PropertyGroup></Project>', encoding="utf-8")
            original = """using System;
using System.Runtime.CompilerServices;
class Test
{
    static string A(object value) => (string)RuntimeHelpers.GetObjectValue(value);
    static string B(object value)
    {
        object copy = RuntimeHelpers.GetObjectValue(value);
        return (string)copy;
    }
    static int C(object value) => (int)RuntimeHelpers.GetObjectValue(value);
    static object D(object value) => RuntimeHelpers.GetObjectValue(value);
    static IComparable E(object value) => (IComparable)RuntimeHelpers.GetObjectValue(value);
}
"""
            source.write_text(original, encoding="utf-8")
            subprocess.run(["dotnet", "restore", str(project)], check=True, capture_output=True)
            command = ["dotnet", os.environ["STARANALYZER_TEST_DLL"], "replace",
                       "--safe-get-object-value", "--project", str(project)]

            def run(*args, check=True):
                return subprocess.run(command + list(args), text=True, capture_output=True, check=check)

            preview = run("--preview")
            self.assertIn("Removed: 2 | Remaining: 3", preview.stdout)
            self.assertEqual(source.read_text(encoding="utf-8"), original)
            digest = preview.stdout.split("--apply ")[-1].strip()
            self.assertNotEqual(run("--apply", "invalid", check=False).returncode, 0)
            run("--apply", digest)
            result = source.read_text(encoding="utf-8")
            self.assertEqual(result.count("RuntimeHelpers.GetObjectValue"), 3)
            subprocess.run(["dotnet", "build", str(project)], check=True, capture_output=True)

    def test_template_object_initializer(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "Test.csproj"
            source = root / "Test.cs"
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                               '<TargetFramework>net9.0</TargetFramework>'
                               '</PropertyGroup></Project>', encoding="utf-8")
            original = '''using System.Collections.Generic;
class Panel { public int Width { get; set; } public string? Text { get; set; } }
class Box<T> { public T? Value { get; set; } public Box() {} public Box(int size) {} }
class RequiredBox { public required string Name { get; init; } }
class InitOnlyBox { public string Name { get; init; } = ""; }
class Demo
{
    Panel Field = new Panel { Width = 1 };
    void M()
    {
        Panel panel = new() { Width = 240, Text = "comma, and { braces }" };
        var box = new Box<string>(2)
        {
            Value = "a,(b)"
        };
        Box<int> generic = new() { Value = 3 };
        Box<int> commented = new Box<int> { /* keep? */ Value = 4 };
        var nested = new Box<Box<int>> { Value = new Box<int> { Value = 5 } };
        var collection = new List<int> { 1, 2 };
        var required = new RequiredBox { Name = "x" };
        var initOnly = new InitOnlyBox { Name = "x" };
    }
}
'''
            source.write_text(original, encoding="utf-8")
            subprocess.run(["dotnet", "restore", str(project)], check=True, capture_output=True)
            command = ["dotnet", os.environ["STARANALYZER_TEST_DLL"], "replace", "--template-rule",
                       "ObjectInitializerToAssignments", "--project", str(project)]

            def run(*args, check=True):
                return subprocess.run(command + list(args), text=True, capture_output=True, check=check)

            directory_preview = run("--directory", str(root), "--preview")
            self.assertIn("Positions: 3", directory_preview.stdout)
            self.assertEqual(source.read_text(encoding="utf-8"), original)
            preview = run("--preview", "--diff")
            self.assertEqual(source.read_text(encoding="utf-8"), original)
            self.assertIn("Positions: 3", preview.stdout)
            self.assertIn("Skipped (nested initializer): 1", preview.stdout)
            self.assertIn("Skipped (required or init-only property): 2", preview.stdout)
            self.assertIn("Skipped (collection or nested initializer): 1", preview.stdout)
            self.assertIn("Skipped (comment cannot be preserved safely): 1", preview.stdout)
            self.assertIn("Skipped (field/property initializer requires structural change): 1", preview.stdout)
            self.assertIn("Skipped (object creation is not a direct local initializer): 1", preview.stdout)
            digest = preview.stdout.split("--apply ")[-1].strip()
            run("--apply", digest)
            changed = source.read_text(encoding="utf-8")
            self.assertIn('Panel panel = new Panel();', changed)
            self.assertIn('panel.Width = 240;', changed)
            self.assertIn('var box = new Box<string>(2);', changed)
            self.assertIn('box.Value = "a,(b)";', changed)
            self.assertIn('Box<int> generic = new Box<int>();', changed)
            self.assertIn('commented = new Box<int> { /* keep? */ Value = 4 }', changed)
            self.assertIn('var collection = new List<int> { 1, 2 };', changed)
            second = run("--preview")
            self.assertIn("Positions: 0", second.stdout)
            subprocess.run(["dotnet", "build", str(project)], check=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
