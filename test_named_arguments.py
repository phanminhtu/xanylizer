"""Integration tests. Set XANYLIZER_TEST_DLL to the built Xanylizer.dll."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("dotnet") and os.environ.get("XANYLIZER_TEST_DLL"),
                     "Requires .NET and XANYLIZER_TEST_DLL")
class NamedArgumentsTests(unittest.TestCase):
    def test_add_check_remove(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "Test.csproj"
            source = root / "Test.cs"
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                               '<TargetFramework>net9.0</TargetFramework>'
                               '</PropertyGroup></Project>', encoding="utf-8")
            original = '''class Box { public Box(int width, int height) {} }
class Test
{
    static int Sum(int first, int second = 2) => first + second;
    static void Ref(ref int value) {}
    static void Many(params int[] values) {}
    static void Run()
    {
        int n = 1;
        Sum(1, 2);
        Sum(second: 3, first: 1);
        Sum(1);
        Ref(ref n);
        var box = new Box(4, 5);
        Many(1, 2);
        Sum(/* keep */ 1, 2);
    }
}
'''
            source.write_text(original, encoding="utf-8")
            subprocess.run(["dotnet", "restore", str(project)], check=True, capture_output=True)
            command = ["dotnet", os.environ["XANYLIZER_TEST_DLL"], "replace",
                       "--project", str(project), "--file", str(source)]

            def run(mode, *args, check=True):
                return subprocess.run(command + ["--named-arguments", mode, *args],
                                      text=True, capture_output=True, check=check)

            check = run("check")
            self.assertIn("Named: 2", check.stdout)
            self.assertEqual(source.read_text(encoding="utf-8"), original)
            preview = run("add", "--preview")
            self.assertIn("Changed: 8", preview.stdout)
            digest = preview.stdout.split("--apply ")[-1].strip()
            self.assertNotEqual(run("add", "--apply", "invalid", check=False).returncode, 0)
            run("add", "--apply", digest)
            added = source.read_text(encoding="utf-8")
            self.assertIn("Sum(first: 1, second: 2)", added)
            self.assertIn("Ref(value: ref n)", added)
            self.assertIn("new Box(width: 4, height: 5)", added)
            self.assertIn("Many(1, 2)", added)
            self.assertIn("Changed: 0", run("add").stdout)
            preview = run("remove", "--preview")
            run("remove", "--apply", preview.stdout.split("--apply ")[-1].strip())
            removed = source.read_text(encoding="utf-8")
            self.assertIn("Sum(second: 3, first: 1)", removed)
            self.assertIn("Sum(/* keep */ 1, 2)", removed)
            self.assertIn("Ref(ref n)", removed)
            subprocess.run(["dotnet", "build", str(project)], check=True, capture_output=True)


    def test_conditional_and_target_typed_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "Test.csproj"
            source = root / "Test.cs"
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                               '<TargetFramework>net9.0</TargetFramework>'
                               '</PropertyGroup></Project>', encoding="utf-8")
            source.write_text("""class Node
{
    public Node(int value) {}
    public int Read(int amount) => amount;
    static void Run()
    {
        Node node = new(1);
        int? conditional = node?.Read(2);
        int direct = node.Read(3);
        string name = nameof(Node);
    }
}
""", encoding="utf-8")
            subprocess.run(["dotnet", "restore", str(project)], check=True, capture_output=True)
            command = ["dotnet", os.environ["XANYLIZER_TEST_DLL"], "replace",
                       "--project", str(project), "--named-arguments", "add"]
            preview = subprocess.run(command + ["--preview", "--diff"],
                                     text=True, capture_output=True, check=True)
            digest = preview.stdout.split("--apply ")[-1].strip()
            subprocess.run(command + ["--apply", digest], text=True, capture_output=True, check=True)
            self.assertIn("node.Read(amount: 3)", source.read_text(encoding="utf-8"))
            subprocess.run(["dotnet", "build", str(project)], check=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
