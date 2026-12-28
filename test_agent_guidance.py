import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("dotnet") and shutil.which("git"), "Requires .NET SDK and Git")
class AgentGuidanceTests(unittest.TestCase):
    def test_index_only_updates_agents_when_requested(self):
        project = Path(__file__).resolve().with_name("Xanylizer.csproj")
        dll = os.environ.get("XANYLIZER_TEST_DLL")
        command = ["dotnet", dll] if dll else ["dotnet", "run", "--project", str(project), "--"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = os.environ.copy()
            for key in ("XANYLIZER_UPDATE_AGENTS", "XANYLIZER_DEEPFULL", "XANYLIZER_INDEX_PROJECT"):
                env.pop(key, None)

            def run(args, environment=env):
                result = subprocess.run(args, cwd=root, env=environment, capture_output=True,
                                        text=True, encoding="utf-8")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            (root / "Sample.csproj").write_text(
                '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                '<TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>', encoding="utf-8")
            (root / "Sample.cs").write_text("class Sample { public int Value; }", encoding="utf-8")
            agents = root / "AGENTS.md"
            original = "# Project guidance\n"
            agents.write_text(original, encoding="utf-8")
            (root / ".gitignore").write_text("bin/\nobj/\nanalysis-out/\n", encoding="utf-8")
            run(["git", "init"])
            run(["git", "add", "."])
            run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "Fixture"])
            run(["dotnet", "restore", "Sample.csproj", "--nologo"])
            run(command + ["index", str(root / "Sample.csproj")])
            self.assertEqual(agents.read_text(encoding="utf-8"), original)
            run(command + ["index", str(root / "Sample.csproj")], {**env, "XANYLIZER_UPDATE_AGENTS": "1"})
            self.assertIn("<!-- Xanylizer:begin -->", agents.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
