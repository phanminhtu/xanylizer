using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Text;

internal static class SafeCastValidation
{
    internal sealed record Edit(int Start, int Length, string Text);
    internal sealed record Plan(string Path, string Before, string CompilationFingerprint, Edit[] Edits);

    internal static int Run(Compilation compilation, string root, string[] args, bool hasErrors)
    {
        if (args.Length != 2 || args[0] != "--plan")
            throw new ArgumentException("Use safe-cast-validate --plan FILE.");
        if (hasErrors) throw new InvalidOperationException("Resolve compiler and workspace errors before validating.");
        var plan = JsonSerializer.Deserialize<Plan>(File.ReadAllBytes(args[1]))
            ?? throw new InvalidOperationException("Invalid safe cast plan.");
        if (string.IsNullOrEmpty(plan.CompilationFingerprint) ||
            !IndexV2.FingerprintCompilation(root, compilation).Equals(plan.CompilationFingerprint, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("Compilation changed since indexing. Regenerate the index.");
        string path = Path.GetFullPath(plan.Path, root);
        string relative = Path.GetRelativePath(root, path);
        if (Path.IsPathRooted(plan.Path) || relative == ".." || relative.StartsWith(".." + Path.DirectorySeparatorChar))
            throw new InvalidOperationException("Invalid source path.");
        var comparer = OperatingSystem.IsWindows() ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal;
        var tree = compilation.SyntaxTrees.SingleOrDefault(t => !string.IsNullOrEmpty(t.FilePath) &&
            comparer.Equals(Path.GetFullPath(t.FilePath), path))
            ?? throw new InvalidOperationException("Source is not compiled.");
        byte[] before = File.ReadAllBytes(path);
        if (!Convert.ToHexString(SHA256.HashData(before)).Equals(plan.Before, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("Source changed.");
        var utf8 = new UTF8Encoding(false, true);
        int bom = before.AsSpan().StartsWith(Encoding.UTF8.Preamble) ? 3 : 0;
        if (utf8.GetString(before, bom, before.Length - bom) != tree.GetText().ToString())
            throw new InvalidOperationException("Compilation source changed.");

        var model = compilation.GetSemanticModel(tree);
        var allowed = new HashSet<(int Start, int Length, string Text)>();
        foreach (var call in tree.GetRoot().DescendantNodes().OfType<InvocationExpressionSyntax>())
        {
            if (call.Expression.ToString() is not ("GetObjectValue" or "RuntimeHelpers.GetObjectValue" or
                "System.Runtime.CompilerServices.RuntimeHelpers.GetObjectValue")) continue;
            if (model.GetSymbolInfo(call).Symbol is not IMethodSymbol method ||
                method.Name != "GetObjectValue" || !method.IsStatic || method.Parameters.Length != 1 ||
                method.ContainingType.ToDisplayString() != "System.Runtime.CompilerServices.RuntimeHelpers") continue;
            if (call.ArgumentList.Arguments.Count != 1) continue;
            var argument = call.ArgumentList.Arguments[0];
            if (argument.NameColon != null || argument.RefKindKeyword.RawKind != 0 ||
                argument.Expression is not IdentifierNameSyntax identifier) continue;
            var symbol = model.GetSymbolInfo(identifier).Symbol;
            var type = symbol switch { ILocalSymbol local => local.Type, IParameterSymbol parameter => parameter.Type, _ => null };
            if (type?.SpecialType != SpecialType.System_Object || !SafeReplacement.SafeCast(call, model)) continue;
            CastExpressionSyntax? cast = call.Parent as CastExpressionSyntax;
            if (cast == null)
            {
                var local = call.Ancestors().OfType<LocalDeclarationStatementSyntax>().FirstOrDefault();
                if (local?.Parent is not BlockSyntax block) continue;
                int index = block.Statements.IndexOf(local);
                cast = index >= 0 && index + 1 < block.Statements.Count
                    ? (block.Statements[index + 1] as ReturnStatementSyntax)?.Expression as CastExpressionSyntax : null;
            }
            if (cast == null || cast.Type is not ArrayTypeSyntax &&
                model.GetTypeInfo(cast.Type).Type?.SpecialType != SpecialType.System_String) continue;
            if (call.DescendantTrivia(descendIntoTrivia: true).Any(t => !identifier.Span.Contains(t.Span) &&
                !t.IsKind(SyntaxKind.WhitespaceTrivia) && !t.IsKind(SyntaxKind.EndOfLineTrivia))) continue;
            allowed.Add((call.SpanStart, call.Span.Length, "(" + identifier.Identifier.Text + ")"));
        }

        var changes = new List<TextChange>();
        var starts = new HashSet<int>();
        foreach (var edit in plan.Edits.OrderBy(e => e.Start))
        {
            if (!starts.Add(edit.Start) || !allowed.Contains((edit.Start, edit.Length, edit.Text)))
                throw new InvalidOperationException("A replacement does not match the Roslyn binding.");
            changes.Add(new TextChange(new TextSpan(edit.Start, edit.Length), edit.Text));
        }
        if (changes.Count == 0) throw new InvalidOperationException("The plan has no replacements.");
        var updated = compilation.ReplaceSyntaxTree(tree, tree.WithChangedText(tree.GetText().WithChanges(changes)));
        var errors = updated.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).Take(10).ToArray();
        if (errors.Length > 0)
            throw new InvalidOperationException("Safe cast replacements do not compile: " + string.Join(" | ", errors.Select(d => d.ToString())));
        Console.WriteLine(JsonSerializer.Serialize(new { Valid = true }));
        return 0;
    }
}
