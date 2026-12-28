using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;
using Microsoft.CodeAnalysis.Text;

internal static class NamedArguments
{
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
