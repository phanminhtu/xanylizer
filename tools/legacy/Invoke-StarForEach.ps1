# Legacy STAR migration script. Requires the former tools/StarAnalyzer source.
# Preserved for reference; the current Xanylizer CLI does not expose this refactoring.
param(
  [string]$Root = 'R:\Star',
  [switch]$Apply
)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path -LiteralPath $Root).Path
$project = Join-Path $Root 'Star.csproj'
$analyzer = Join-Path $Root 'tools\StarAnalyzer'
if (!(Test-Path -LiteralPath $project)) { throw 'Star.csproj not found.' }
$temp = Join-Path ([IO.Path]::GetTempPath()) ('StarForEach-' + [Guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $temp)
$utf8 = New-Object System.Text.UTF8Encoding($false)
try {
  Get-ChildItem -LiteralPath $analyzer -File | Where-Object { $_.Extension -in '.cs','.csproj' -or $_.Name -eq 'global.json' } | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination $temp
  }
  $programPath = Join-Path $temp 'Program.cs'
  $program = [IO.File]::ReadAllText($programPath)
  $dispatch = @'
    if (command == "foreach")
    {
        if (diagnosticsCompiler.Length != 0 || diagnosticsWorkspace.Count != 0)
        {
            Console.Error.WriteLine("Baseline errors: " + diagnosticsCompiler.Length + "; workspace errors: " + diagnosticsWorkspace.Count);
            foreach (var item in diagnosticsCompiler.Take(20)) Console.Error.WriteLine(item);
            foreach (var item in diagnosticsWorkspace.Take(20)) Console.Error.WriteLine(item);
            return 1;
        }
        return await ForEachRefactor.Run(project, compilation, root, targets.Contains("--apply"));
    }
    var types = GetTypes(compilation.Assembly.GlobalNamespace).ToArray();
'@
  $replacements = @(
    @('"diagnostics" or "index"))','"diagnostics" or "index" or "foreach"))'),
    @('command is not ("diagnostics" or "index")','command is not ("diagnostics" or "index" or "foreach")'),
    @('    var types = GetTypes(compilation.Assembly.GlobalNamespace).ToArray();', $dispatch)
  )
  foreach ($pair in $replacements) {
    if (!$program.Contains($pair[0])) { throw "StarAnalyzer changed; cannot integrate: $($pair[0])" }
    $program = $program.Replace($pair[0], $pair[1])
  }
  [IO.File]::WriteAllText($programPath, $program, $utf8)
  $source = @'
using System.Text;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Text;

internal static class ForEachRefactor
{
    private static readonly string[] StandardTypes =
    {
        "System.Collections.Generic.IEnumerable`1",
        "System.Collections.Generic.ICollection`1",
        "System.Collections.Generic.IList`1",
        "System.Collections.Generic.IReadOnlyCollection`1",
        "System.Collections.Generic.IReadOnlyList`1",
        "System.Collections.Generic.List`1",
        "System.Collections.Generic.Dictionary`2",
        "System.Collections.Generic.Dictionary`2+KeyCollection",
        "System.Collections.Generic.Dictionary`2+ValueCollection",
        "System.Collections.Generic.HashSet`1",
        "System.Collections.Generic.Queue`1",
        "System.Collections.Generic.Stack`1",
        "System.Collections.Generic.LinkedList`1",
        "System.Collections.ObjectModel.Collection`1",
        "System.Collections.ObjectModel.ReadOnlyCollection`1"
    };

    public static async Task<int> Run(Project project, Compilation compilation, string root, bool apply)
    {
        var extension = FindExtension(compilation);
        if (extension == null)
        {
            Console.Error.WriteLine("STAR generic ForEach extension not found or ambiguous.");
            return 1;
        }
        var skipped = new Dictionary<string, int>(StringComparer.Ordinal);
        var changes = new List<(DocumentId Id, string Path, SourceText Original, SourceText Updated, List<TextChange> Edits)>();
        int total = 0;
        var solution = project.Solution;
        var standard = StandardTypes.Select(compilation.GetTypeByMetadataName).OfType<INamedTypeSymbol>().ToArray();

        foreach (var document in project.Documents)
        {
            if (document.FilePath == null) continue;
            var syntax = await document.GetSyntaxRootAsync();
            if (syntax == null) continue;
            var loops = syntax.DescendantNodes().OfType<CommonForEachStatementSyntax>().ToArray();
            if (loops.Length == 0) continue;
            total += loops.Length;
            var edits = new List<TextChange>();
            var model = compilation.GetSemanticModel(syntax.SyntaxTree);
            var source = await document.GetTextAsync();
            foreach (var node in loops)
            {
                string? reason;
                string? replacement = null;
                if (document.FilePath.EndsWith(".Designer.cs", StringComparison.OrdinalIgnoreCase) ||
                    document.FilePath.EndsWith(".g.cs", StringComparison.OrdinalIgnoreCase) ||
                    source.ToString(new TextSpan(0, Math.Min(source.Length, 300))).Contains("<auto-generated", StringComparison.OrdinalIgnoreCase))
                    reason = "Generated/designer";
                else if (node is not ForEachStatementSyntax loop)
                    reason = "Deconstruction";
                else
                    reason = Convert(loop, model, source, extension, standard, out replacement);
                if (reason != null)
                    skipped[reason] = skipped.GetValueOrDefault(reason) + 1;
                else
                    edits.Add(new TextChange(node.Span, replacement!));
            }
            if (edits.Count == 0) continue;
            edits.Sort((a, b) => a.Span.Start.CompareTo(b.Span.Start));
            var updated = source.WithChanges(edits);
            changes.Add((document.Id, document.FilePath, source, updated, edits));
            solution = solution.WithDocumentText(document.Id, updated);
        }

        int converted = changes.Sum(x => x.Edits.Count);
        Console.WriteLine($"Foreach: {total}; candidates: {converted}; skipped: {total - converted}; files: {changes.Count}");
        foreach (var pair in skipped.OrderByDescending(x => x.Value)) Console.WriteLine($"  {pair.Key}: {pair.Value}");
        foreach (var item in changes.Take(30)) Console.WriteLine($"  {Path.GetRelativePath(root, item.Path)}: {item.Edits.Count}");
        if (changes.Count > 30) Console.WriteLine($"  ... {changes.Count - 30} more files");
        if (converted == 0) return 0;

        var updatedProject = solution.GetProject(project.Id)!;
        var updatedCompilation = (await updatedProject.GetCompilationAsync())!;
        var errors = updatedCompilation.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).ToArray();
        if (errors.Length != 0)
        {
            Console.Error.WriteLine($"Refactored compilation has {errors.Length} errors. No files written.");
            foreach (var error in errors.Take(30)) Console.Error.WriteLine(error);
            return 1;
        }

        var updatedExtension = FindExtension(updatedCompilation);
        if (updatedExtension == null) return 1;
        foreach (var item in changes)
        {
            var syntax = (await updatedProject.GetDocument(item.Id)!.GetSyntaxRootAsync())!;
            var model = updatedCompilation.GetSemanticModel(syntax.SyntaxTree);
            int delta = 0;
            foreach (var edit in item.Edits)
            {
                int start = edit.Span.Start + delta;
                var statement = syntax.FindToken(start).Parent!.AncestorsAndSelf().OfType<ExpressionStatementSyntax>().FirstOrDefault(s => s.SpanStart == start);
                if (statement?.Expression is not InvocationExpressionSyntax invocation ||
                    model.GetSymbolInfo(invocation).Symbol is not IMethodSymbol method || !IsExtension(method, updatedExtension))
                {
                    Console.Error.WriteLine($"Unexpected binding: {item.Path}:{start}. No files written.");
                    return 1;
                }
                delta += edit.NewText!.Length - edit.Span.Length;
            }
        }

        Console.WriteLine("Roslyn compilation and extension binding: OK.");
        if (!apply)
        {
            Console.WriteLine("Preview only. No source files written. Use -Apply to write verified candidates.");
            return 0;
        }

        // Preserve original BOM and encoding, and reject files changed since the initial load.
        var writes = new List<(string Path, byte[] Before, byte[] After)>();
        foreach (var item in changes)
        {
            byte[] before = File.ReadAllBytes(item.Path);
            using var reader = new StreamReader(new MemoryStream(before), new UTF8Encoding(false, true), true);
            string current = reader.ReadToEnd();
            if (current != item.Original.ToString())
            {
                Console.Error.WriteLine($"Source changed during analysis: {item.Path}. No files written.");
                return 1;
            }
            var encoding = reader.CurrentEncoding;
            byte[] preamble = encoding.GetPreamble();
            bool hasPreamble = preamble.Length != 0 && before.AsSpan().StartsWith(preamble);
            byte[] originalRoundTrip = (hasPreamble ? preamble : Array.Empty<byte>()).Concat(encoding.GetBytes(current)).ToArray();
            if (!before.AsSpan().SequenceEqual(originalRoundTrip))
            {
                Console.Error.WriteLine($"Encoding cannot be preserved: {item.Path}. No files written.");
                return 1;
            }
            byte[] after = (hasPreamble ? preamble : Array.Empty<byte>()).Concat(encoding.GetBytes(item.Updated.ToString())).ToArray();
            writes.Add((item.Path, before, after));
        }
        foreach (var item in writes)
            if (!File.ReadAllBytes(item.Path).AsSpan().SequenceEqual(item.Before))
            {
                Console.Error.WriteLine($"Concurrent source change: {item.Path}. No files written.");
                return 1;
            }
        foreach (var item in writes) File.WriteAllBytes(item.Path, item.After);
        Console.WriteLine($"Applied: {converted} loops in {writes.Count} files. Review git diff and build STAR.");
        return 0;
    }

    private static IMethodSymbol? FindExtension(Compilation compilation)
    {
        var type = compilation.GetTypeByMetadataName("Star.Ulti.datatable");
        var methods = type?.GetMembers("ForEach").OfType<IMethodSymbol>()
            .Where(m => m.IsExtensionMethod && m.Arity == 1 && m.Parameters.Length == 2 && m.ReturnsVoid).ToArray();
        return methods?.Length == 1 ? methods[0] : null;
    }

    private static bool IsExtension(IMethodSymbol method, IMethodSymbol extension) =>
        method.ReducedFrom != null && SymbolEqualityComparer.Default.Equals(method.ReducedFrom.OriginalDefinition, extension.OriginalDefinition);

    private static string? Convert(ForEachStatementSyntax loop, SemanticModel model, SourceText source,
        IMethodSymbol extension, INamedTypeSymbol[] standard, out string? replacement)
    {
        replacement = null;
        if (!loop.AwaitKeyword.IsKind(SyntaxKind.None) || loop.Type is RefTypeSyntax) return "Await/ref foreach";
        if (loop.ContainsDirectives) return "Preprocessor directive";
        if (loop.Ancestors().OfType<MethodDeclarationSyntax>().Any(m => m.Identifier.ValueText == "ForEach")) return "ForEach implementation";
        if (loop.DescendantTrivia().Any(t => t.SpanStart < loop.Statement.SpanStart &&
            !t.IsKind(SyntaxKind.WhitespaceTrivia) && !t.IsKind(SyntaxKind.EndOfLineTrivia))) return "Header comment/trivia";
        if (loop.Statement.DescendantNodesAndSelf().Any(n => n is CommonForEachStatementSyntax or ForStatementSyntax or WhileStatementSyntax or DoStatementSyntax))
            return "Nested loop";
        if (loop.Statement.DescendantNodesAndSelf().Any(n => n is ReturnStatementSyntax or BreakStatementSyntax or GotoStatementSyntax or LabeledStatementSyntax or
            YieldStatementSyntax or AwaitExpressionSyntax or LocalFunctionStatementSyntax or AnonymousFunctionExpressionSyntax or
            RefExpressionSyntax or StackAllocArrayCreationExpressionSyntax or ImplicitStackAllocArrayCreationExpressionSyntax))
            return "Control flow / nested function / ref";
        if (loop.Statement.DescendantNodesAndSelf().OfType<ArgumentSyntax>().Any(a => !a.RefKindKeyword.IsKind(SyntaxKind.None)))
            return "ref/out/in argument";

        var flow = model.AnalyzeControlFlow(loop.Statement);
        var data = model.AnalyzeDataFlow(loop.Statement);
        if (flow == null || data == null || !flow.Succeeded || !data.Succeeded || flow.EntryPoints.Length != 0 || flow.ReturnStatements.Length != 0)
            return "Control/data flow";
        if (data.ReadInside.Concat(data.WrittenInside).Any(s => s switch
        {
            ILocalSymbol local => local.RefKind != RefKind.None || local.Type.IsRefLikeType || local.Type.TypeKind is TypeKind.Pointer or TypeKind.FunctionPointer,
            IParameterSymbol parameter => parameter.RefKind != RefKind.None || parameter.Type.IsRefLikeType || parameter.Type.TypeKind is TypeKind.Pointer or TypeKind.FunctionPointer,
            _ => false
        })) return "Captured ref/pointer";

        var type = model.GetTypeInfo(loop.Expression).Type;
        if (type is not IArrayTypeSymbol { Rank: 1, IsSZArray: true } &&
            (type is not INamedTypeSymbol named || !standard.Any(t => SymbolEqualityComparer.Default.Equals(t, named.OriginalDefinition))))
            return "Non-standard/non-generic enumeration";
        var localSymbol = model.GetDeclaredSymbol(loop) as ILocalSymbol;
        var info = model.GetForEachStatementInfo(loop);
        if (localSymbol == null || info.ElementType == null || !info.ElementConversion.IsIdentity ||
            !SymbolEqualityComparer.Default.Equals(localSymbol.Type, info.ElementType) || localSymbol.Type.TypeKind == TypeKind.Dynamic)
            return "Element type/conversion";

        string receiver = loop.Expression.ToString();
        if (loop.Expression is not (IdentifierNameSyntax or MemberAccessExpressionSyntax or InvocationExpressionSyntax or ElementAccessExpressionSyntax or ParenthesizedExpressionSyntax or ThisExpressionSyntax or ObjectCreationExpressionSyntax))
            receiver = "(" + receiver + ")";
        string parameter = loop.Identifier.Text;
        string? body = null;
        var statement = loop.Statement;
        if (statement is ExpressionStatementSyntax expression && !HasComment(statement))
            body = expression.Expression.ToString();
        else if (statement is BlockSyntax { Statements.Count: 1 } block && block.Statements[0] is ExpressionStatementSyntax single && !HasComment(block))
            body = single.Expression.ToString();
        else if (statement is BlockSyntax)
        {
            var continues = statement.DescendantNodes().OfType<ContinueStatementSyntax>().ToArray();
            var transformed = statement.ReplaceNodes(continues, (old, _) => SyntaxFactory.ReturnStatement()
                .WithReturnKeyword(SyntaxFactory.Token(SyntaxKind.ReturnKeyword).WithTriviaFrom(old.ContinueKeyword))
                .WithSemicolonToken(old.SemicolonToken));
            var line = source.Lines.GetLineFromPosition(loop.SpanStart);
            string prefix = source.ToString(TextSpan.FromBounds(line.Start, loop.SpanStart));
            string indent = new string(prefix.TakeWhile(c => c == ' ' || c == '\t').ToArray());
            string newline = source.ToString(TextSpan.FromBounds(line.End, line.EndIncludingLineBreak));
            if (newline.Length == 0) newline = Environment.NewLine;
            body = newline + indent + transformed.ToString();
        }
        else return "Embedded non-expression statement";

        string spacing = body.StartsWith("\r") || body.StartsWith("\n") ? "" : " ";
        string code = $"{receiver}.ForEach({parameter} =>{spacing}{body})";
        var candidate = SyntaxFactory.ParseExpression(code);
        if (candidate.ContainsDiagnostics) return "Candidate syntax";
        var binding = model.GetSpeculativeSymbolInfo(loop.SpanStart, candidate, SpeculativeBindingOption.BindAsExpression);
        if (binding.Symbol is not IMethodSymbol method || !IsExtension(method, extension))
            return binding.Symbol is IMethodSymbol { Name: "ForEach", ReducedFrom: null } ? "Instance ForEach shadows extension" : "Extension unavailable/ambiguous";
        if (method.TypeArguments.Length != 1 || !SymbolEqualityComparer.Default.Equals(localSymbol.Type, method.TypeArguments[0]))
            return "Lambda element type";
        replacement = code + ";";
        return null;
    }

    private static bool HasComment(SyntaxNode node) => node.DescendantTrivia().Any(t =>
        !t.IsKind(SyntaxKind.WhitespaceTrivia) && !t.IsKind(SyntaxKind.EndOfLineTrivia));
}
'@
  [IO.File]::WriteAllText((Join-Path $temp 'ForEachRefactor.cs'), $source, $utf8)
  Push-Location $temp
  try {
    $runArgs = @('run','--project','StarAnalyzer.csproj','--',$project,'foreach')
    if ($Apply) { $runArgs += '--apply' }
    & dotnet @runArgs
    if ($LASTEXITCODE -ne 0) { throw "ForEach refactor failed (exit $LASTEXITCODE)." }
  } finally { Pop-Location }
  if ($Apply) { & git -C $Root diff --stat }
} finally {
  Remove-Item -LiteralPath $temp -Recurse -Force
}
