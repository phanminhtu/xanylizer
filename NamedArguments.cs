using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;
using Microsoft.CodeAnalysis.Text;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

internal static class NamedArguments
{
    internal sealed record ValidationEdit(int Start, string Text);
    internal sealed record ValidationPlan(string Path, string Before, string CompilationFingerprint, ValidationEdit[] Edits);

    internal static int Validate(Compilation compilation, string root, string[] args, bool hasErrors)
    {
        if (args.Length != 2 || args[0] != "--plan")
            throw new ArgumentException("Use named-validate --plan FILE.");
        if (hasErrors) throw new InvalidOperationException("Resolve compiler and workspace errors before validating.");
        var plan = JsonSerializer.Deserialize<ValidationPlan>(File.ReadAllBytes(args[1]))
            ?? throw new InvalidOperationException("Invalid named argument plan.");
        if (string.IsNullOrEmpty(plan.CompilationFingerprint) ||
            !IndexV2.FingerprintCompilation(root, compilation).Equals(plan.CompilationFingerprint, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("Compilation changed since indexing. Regenerate the index.");
        string path = Path.GetFullPath(plan.Path, root);
        string relative = Path.GetRelativePath(root, path);
        if (Path.IsPathRooted(plan.Path) || relative == ".." ||
            relative.StartsWith(".." + Path.DirectorySeparatorChar))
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

        var allowed = new List<TextChange>();
        Plan(tree, compilation.GetSemanticModel(tree), "add", allowed);
        static string NameText(string text) => text.StartsWith('@') ? text[1..] : text;
        var insertions = allowed.Where(e => e.Span.Length == 0 && e.NewText != null)
            .Select(e => (e.Span.Start, NameText(e.NewText!))).ToHashSet();
        var starts = new HashSet<int>();
        var changes = new List<TextChange>();
        foreach (var edit in plan.Edits.OrderBy(e => e.Start))
        {
            if (!starts.Add(edit.Start) || !insertions.Contains((edit.Start, NameText(edit.Text))))
                throw new InvalidOperationException("An insertion does not match the Roslyn binding.");
            changes.Add(new TextChange(new TextSpan(edit.Start, 0), edit.Text));
        }
        if (changes.Count == 0) throw new InvalidOperationException("The plan has no insertions.");
        var rootNode = tree.GetRoot();
        foreach (var edit in plan.Edits)
        {
            var argument = rootNode.FindToken(edit.Start).Parent?.AncestorsAndSelf()
                .OfType<ArgumentSyntax>().FirstOrDefault(a => a.SpanStart == edit.Start);
            if (argument?.Parent is not ArgumentListSyntax list ||
                list.Arguments.Any(a => a.NameColon == null && !starts.Contains(a.SpanStart)))
                throw new InvalidOperationException("All positional arguments in a call must be named together.");
        }
        var updated = compilation.ReplaceSyntaxTree(tree, tree.WithChangedText(tree.GetText().WithChanges(changes)));
        var errors = updated.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).Take(10).ToArray();
        if (errors.Length > 0)
            throw new InvalidOperationException("Named arguments do not compile: " + string.Join(" | ", errors.Select(d => d.ToString())));
        Console.WriteLine(JsonSerializer.Serialize(new { Valid = true }));
        return 0;
    }

    internal sealed record Result(int Calls, int Named, int Changed, int Skipped, string[] Details, string[] Warnings);

    internal static Result Plan(SyntaxTree tree, SemanticModel model, string mode, List<TextChange> edits)
    {
        var details = new List<string>();
        var warnings = new List<string>();
        int calls = 0, named = 0, changed = 0, skipped = 0;
        foreach (var node in tree.GetRoot().DescendantNodes().OfType<ExpressionSyntax>())
        {
            ArgumentListSyntax? list = node switch
            {
                InvocationExpressionSyntax call => call.ArgumentList,
                ObjectCreationExpressionSyntax creation => creation.ArgumentList,
                ImplicitObjectCreationExpressionSyntax creation => creation.ArgumentList,
                _ => null
            };
            if (list == null || list.Arguments.Count == 0) continue;
            calls++;
            int count = list.Arguments.Count(a => a.NameColon != null);
            named += count;
            if (mode == "check" && count == 0 || mode == "remove" && count == 0 ||
                mode == "add" && count == list.Arguments.Count) continue;

            string location = $"{tree.FilePath}:{tree.GetLineSpan(node.Span).StartLinePosition.Line + 1}";
            try
            {
                var method = model.GetSymbolInfo(node).Symbol as IMethodSymbol;
                var parameters = list.Arguments.Select(a => (model.GetOperation(a) as IArgumentOperation)?.Parameter).ToArray();
                if (method == null || parameters.Any(p => p == null || p.IsParams))
                {
                    skipped++;
                    if (mode == "check") details.Add(location + " | unresolved or params");
                    continue;
                }
                if (mode == "check")
                {
                    details.Add(location + " | " + string.Join(", ", list.Arguments
                        .Where(a => a.NameColon != null).Select(a => a.NameColon!.Name.Identifier.ValueText)));
                    continue;
                }
                if (mode == "remove" && parameters.Where((p, i) => p!.Ordinal != i).Any())
                {
                    skipped++;
                    continue;
                }

                var newArguments = list.Arguments;
                var local = new List<TextChange>();
                var source = tree.GetText();
                for (int i = 0; i < list.Arguments.Count; i++)
                {
                    var argument = list.Arguments[i];
                    if (mode == "add" && argument.NameColon == null)
                    {
                        string name = parameters[i]!.Name;
                        if (SyntaxFacts.GetKeywordKind(name) != SyntaxKind.None ||
                            SyntaxFacts.GetContextualKeywordKind(name) != SyntaxKind.None) name = "@" + name;
                        var colon = SyntaxFactory.NameColon(SyntaxFactory.IdentifierName(name));
                        newArguments = newArguments.Replace(newArguments[i], argument.WithNameColon(colon));
                        local.Add(new TextChange(new TextSpan(argument.SpanStart, 0), name + ": "));
                    }
                    else if (mode == "remove" && argument.NameColon is NameColonSyntax existing)
                    {
                        int start = existing.SpanStart, end = existing.Span.End;
                        while (end < argument.Span.End && source[end] is ' ' or '\t') end++;
                        string prefix = source.ToString(TextSpan.FromBounds(start, end));
                        if (existing.DescendantTrivia().Any(t => !t.IsKind(SyntaxKind.WhitespaceTrivia)) ||
                            prefix.Contains('\n') || prefix.Contains('\r')) break;
                        newArguments = newArguments.Replace(newArguments[i], argument.WithNameColon(null));
                        local.Add(new TextChange(TextSpan.FromBounds(start, end), ""));
                    }
                }
                if (local.Count == 0 || mode == "remove" && local.Count != count)
                {
                    skipped++;
                    continue;
                }
                var newList = list.WithArguments(newArguments);
                var candidate = node.ReplaceNode(list, newList);
                var bound = model.GetSpeculativeSymbolInfo(node.SpanStart, candidate,
                    SpeculativeBindingOption.BindAsExpression).Symbol;
                if (!SymbolEqualityComparer.Default.Equals(method, bound))
                {
                    skipped++;
                    continue;
                }
                details.Add(location + " | " + method.ToDisplayString());
                edits.AddRange(local);
                changed += local.Count;
            }
            catch (Exception ex) when (ex is NullReferenceException or ArgumentException or InvalidOperationException or NotSupportedException)
            {
                skipped++;
                if (warnings.Count < 10)
                    warnings.Add(location + " | " + ex.GetType().Name + ": " + ex.Message);
            }
        }
        return new Result(calls, named, changed, skipped, details.ToArray(), warnings.ToArray());
    }
}
