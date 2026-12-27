using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

// Static designer evidence; never executes target code.
internal static class DesignerMining
{
    private sealed record Operation(int Line, string Kind, string Target, string Value);
    private sealed record Designer(string Name, string? BaseType, string File, int Line,
        string[] Declarations, Operation[] Operations, string[] Unsupported, bool HasResourceFile);

    public static int Write(Compilation compilation, string root, string project,
        string[] workspaceDiagnostics, Array compilerErrors, IndexSourceState state)
    {
        var designers = new List<Designer>();
        var control = compilation.GetTypeByMetadataName("System.Windows.Forms.Control");
        foreach (var tree in compilation.SyntaxTrees.OrderBy(t => t.FilePath, StringComparer.Ordinal))
        {
            bool separate = tree.FilePath.EndsWith(".Designer.cs", StringComparison.OrdinalIgnoreCase);
            if (!separate && (control == null || !tree.FilePath.EndsWith(".cs", StringComparison.OrdinalIgnoreCase))) continue;
            SemanticModel? model = null;
            foreach (var method in tree.GetRoot().DescendantNodes().OfType<MethodDeclarationSyntax>())
            {
                if (method.Identifier.ValueText != "InitializeComponent" || method.Body == null ||
                    method.Parent is not ClassDeclarationSyntax declaration) continue;
                model ??= compilation.GetSemanticModel(tree);
                var symbol = model.GetDeclaredSymbol(declaration);
                if (!separate && (method.ParameterList.Parameters.Count != 0 ||
                    method.Modifiers.Any(token => token.IsKind(SyntaxKind.StaticKeyword)) ||
                    method.ReturnType is not PredefinedTypeSyntax result || !result.Keyword.IsKind(SyntaxKind.VoidKeyword) ||
                    !DerivesFromControl(symbol, control))) continue;
                var operations = new List<Operation>();
                var unsupported = new List<string>();
                foreach (var statement in method.Body.Statements)
                {
                    int line = tree.GetLineSpan(statement.Span).StartLinePosition.Line + 1;
                    if (statement is ExpressionStatementSyntax expression)
                    {
                        if (expression.Expression is AssignmentExpressionSyntax assignment)
                        {
                            string kind = assignment.IsKind(SyntaxKind.AddAssignmentExpression) ? "SubscriptionCandidate" :
                                assignment.Right is ObjectCreationExpressionSyntax or ImplicitObjectCreationExpressionSyntax ? "Creation" :
                                assignment.IsKind(SyntaxKind.SimpleAssignmentExpression) ? "Assignment" : "OtherAssignment";
                            operations.Add(new Operation(line, kind, NormalizeTarget(assignment.Left), assignment.Right.ToString()));
                            continue;
                        }
                        if (expression.Expression is InvocationExpressionSyntax invocation)
                        {
                            operations.Add(new Operation(line, "Invocation", NormalizeTarget(invocation.Expression),
                                invocation.ArgumentList.ToString()));
                            continue;
                        }
                    }
                    if (statement is LocalDeclarationStatementSyntax)
                    {
                        operations.Add(new Operation(line, "LocalDeclaration", "", statement.ToString()));
                        continue;
                    }
                    unsupported.Add(line + ": " + statement.Kind());
                }
                string file = Path.GetRelativePath(root, tree.FilePath).Replace('\\', '/');
                string resource = separate ? tree.FilePath[..^".Designer.cs".Length] + ".resx"
                    : Path.ChangeExtension(tree.FilePath, ".resx");
                var declarations = symbol?.DeclaringSyntaxReferences.Select(r => Path.GetRelativePath(root, r.SyntaxTree.FilePath).Replace('\\', '/'))
                    .Distinct().Order(StringComparer.Ordinal).ToArray() ?? [file];
                designers.Add(new Designer(symbol?.ToDisplayString() ?? declaration.Identifier.ValueText,
                    symbol?.BaseType?.ToDisplayString(), file, tree.GetLineSpan(method.Span).StartLinePosition.Line + 1,
                    declarations, operations.ToArray(), unsupported.ToArray(), File.Exists(resource)));
            }
        }

        var groups = designers.GroupBy(d => JsonSerializer.Serialize(new
        {
            d.BaseType,
            Shape = d.Operations.Select(o => new
            {
                o.Kind,
                Member = o.Target.Split('.').Last(),
                Type = o.Kind == "Creation" ? (SyntaxFactory.ParseExpression(o.Value) as ObjectCreationExpressionSyntax)?.Type.ToString() : null
            })
        })).Where(g => g.Count() >= 2).OrderByDescending(g => g.Count())
            .Select(g => new { Count = g.Count(), BaseType = g.First().BaseType,
                Representative = g.First().File, Members = g.Select(d => d.Name).ToArray(),
                Files = g.Select(d => d.File).ToArray() }).ToArray();

        var conventions = designers.SelectMany(d => d.Operations
            .Where(o => o.Kind == "Assignment" || (o.Kind == "Creation" && o.Target.Contains('.')))
            .Select(o => new { d.Name, Property = o.Target.Split('.').Last(), o.Value }))
            .GroupBy(o => o.Property, StringComparer.Ordinal)
            .Select(g => new { Property = g.Key, Assignments = g.Count(),
                Forms = g.Select(o => o.Name).Distinct().Count(),
                Values = g.GroupBy(o => o.Value, StringComparer.Ordinal).OrderByDescending(v => v.Count())
                    .ThenBy(v => v.Key, StringComparer.Ordinal).Take(10)
                    .Select(v => new { Value = v.Key, Count = v.Count() }).ToArray() })
            .OrderByDescending(g => g.Assignments).ThenBy(g => g.Property, StringComparer.Ordinal).ToArray();

        if (state != IndexV2.GetStateSource(root))
            throw new InvalidOperationException("Source state changed during designer analysis. Run again.");
        string folder = Path.Combine(root, "analysis-out", "designer");
        Directory.CreateDirectory(folder);
        string output = Path.Combine(folder, "index.json");
        string temp = output + "." + Guid.NewGuid().ToString("N") + ".tmp";
        var report = new
        {
            Format = 1, SourceCommit = state.Commit, SourceFingerprint = state.Fingerprint,
            IsDirty = state.IsDirty, Project = project, AnalysisLevel = "DesignerSyntaxCandidates",
            WorkspaceDiagnostics = workspaceDiagnostics, CompilerErrors = compilerErrors,
            ControlTypeResolved = control != null, ControlsOutsideInitializeComponent = DesignerControls.Find(compilation, root),
            DesignerCount = designers.Count, Designers = designers, Groups = groups, Conventions = conventions
        };
        using (var stream = File.Create(temp))
            JsonSerializer.Serialize(stream, report);
        File.Move(temp, output, true);
        Console.WriteLine(output);
        return compilerErrors.Length > 0 || workspaceDiagnostics.Length > 0 ? 1 : 0;
    }

    private static bool DerivesFromControl(INamedTypeSymbol? symbol, INamedTypeSymbol? control)
    {
        if (control == null) return false;
        for (var type = symbol?.BaseType; type != null && type.TypeKind != TypeKind.Error; type = type.BaseType)
            if (SymbolEqualityComparer.Default.Equals(type, control)) return true;
        return false;
    }

    private static string NormalizeTarget(ExpressionSyntax expression)
    {
        string text = expression.WithoutTrivia().ToString();
        return text.StartsWith("this.", StringComparison.Ordinal) ? text[5..] : text;
    }
}
