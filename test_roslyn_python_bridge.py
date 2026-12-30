"""Compare Python candidates with a freshly generated Roslyn index."""
import importlib.util
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

from csharp_method_candidates import method_candidates
from csharp_named_apply import run as apply_named, validate as validate_named, validation_plan
from csharp_designer_move import Document
from csharp_syntax_index import build_index
from csharp_named_preview import apply_insertions, named_preview
from csharp_parameter_refs import parameter_refs
from csharp_safe_cast_preview import safe_cast_preview
from csharp_safe_cast_apply import plan_changes as safe_plan, validate as validate_safe
from csharp_type_catalog import type_catalog
from csharp_type_uses import type_uses
from query_index import Index

compare_methods = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-methods.py'))['compare_methods']
compare_bases = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-bases.py'))['compare_bases']
compare_parameters = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-parameters.py'))['compare_parameters']
compare_catalog = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-catalog.py'))['compare_catalog']
compare_syntax = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-syntax-index.py'))['compare_indexes']


@unittest.skipUnless(shutil.which('dotnet') and shutil.which('git') and os.environ.get('XANYLIZER_TEST_DLL') and
                     importlib.util.find_spec('tree_sitter') and importlib.util.find_spec('tree_sitter_c_sharp'),
                     'Requires .NET, Git, Tree-sitter and XANYLIZER_TEST_DLL')
