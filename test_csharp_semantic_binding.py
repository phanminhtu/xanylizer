"""Source binding and Roslyn differential fixtures for the Python index."""
import importlib.util
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

from csharp_syntax_index import build_index
from query_index import Index
from test_csharp_assembly_types import managed_fixture

LIBRARY = """namespace Library;
public class Base { public void Mark() {} }
public class Item : Base { public void Act() {} }
public struct Point { public int X; }
public static class Extensions { public static void Flag(this object value) {} }
public class Box<T> {
    public T Value;
    public void Put(T value) {}
    public void Choose(T value) {}
    public void Choose(int value) {}
}
"""
CALLER = """using Library;
namespace Consumer;
public class Caller {
    public int Number;
    void F(Base value) {}
    void F(Item value) {}
    void Options(int count = 1, string label = "") {}
    void Options(string label) {}
    void Change(ref int a, out int b) { b = a; }
    void Change(ref long a, out long b) { b = a; }
    void Many(params int[] values) {}
    void Many(string value) {}
    void Identity<T>(T value) {}
    void Only(System.Func<int> action) {}
    Item Make(int count) => new Item();
    string Label() => "text";
    object GetValue() => new object();
    string Ambiguous(int value) => "text";
    object Ambiguous(string value) => new object();
    void Query(string sql, params System.Data.Common.DbParameter[] parameters) {}
    public void Run(Box<Item> box, Item item, int n, System.Text.StringBuilder builder, System.Data.DataRow row, bool trueValue, System.DateTime date) {
        F(item);
        F(new Item());
        Options(label: "hello");
        Change(ref n, out Number);
        Many(1, 2, 3);
        Identity(item);
        box.Put(item);
        box.Choose(item);
        box.Value.Act();
        F(box.Value);
        var created = Make(1);
        created.Act();
        this.Make(2).Act();
        new Item().Act();
        Only(() => 1);
        item.Flag();
        builder.Flag();
        row["x"].Flag();
        var cell = row["x"];
        cell.Flag();
        n.Flag();
        trueValue.Flag();
        new Point().Flag();
        date.Flag();
        Label().Flag();
        this.GetValue().Flag();
        var label = Label();
        label.Flag();
        Ambiguous(1).Flag();
        Query("select");
        Query("select", null);
    }
}
"""
HAS_PARSER = importlib.util.find_spec('tree_sitter') and importlib.util.find_spec('tree_sitter_c_sharp')


def fixture(root):
    project = root / 'Fixture.csproj'
    project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                       '<TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>', encoding='utf-8')
    shutil.copy(Path(__file__).with_name('global.json'), root / 'global.json')
    (root / 'Library.cs').write_text(LIBRARY, encoding='utf-8')
    (root / 'Caller.cs').write_text(CALLER, encoding='utf-8')
    (root / '.gitignore').write_text('bin/\nobj/\nanalysis-out/\nmsbuild.json\n', encoding='utf-8')
    for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                  'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
        subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
    evidence = root / 'msbuild.json'
    evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                   'Items': {'Compile': [{'Identity': 'Caller.cs'}, {'Identity': 'Library.cs'}]}}),
                        encoding='utf-8')
    return project, evidence