class RoslynPythonBridgeTests(unittest.TestCase):
    def test_nested_static_receivers_against_roslyn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'Fixture.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                               '<TargetFramework>net9.0</TargetFramework>'
                               '</PropertyGroup></Project>', encoding='utf-8')
            (root / 'global.json').write_bytes(Path(__file__).with_name('global.json').read_bytes())
            (root / '.gitignore').write_text('bin/\nobj/\nanalysis-out/\nmsbuild.json\n', encoding='utf-8')
            (root / 'A.cs').write_text('''namespace N {
using static Constants.Indent;
using Named = Constants.Indent;
class Constants {
    public static class Indent { public const string Text = ""; public static void Run() {} }
}
class Other { public string Text = ""; }
class Holder { public Other Indent = new(); }
class Settings {
    public Node Root { get; } = new Node();
    public class Node { public Leaf Child { get; } = new Leaf(); }
    public class Leaf { public int Value; public void Run() {} }
}
class Caller {
    void Good() { var text = Constants.Indent.Text; Constants.Indent.Run(); var imported = Text; Run(); var formatted = $"{Text}"; }
    void Shadow(Holder Constants) { var text = Constants.Indent.Text; }
    void Nested(Settings settings) { var value = settings.Root.Child.Value; settings.Root.Child.Run(); }
    void Alias() { var text = Named.Text; Named.Run(); }
}
}
''', encoding='utf-8')

            def run(args):
                result = subprocess.run(args, cwd=root, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)
                return result.stdout

            run(['git', 'init', '-q'])
            run(['git', 'add', '.'])
            run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture'])
            run(['dotnet', 'restore', str(project), '--nologo'])
            run(['dotnet', str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), 'index', str(project)])
            export = root / 'msbuild.json'
            export.write_text(run(['dotnet', 'msbuild', str(project), '-nologo',
                                   '-getProperty:MSBuildProjectFullPath,TargetFramework,DefineConstants',
                                   '-getItem:Compile']), encoding='utf-8')
            syntax = build_index(project, export)
            result = compare_syntax(syntax, root / 'analysis-out/index.json', member_accesses=True)
            self.assertEqual(result['counts'], {'matched': 4}, result)
            self.assertEqual(set(result['member_accesses']['counts']), {'matched'}, result)
            self.assertGreaterEqual(result['member_accesses']['matched_positions'], 8, result)

    def test_simple_and_inherited_invocations_against_roslyn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'Fixture.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                               '<TargetFramework>net9.0</TargetFramework><OutputType>Exe</OutputType>'
                               '</PropertyGroup></Project>', encoding='utf-8')
            (root / 'global.json').write_bytes(Path(__file__).with_name('global.json').read_bytes())
            (root / '.gitignore').write_text('bin/\nobj/\nanalysis-out/\nmsbuild.json\n', encoding='utf-8')
            (root / 'A.cs').write_text('''using System;
using System.Linq;
using U = global::N.Util;
namespace N;
public static class Util { public static void S(int x) {} internal static void Internal(int x) {} }
public class Base {
    protected void G(long x) {} protected void G(float x) {}
    public void H(int x) {}
    public int Field; public int Number { get; set; }
}
public class Mid : Base {}
public class Alternative { public void H(int x) {} }
public class Link { public Mid Child { get; set; } public int Count; public int Value { get; set; } }
public class Wrapper { public Mid Child; }
public class StaticMembers {
    public const int Limit = 1;
    public static int Value { get; set; }
    private static int Secret;
    static void Change() { Secret++; Value = Limit; StaticMembers.Secret++; }
    void Shadow(int Value) { int x = Value + Secret; }
}
class StaticAccessCaller { void Change() { StaticMembers.Value++; int x = StaticMembers.Limit; } }
enum Choice { First }
class ChoiceOwner {
    public Choice Choice { get; set; }
    public System.DayOfWeek DayOfWeek { get; set; }
    bool Read() => Choice == Choice.First;
    bool ReadDay() => DayOfWeek == DayOfWeek.Monday;
}
class DisposeChild : System.ComponentModel.Component {
    protected override void Dispose(bool disposing) {}
    void Run() { this.Dispose(); this.Dispose(true); }
}
class FactoryOwner {
    Mid Make() => new Mid();
    static Mid StaticMake() => new Mid();
    void Run() {
        var a = Make(); a.H(1); int field = a.Field;
        var b = this.Make(); b.H(2);
        var c = StaticMake(); c.H(3);
    }
    static void RunStatic() { var d = StaticMake(); d.H(4); }
}
static class TextExtensions {
    public static bool xContains(this string text, string value) => true;
    public static string ToText(this object value) => value.ToString();
    public static string ToText(this string value) => value;
    public static string ToText(this object value, int count) => value.ToString();
    public static void Pick(this string text, int value) {}
    public static void Pick(this string text, long value) {}
    public static bool Contains(this string text, string value) => false;
}
class ExtensionOwner {
    string Text;
    object Value;
    ExtensionItem Item;
    void Run(string input) {
        Text.xContains("x"); input.xContains("x"); Value.ToText(); Item.ToText();
        Text.ToText(); Value.ToText(1); Text.Pick(1); Text.Pick(1L); Text.Contains("x");
    }
}
class ExtensionItem {}
class CollectionOwner {
    private record Item(int Value);
    void Read() {
        var items = new[] { new Item(1), new Item(2) };
        foreach (var item in items) { int x = item.Value; }
        var selected = items.Select(item => item.Value);
        var grouped = items.GroupBy(item => item.Value);
    }
}
class Lambdas {
    int Value;
    Link[] Items;
    int Unique(int x) => x;
    void Run() {
        System.Func<int, int> f = x => Unique(x) + Value + this.Value;
        System.Func<int, int> anon = delegate(int x) { return Unique(x) + Value; };
    }
    void Shadow() {
        System.Func<System.Func<int>, int> f = Unique => Unique();
        System.Func<int, int> g = Value => Value;
    }
    void LocalMembers(int Value) {
        void Nested() { this.Value++; Value++; Unique(1); Util.Internal(1); }
        Nested();
    }
    void Captured(Mid[] items) {
        System.Action<int> f = i => items[i].H(1);
        System.Action<int> field = i => Items[i].Child.H(2);
        System.Action<Mid> typed = (Mid target) => target.H(3);
        System.Action<Mid> anon = delegate(Mid target) { target.H(4); };
        System.Action<Mid> unknown = target => target.H(5);
    }
    void Loop(Mid[] items) {
        foreach (var item in items) { items[0].H(1); Items[0].Child.H(2); item.H(3); }
    }
    void LoopShadow(Mid[] items) {
        foreach (var Items in items) { Items.H(3); }
    }
    void Iteration(Mid[] items, List<Mid> list, Dictionary<int, Link> map) {
        foreach (Mid item in items) { item.H(1); }
        foreach (var item in list) { item.H(2); }
        foreach (var pair in map) { int count = pair.Value.Count; }
    }
    void Scopes(Mid[] items) {
        for (int i = 0; i < 1; i++) { items[i].H(1); }
        using (var stream = new System.IO.MemoryStream()) { items[0].H(2); }
        try {} catch (System.Exception ex) { items[0].H(3); }
    }
}
struct CounterValue {
    int Count;
    int Read() => Count;
    void Increment() { Count++; }
    void Shadow(int Count) { Count++; }
}
record Pair(int Number) { int Read() => Number; }
public class Arrays {
    public Link[] Links;
    public Mid[] Items { get; set; }
    public System.Collections.Generic.List<Mid> List;
    public Mid[][] Jagged;
    void Run(Mid[] items, Link[] links, int i) {
        items[i].H(1); this.Items[i].H(2); Items[i].H(3);
        links[i].Child.H(4); this.Links[i].Child.H(5);
        int a = links[i].Count + this.Links[i].Count;
        int skipped = List[i].Field + Jagged[i][0].Field;
    }
    void Collections(List<Mid> items, Dictionary<int, Link> links, global::System.Collections.Generic.IReadOnlyList<Mid> readOnly, int i) {
        items[i].H(1); links[i].Child.H(2); readOnly[i].H(3);
        int count = links[i].Count;
    }
    void Inferred(object obj) {
        var local = new Mid(); var cast = (Mid)obj;
        local.H(1); cast.H(2); int count = local.Field + cast.Number;
    }
}
public record Point(int X);
public class Container {
    public record Options(int Count);
    void Run(Options options) { int count = options.Count; }
}
class Implicit {
    int value;
    int Value;
    int Mirror { get { return Value; } set { Value = value; } }
    int Peek => this.Value;
    void Run() { value = 1; value++; int x = value; }
    void Shadow(int value) { value++; }
    void Scoped(object obj, int[] values) {
        for (int i = 0; i < 1; i++) Value++;
        foreach (var item in values) Value++;
        if (obj is string text) Value++;
        try {} catch (System.Exception ex) { Value++; }
    }
    void ForeachShadow(int[] values) { foreach (var Value in values) { int x = Value; } }
    void PatternShadow(object obj) { if (obj is int Value) { int x = Value; } }
    void Complex(object obj) { if (obj is string { Length: > 0 } text) {} Value++; }
    void ComplexShadow(object obj) { if (obj is string { Length: > 0 } Value) { var x = Value; } }
}
public partial class Leaf : Mid {
    static void F(int x) {} static void F(string x) {}
    Mid field;
    Mid Property { get; set; }
    Link link;
    void Run(System.Action F) {
        F(); G(1); this.G(1.0f); base.G(1);
        void Local() {} Local();
    }
    static void StaticRun() { F(1); F("x"); }
    void Other() { F(1); }
    void Fields() { field.H(1); Property.H(1); }
    void LocalCalls() {
        Pick(1);
        void Pick(int n) { if (n > 0) Pick(n - 1); }
        { void Other() {} Other(); }
    }
    void Typed(Mid target) { target.H(1); }
    void Chains(Link target) { this.link.Child.H(1); link.Child.H(2); target.Child.H(3); }
    void Access(Link target) { target.Count = 1; target.Count += 2; ++target.Value; target.Value = 3; }
    void Inherited(Mid target) {
        Field = 1; this.Field++; int x = base.Number; int y = target.Field;
        var copy = new Base { Number = this.Number };
    }
    void ChainAccess(Link target) {
        target.Child.Field++; this.link.Child.Number = 1; int x = link.Child.Field;
    }
    void Record(Point point) { int x = point.X; }
    void Shadow() { var field = new Alternative(); field.H(1); }
    void Pattern(object value) { if (value is Mid field) field.H(1); }
}
class StaticCaller { void StaticTypes() { Util.S(1); global::N.Util.S(2); U.S(3); } }
class UnknownBase : System.Exception {
    void Own() {} void Num(long x) {} void Num(float x) {}
    void Unsupported(object x) {}
    void Run() { Own(); Num(1); Num(1.0f); Unsupported(null); ToString(); }
    void Gen<T>(int x) {} void Gen<T>(long x) {}
    void Generic<T>(T x) {} void Constraint<T>(int x) where T : class {}
    void GenericRun() {
        Gen<string>(1); this.Gen<string>(1L); Gen<string>(1L);
        Generic<int>(1); Constraint<string>(1);
    }
}
''', encoding='utf-8')
            (root / 'Program.cs').write_text('''First(); GlobalUtil.Run();
static void First() { Second(); GlobalUtil.Run(); }
static void Second() {}
class GlobalUtil { internal static void Run() {} }
''', encoding='utf-8')
            (root / 'Aliases.cs').write_text('''global using System.Collections.Generic;
global using NS = global::N;
using Root = N.Mid;
namespace X {
    using Root = global::N.Link;
    class A {
        void Run(Root r, NS::Mid m, NS.Mid n) { r.Child.H(1); m.H(2); n.H(3); }
        void Static() { NS.Util.S(1); NS::Util.S(2); }
        void Shadow(global::N.Wrapper NS) { NS.Child.H(1); }
    }
}
namespace Y {
    class A { void Run(Root r) { r.H(1); } }
}
''', encoding='utf-8')

            def run(args):
                result = subprocess.run(args, cwd=root, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)
                return result.stdout

            run(['git', 'init', '-q'])
            run(['git', 'add', '.'])
            run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture'])
            run(['dotnet', 'restore', str(project), '--nologo'])
            run(['dotnet', 'build', str(project), '--no-restore', '--nologo'])
            run(['dotnet', str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), 'index', str(project)])
            export = root / 'msbuild.json'
            export.write_text(run(['dotnet', 'msbuild', str(project), '-nologo',
                                   '-getProperty:MSBuildProjectFullPath,TargetFramework,DefineConstants',
                                   '-getItem:Compile']), encoding='utf-8')
            syntax = build_index(project, export)
            result = compare_syntax(syntax, root / 'analysis-out/index.json')
            self.assertEqual(set(result['counts']), {'matched'}, result)
            self.assertGreaterEqual(result['counts']['matched'], 82, result)
            reads = compare_syntax(syntax, root / 'analysis-out/index.json', member_reads=True)['member_reads']
            self.assertGreater(reads['counts'].get('matched', 0), 0, reads)
            self.assertEqual(set(reads['counts']), {'matched'}, reads)
            accesses = compare_syntax(syntax, root / 'analysis-out/index.json', member_accesses=True)['member_accesses']
            self.assertGreaterEqual(accesses['counts'].get('matched', 0), 20, accesses)
            self.assertEqual(set(accesses['counts']), {'matched'}, accesses)
            self.assertGreater(result['recall']['missed_positions'], 0, result)

    def test_configured_type_catalog_against_roslyn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'Fixture.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                               '<TargetFramework>net9.0</TargetFramework>'
                               '<DefineConstants>$(DefineConstants);FEATURE</DefineConstants>'
                               '</PropertyGroup></Project>', encoding='utf-8')
            (root / 'global.json').write_bytes(Path(__file__).with_name('global.json').read_bytes())
            (root / '.gitignore').write_text('bin/\nobj/\nanalysis-out/\nmsbuild.json\n', encoding='utf-8')
            (root / 'A.cs').write_text('''#define LOCAL
#undef UNUSED
using Parent = global::N.Base;
using Ns = global::N;
namespace N;
public class Base {
    public void Inherited(int value) {}
    protected void Inherited(string value) {}
    protected void BaseNum(long value) {}
    protected void BaseNum(float value) {}
    private void Hidden() {}
}
public class Qualified : Ns::Base {}
public class Direct : Base {}
public class Caller {
    private global::N.Enabled field;
    public global::N.Enabled Property { get; set; }
    public void Run(global::N.Enabled target) {
        target.Only(new object()); this.field.Only(new object()); this.field.Num(1);
        this.Property.Num(1);
        global::N.Enabled local = target; local.Num(1);
    }
}
#if FEATURE && LOCAL && !UNUSED
public class Enabled : Parent {
    public void Num(long x) {}
    public void Num(float x) {}
    public void Only(object x) {}
    public void Run(int parameter) {
        int local = 1;
        float fraction = 1.0f;
        var inferred = 1;
        this.Inherited(1); this.Inherited("x"); this.Num(1); this.Num(1.0f);
        this.Num(local); this.Num(fraction); this.Num(parameter); this.Num(inferred);
        this.Num((long)1); this.Num((float)(1)); this.Num((int)parameter);
        this.Num(-1); this.Num(+2); this.Num(0xFF); this.Num(0b1010);
        this.Num(-1.0f); this.Num(0x100000000L);
        base.BaseNum(1); base.BaseNum(-1.0f);
        this.Only(new object());
    }
}
#if false
invalid {
#elif true
public class NestedBranch {}
#endif
#else
public class Disabled {}
#endif
''', encoding='utf-8')

            def run(args):
                result = subprocess.run(args, cwd=root, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)
                return result.stdout

            run(['git', 'init', '-q'])
            run(['git', 'add', '.'])
            run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture'])
            run(['dotnet', 'restore', str(project), '--nologo'])
            run(['dotnet', str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), 'index', str(project)])
            export = root / 'msbuild.json'
            export.write_text(run(['dotnet', 'msbuild', str(project), '-nologo',
                                   '-getProperty:MSBuildProjectFullPath,TargetFramework,DefineConstants',
                                   '-getItem:Compile']), encoding='utf-8')
            catalog = type_catalog(project, export, configured=True)
            self.assertEqual(catalog['issues'], [], catalog)
            forwarded = json.loads(run(['dotnet', str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()),
                                        'type-catalog', str(project), '--evaluated', str(export), '--configured']))
            self.assertEqual(forwarded['types'], catalog['types'])
            actual = {row['key'] for row in catalog['types']}
            manifest = Index(root / 'analysis-out/index.json').data
            index_path = root / 'analysis-out/index.json'
            self.assertIn('FEATURE', manifest['CSharpOptions']['PreprocessorSymbols'])
            verified = type_catalog(project, export, index=index_path)
            self.assertEqual(verified['issues'], [], verified)
            self.assertTrue(verified['configuration']['compiler_options_verified'])
            self.assertEqual(verified['types'], catalog['types'])
            comparison = compare_catalog(project, export, index_path)
            self.assertEqual(comparison['matched_positions'], 6, comparison)
            self.assertEqual(comparison['name_mismatches_count'], 0, comparison)
            self.assertEqual(comparison['roslyn_only_count'], 0, comparison)
            self.assertEqual(comparison['catalog_only_count'], 0, comparison)
            indexed = {row[0] for row in manifest['Types'] if row[0].startswith('N.')}
            self.assertEqual(actual, indexed)
            self.assertEqual(actual, {'N.Base', 'N.Enabled', 'N.NestedBranch', 'N.Qualified', 'N.Direct', 'N.Caller'})
            usage = type_uses(project, export, configured=True, aliases=True, scopes=True)
            self.assertEqual(usage['issues'], [], usage)
            enabled = next(row for row in manifest['Types'] if row[0] == 'N.Enabled')
            base = manifest['TypeNames'][enabled[2]]
            self.assertEqual([u['alias_hint']['candidates'] for u in usage['uses'] if u['owner'] == 'N.Enabled'],
                             [[base]])
            for owner, field in [('N.Qualified', 'alias_hint'), ('N.Direct', 'scope_hints')]:
                indexed_type = next(row for row in manifest['Types'] if row[0] == owner)
                expected = manifest['TypeNames'][indexed_type[2]]
                use = next(u for u in usage['uses'] if u['owner'] == owner)
                candidates = use[field]['candidates'] if field == 'alias_hint' else use[field][0]['candidates']
                self.assertEqual(candidates, [expected])
            usage = type_uses(project, export, include_types=True, index=index_path, aliases=True, scopes=True)
            for owner in ('N.Enabled', 'N.Qualified', 'N.Direct'):
                hints = compare_bases(usage, manifest, owner, use_hints=True)['hint_evaluation']
                self.assertEqual(hints['missing_names'], [])
                self.assertEqual(hints['extra_names'], [])
                self.assertEqual([row['status'] for row in hints['rows']], ['in_expected'])
            methods = method_candidates(project, export, index=index_path, scalar_hints=True)
            calls = [c for c in methods['calls'] if c['owner'] == 'N.Enabled']
            self.assertEqual([len(c['candidates']) for c in calls], [2] * 17 + [1])
            comparison = compare_methods(methods, Index(index_path), 'N.Enabled',
                                         include_inherited=True, scalar_hints=True)
            self.assertEqual(comparison['counts'], {'selected_in_candidates': 18}, comparison)
            self.assertEqual(comparison['scalar_hints'], {'matched': 8},
                             (comparison, manifest.get('TypeBases', {}).get('N.Enabled'), calls))
            all_hints = compare_methods(methods, Index(index_path), None, include_inherited=True,
                                        scalar_hints=True, hints_only=True)
            self.assertEqual(all_hints['scalar_hints'], {'matched': 8}, all_hints)
            syntax = Index(build_index(project, export))
            self.assertFalse(syntax.query('status')['complete'])
            forwarded = json.loads(run(['dotnet', str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()),
                                        'index', str(project), '--engine', 'python', '--replace']))
            self.assertEqual(forwarded['index'], str(syntax.path))
            self.assertEqual(forwarded['analysis_level'], 'Syntax')
            syntax = Index(syntax.path)
            refs = syntax.query('refs', 'N.Enabled.Only', detail=True, limit=0)
            self.assertEqual(refs[0]['items'][0]['kind'], 'SyntaxInvocation')
            edges = compare_syntax(syntax.path, index_path)
            self.assertEqual(edges['counts'], {'matched': 24}, edges)
            pos = calls[-1]['position']
            roslyn = Index(index_path).at('N.Enabled', pos['file'], pos['line'], pos['column'], limit=0)
            self.assertTrue(any(r['kind'] == 'Invocation' and r['symbol']['name'] == 'N.Enabled.Only(object)'
                                for r in roslyn['items'] if r['relation'] == 'reference'))
            run(['dotnet', 'build', str(project), '--no-restore', '--nologo'])

    def test_overloaded_methods_and_bases_against_roslyn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'Fixture.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                               '<TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>', encoding='utf-8')
            (root / 'global.json').write_bytes(Path(__file__).with_name('global.json').read_bytes())
            (root / '.gitignore').write_text('bin/\nobj/\nanalysis-out/\nmsbuild.json\n', encoding='utf-8')
            (root / 'A.cs').write_text('''namespace N;
public interface IThing {}
public class Base {}
public partial class A : Base, IThing {
    public void F(int x) {}
    public void F(string x) {}
    public void F<T>(T x) {}
    public void H(int number) {}
    public void H(string text) {}
    public void Run(int n, string s) { this.F(1); this.F("x"); this.F<int>(1);
        this.H(1); this.H("x"); this.H(n); this.H(s); }
    public int Echo(int value) { int copy = value; value = value + 1; return copy + value; }
}''', encoding='utf-8')
            (root / 'B.cs').write_text('namespace N; public partial class A { public void G() {} }', encoding='utf-8')
            (root / 'Safe.cs').write_text('''using System.Runtime.CompilerServices;
namespace N;
class Safe {
    string A(object value) => (string)RuntimeHelpers.GetObjectValue(value);
    string B(object value) {
        object copy = RuntimeHelpers.GetObjectValue(value);
        return (string)copy;
    }
    int C(object value) => (int)RuntimeHelpers.GetObjectValue(value);
    object D(object value) => RuntimeHelpers.GetObjectValue(value);
    int[] E(object value) => (int[])RuntimeHelpers.GetObjectValue(value);
    string[,] F(object value) {
        object copy = RuntimeHelpers.GetObjectValue(value);
        return (string[,])copy;
    }
}
class Pair {
    void F(int first, int second) {}
    void Run() { this.F(1, 2); }
}''', encoding='utf-8')

            def run(args):
                result = subprocess.run(args, cwd=root, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)
                return result.stdout

            run(['git', 'init', '-q'])
            run(['git', 'add', '.'])
            run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture'])
            run(['dotnet', 'restore', str(project), '--nologo'])
            run(['dotnet', str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), 'index', str(project)])
            export = root / 'msbuild.json'
            export.write_text(run(['dotnet', 'msbuild', str(project), '-nologo',
                                   '-getProperty:MSBuildProjectFullPath,TargetFramework',
                                   '-getItem:Compile']), encoding='utf-8')
            index = Index(root / 'analysis-out/index.json')
            methods = method_candidates(project, export)
            result = compare_methods(methods, index, 'N.A')
            self.assertEqual(result['counts'], {'selected_in_candidates': 7}, result)
            self.assertEqual(result['identity_hints'], {'matched': 4}, result)
            self.assertEqual([len(c['candidates']) for c in methods['calls'] if c['owner'] == 'N.A'],
                             [3, 3, 1, 2, 2, 2, 2])
            bases = compare_bases(type_uses(project, export, include_types=True), index.data, 'N.A')
            self.assertEqual(bases['missing'], [], bases)
            self.assertEqual(bases['extra'], [], bases)
            self.assertEqual(bases['uncertain'], [], bases)
            self.assertFalse(bases['preprocessor_present'], bases)
            self.assertEqual(bases['issues'], [], bases)
            parameters = compare_parameters(parameter_refs(project, export), index, 'N.A')
            self.assertEqual(parameters['counts'], {'matched': 6}, parameters)
            safe_source = root / 'Safe.cs'
            safe_original = safe_source.read_bytes()
            safe = safe_cast_preview(project, export, index, safe_source)
            self.assertEqual([e['shape'] for e in safe['edits']], ['cast', 'local_return', 'cast', 'local_return'], safe)
            safe_proposed = safe_original
            for edit in reversed(safe['edits']):
                safe_proposed = (safe_proposed[:edit['start_byte']] + edit['text'].encode('utf-8') +
                                 safe_proposed[edit['end_byte']:])
            self.assertEqual(safe_source.read_bytes(), safe_original)

            source = root / 'A.cs'
            original = source.read_bytes()
            preview = named_preview(project, export, source)
            self.assertEqual(len(preview['edits']), 4, preview)
            proposed = apply_insertions(original, preview['edits'], 'utf-8').decode('utf-8')
            self.assertEqual(source.read_bytes(), original)
            dll = Path(os.environ['XANYLIZER_TEST_DLL']).resolve()
            validated = json.loads(run(['dotnet', str(dll), 'named-apply-python', str(project),
                                        '--evaluated', str(export), '--index', str(index.path), '--file', str(source)]))
            self.assertTrue(validated['Validated'])
            plan = validation_plan(Document(source, root), preview['edits'], index.data['CompilationFingerprint'])
            plan['Edits'][0]['Text'] = 'wrongName: '
            with self.assertRaisesRegex(ValueError, 'Compiler validation failed'):
                validate_named(project, plan, dll)
            pair = named_preview(project, export, safe_source)
            self.assertEqual(len(pair['edits']), 2)
            incomplete = validation_plan(Document(safe_source, root), pair['edits'][:1],
                                         index.data['CompilationFingerprint'])
            with self.assertRaisesRegex(ValueError, 'All positional arguments'):
                validate_named(project, incomplete, dll)
            with self.assertRaisesRegex(ValueError, 'Preview hash changed'):
                apply_named(project, export, index.path, source, dll, '0' * 64)
            apply_named(project, export, index.path, source, dll, validated['SHA256'])
            self.assertEqual(source.read_bytes().decode('utf-8'), proposed)
            source.write_bytes(original)
            command = ['dotnet', str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), 'replace',
                       '--project', str(project), '--file', str(source), '--named-arguments', 'add']
            output = run(command + ['--preview'])
            run(command + ['--apply', output.split('--apply ')[-1].strip()])
            roslyn = source.read_text(encoding='utf-8')
            for call in ('this.H(number: 1)', 'this.H(text: "x")',
                         'this.H(number: n)', 'this.H(text: s)'):
                self.assertIn(call, proposed)
                self.assertIn(call, roslyn)
            source.write_bytes(proposed.encode('utf-8'))
            run(['dotnet', 'build', str(project), '--no-restore', '--nologo'])
            safe_command = ['dotnet', str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve()), 'replace',
                            '--project', str(project), '--file', str(safe_source), '--safe-get-object-value']
            source.write_bytes(original)
            safe_result = json.loads(run(['dotnet', str(dll), 'safe-cast-apply-python', str(project),
                                          '--evaluated', str(export), '--index', str(index.path),
                                          '--file', str(safe_source)]))
            self.assertTrue(safe_result['Validated'])
            _, safe_plan_data = safe_plan(Document(safe_source, root), safe['edits'],
                                          index.data['CompilationFingerprint'])
            safe_plan_data['Edits'][0]['Text'] = '(null)'
            with self.assertRaisesRegex(ValueError, 'Roslyn binding'):
                validate_safe(project, safe_plan_data, dll)
            safe_apply = ['dotnet', str(dll), 'safe-cast-apply-python', str(project),
                          '--evaluated', str(export), '--index', str(index.path), '--file', str(safe_source)]
            run(safe_apply + ['--apply', safe_result['SHA256']])
            self.assertEqual(safe_source.read_bytes(), safe_proposed)
            run(['dotnet', 'build', str(project), '--no-restore', '--nologo'])
            safe_source.write_bytes(safe_original)
            output = run(safe_command + ['--preview'])
            self.assertIn('Removed: 4', output)
            run(safe_command + ['--apply', output.split('--apply ')[-1].strip()])
            self.assertEqual(safe_source.read_bytes(), safe_proposed)
            run(['dotnet', 'build', str(project), '--no-restore', '--nologo'])