@unittest.skipUnless(HAS_PARSER and shutil.which('git'), 'Requires Tree-sitter and Git')
class SemanticBindingTests(unittest.TestCase):
    def test_external_reference_binding_and_freshness(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project, evidence = fixture(root)
            assembly = root / 'Example.dll'
            assembly.write_bytes(managed_fixture())
            (root / 'Caller.cs').write_text("""using Example;
namespace Consumer;
public class Caller : Base {
    void Pick(Base value) {}
    void Pick(Derived value) {}
    void Many(params Derived[] values) {}
    void Many(int value) {}
    public void Run(Derived value) {
        Pick(value); value.Flag(); Utilities.Log(); int n = Utilities.Value;
        Many(); Many(value, value);
        value[0].Flag(); var cell = value[0]; cell.Flag();
    }
}
public static class Extensions { public static void Flag(this object value) {} }
public static class Utilities { public static int Value; public static void Log() {} }
""", encoding='utf-8')
            data = json.loads(evidence.read_text(encoding='utf-8'))
            data['Items']['ReferencePath'] = [{'Identity': assembly.name}]
            evidence.write_text(json.dumps(data), encoding='utf-8')
            index = Index(build_index(project, evidence))
            calls = index.query('calls', 'Consumer.Caller.Run', detail=True, limit=0)[0]['items']
            self.assertEqual({c['member'] for c in calls if c['kind'] == 'SyntaxInvocation'},
                             {'Consumer.Caller.Pick', 'Consumer.Caller.Many', 'Consumer.Extensions.Flag',
                              'Consumer.Utilities.Log'})
            self.assertEqual(sum(c['member'] == 'Consumer.Caller.Many' for c in calls), 2)
            self.assertEqual(sum(c['member'] == 'Consumer.Extensions.Flag' for c in calls), 3)
            accesses = index.query('refs', 'Consumer.Utilities.Value', detail=True, limit=0)[0]['items']
            self.assertTrue(any(r['kind'] == 'SyntaxRead' for r in accesses))
            self.assertNotIn('reference_changed:' + str(assembly), index.query('status')['reasons'])
            assembly.write_bytes(b'changed')
            self.assertIn('reference_changed:' + str(assembly), index.query('status')['reasons'])

    def test_source_types_generic_members_and_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project, evidence = fixture(root)
            index = Index(build_index(project, evidence))
            calls = index.query('calls', 'Consumer.Caller.Run', detail=True, limit=0)[0]['items']
            names = [row['member'].rsplit('.', 1)[-1] for row in calls if row['kind'] == 'SyntaxInvocation']
            for name in ('Options', 'Change', 'Many', 'Identity', 'Put', 'Choose', 'Act'):
                self.assertIn(name, names)
            self.assertEqual(names.count('F'), 3)
            self.assertEqual(names.count('Act'), 4)
            self.assertIn('Only', names)
            self.assertIn('Flag', names)
            self.assertEqual(names.count('Flag'), 7)
            self.assertEqual(names.count('Query'), 1)
            self.assertEqual(index.query('status')['complete'], False)

    def test_global_static_import(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project, evidence = fixture(root)
            (root / 'Library.cs').write_text("""global using static Library.Helpers;
namespace Library;
public static class Helpers { public static void MarkGlobal() {} }
""", encoding='utf-8')
            (root / 'Caller.cs').write_text("""namespace Consumer;
public class Caller { public void Run() { MarkGlobal(); } }
""", encoding='utf-8')
            index = Index(build_index(project, evidence))
            calls = index.query('calls', 'Consumer.Caller.Run', detail=True, limit=0)[0]['items']
            self.assertEqual([c['member'] for c in calls], ['Library.Helpers.MarkGlobal'])

    def test_inherited_and_chained_scalar_extensions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project, evidence = fixture(root)
            (root / 'Library.cs').write_text("""namespace Library;
public class Base { public string Text; }
public class Item : Base {}
public static class Extensions { public static void Flag(this string value) {} }
""", encoding='utf-8')
            (root / 'Caller.cs').write_text("""using Library;
namespace Consumer;
public class Caller : Base {
    public void Run(Item item) { Text.Flag(); this.Text.Flag(); item.Text.Flag(); }
}
""", encoding='utf-8')
            index = Index(build_index(project, evidence))
            calls = index.query('calls', 'Consumer.Caller.Run', detail=True, limit=0)[0]['items']
            self.assertEqual([c['member'] for c in calls if c['kind'] == 'SyntaxInvocation'],
                             ['Library.Extensions.Flag'] * 3)

    def test_static_member_receiver_in_derived_caller(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project, evidence = fixture(root)
            (root / 'Library.cs').write_text("""namespace Library;
public class Base {}
public class Language { public string Translate(int a, int b) => ""; }
public static class Globals { public static Language Current = new Language(); }
""", encoding='utf-8')
            (root / 'Caller.cs').write_text("""using Library;
namespace Consumer;
public class Caller : Base {
    public void Run() { Globals.Current.Translate(1, 2); }
}
""", encoding='utf-8')
            index = Index(build_index(project, evidence))
            calls = index.query('calls', 'Consumer.Caller.Run', detail=True, limit=0)[0]['items']
            self.assertIn('Library.Language.Translate', [c['member'] for c in calls])

    @unittest.skipUnless(shutil.which('dotnet') and os.environ.get('XANYLIZER_TEST_DLL'),
                         'Requires .NET and XANYLIZER_TEST_DLL')
    def test_source_bindings_against_roslyn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project, evidence = fixture(root)

            def run(args):
                result = subprocess.run(args, cwd=root, capture_output=True, text=True, encoding='utf-8')
                self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)

            run(['dotnet', 'restore', str(project), '--nologo'])
            run(['dotnet', str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), 'index', str(project)])
            from python_index import evaluate_project
            evaluated = json.loads(evaluate_project(project, compiler_inputs=True))
            self.assertTrue(evaluated['Items']['ReferencePath'])
            evidence.write_text(json.dumps(evaluated), encoding='utf-8')
            syntax = build_index(project, evidence)
            compare = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-syntax-index.py'))['compare_indexes']
            result = compare(syntax, root / 'analysis-out/index.json', member_accesses=True)
            self.assertEqual(set(result['counts']), {'matched'}, result)
            self.assertGreaterEqual(result['recall']['matched_positions'], 10, result)
            self.assertEqual(set(result['member_accesses']['counts']), {'matched'}, result)
            calls = Index(syntax).query('calls', 'Consumer.Caller.Run', detail=True, limit=0)[0]['items']
            self.assertEqual(sum(c['member'] == 'Library.Extensions.Flag' for c in calls), 11)


if __name__ == '__main__':
    unittest.main()
