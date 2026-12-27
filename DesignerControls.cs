using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Text;

internal static class DesignerControls
{
    internal sealed record Creation(string Class, string File, int Line, string Type, string Target,
        string Member, string Location, string Review);

    private sealed record Edit(SyntaxTree Tree, string Before, string After);

    public static Creation[] Find(Compilation compilation, string root)
    {
        var control = compilation.GetTypeByMetadataName("System.Windows.Forms.Control");
        if (control == null) return [];
        var results = new List<Creation>();
        foreach (var tree in compilation.SyntaxTrees.OrderBy(t => t.FilePath, StringComparer.Ordinal))
        {
            if (!tree.FilePath.EndsWith(".cs", StringComparison.OrdinalIgnoreCase)) continue;
            var model = compilation.GetSemanticModel(tree);
            foreach (var creation in tree.GetRoot().DescendantNodes().OfType<BaseObjectCreationExpressionSyntax>())
            {
                var declaration = creation.Ancestors().OfType<ClassDeclarationSyntax>().FirstOrDefault();
                if (declaration == null || !IsControl(model.GetDeclaredSymbol(declaration), control) ||
                    !IsControl(model.GetTypeInfo(creation).Type, control)) continue;
                var method = creation.Ancestors().OfType<MethodDeclarationSyntax>().FirstOrDefault();
                if (method?.Identifier.ValueText == "InitializeComponent" &&
                    method.ParameterList.Parameters.Count == 0) continue;

                string target = creation.Parent switch
                {
                    AssignmentExpressionSyntax assignment when assignment.Right == creation => assignment.Left.ToString(),
                    EqualsValueClauseSyntax { Parent: VariableDeclaratorSyntax variable } => variable.Identifier.Text,
                    _ => ""
                };
                results.Add(new Creation(model.GetDeclaredSymbol(declaration)?.ToDisplayString() ?? declaration.Identifier.Text,
                    Path.GetRelativePath(root, tree.FilePath).Replace('\\', '/'),
                    tree.GetLineSpan(creation.Span).StartLinePosition.Line + 1,
                    model.GetTypeInfo(creation).Type!.ToDisplayString(), target,
                    method?.Identifier.Text ?? creation.Ancestors().OfType<ConstructorDeclarationSyntax>().FirstOrDefault()?.Identifier.Text ?? "initializer",
                    tree.FilePath.EndsWith(".Designer.cs", StringComparison.OrdinalIgnoreCase) ? "DesignerOutsideInitializeComponent" : "Code",
                    creation.Parent switch
                    {
                        EqualsValueClauseSyntax { Parent: VariableDeclaratorSyntax } => "Review local lifetime and uses",
                        AssignmentExpressionSyntax a when model.GetSymbolInfo(a.Left).Symbol is IFieldSymbol => "Review with designer-move",
                        _ => "Review creation and ownership"
                    }));
            }
        }
        return results.ToArray();
    }

    private static bool IsControl(ITypeSymbol? type, INamedTypeSymbol control)
    {
        for (var current = type as INamedTypeSymbol; current != null; current = current.BaseType)
            if (SymbolEqualityComparer.Default.Equals(current, control)) return true;
        return false;
    }

    public static int Move(Compilation compilation, string root, string[] args, bool hasErrors)
    {
        if (args.Length != 1 && (args.Length != 3 || args[1] != "--apply"))
            throw new InvalidOperationException("Usage: designer-move Fully.Qualified.Form [--apply SHA256]");
        if (hasErrors) throw new InvalidOperationException("Resolve compiler and workspace errors before moving controls.");
        var form = compilation.GetTypeByMetadataName(args[0])
            ?? throw new InvalidOperationException("Form type not found: " + args[0]);
        var control = compilation.GetTypeByMetadataName("System.Windows.Forms.Control")
            ?? throw new InvalidOperationException("System.Windows.Forms.Control was not resolved.");
        if (!IsControl(form, control)) throw new InvalidOperationException("Target is not a WinForms control.");
        var declarations = form.DeclaringSyntaxReferences.Select(r => r.GetSyntax()).OfType<ClassDeclarationSyntax>().ToArray();
        if (declarations.Length != 2 || declarations.Any(d => d.Parent is ClassDeclarationSyntax))
            throw new InvalidOperationException("Move requires one code class and one separate Designer partial class.");
        var designer = declarations.SingleOrDefault(d => d.SyntaxTree.FilePath.EndsWith(".Designer.cs", StringComparison.OrdinalIgnoreCase))
            ?? throw new InvalidOperationException("Separate Designer.cs class not found.");
        var code = declarations.Single(d => d != designer);
        var init = designer.Members.OfType<MethodDeclarationSyntax>().SingleOrDefault(m =>
            m.Identifier.ValueText == "InitializeComponent" && m.ParameterList.Parameters.Count == 0 && m.Body != null)
            ?? throw new InvalidOperationException("Designer InitializeComponent body not found.");
        if (init.Body!.DescendantNodes().Any(n => n is ReturnStatementSyntax or GotoStatementSyntax))
            throw new InvalidOperationException("InitializeComponent contains early control flow requiring review.");
        var constructors = code.Members.OfType<ConstructorDeclarationSyntax>()
            .Where(c => !c.Modifiers.Any(SyntaxKind.StaticKeyword)).ToArray();
        if (constructors.Length != 1 || form.InstanceConstructors.Count(c => !c.IsImplicitlyDeclared) != 1 ||
            constructors[0].ParameterList.Parameters.Count != 0 ||
            constructors[0].Initializer != null || constructors[0].Body == null)
            throw new InvalidOperationException("Move requires one parameterless constructor without chaining.");
        var statements = constructors[0].Body!.Statements;
        if (statements.Count < 3 || statements[0] is not ExpressionStatementSyntax first ||
            first.Expression is not InvocationExpressionSyntax call || call.ArgumentList.Arguments.Count != 0 ||
            call.Expression is not IdentifierNameSyntax name || name.Identifier.ValueText != "InitializeComponent")
            throw new InvalidOperationException("Constructor must start with InitializeComponent followed by one control setup.");

        var model = compilation.GetSemanticModel(code.SyntaxTree);
        if (model.GetSymbolInfo(call).Symbol is not IMethodSymbol initSymbol ||
            !SymbolEqualityComparer.Default.Equals(initSymbol, compilation.GetSemanticModel(designer.SyntaxTree).GetDeclaredSymbol(init)))
            throw new InvalidOperationException("InitializeComponent could not be resolved.");
        if (statements[1] is not ExpressionStatementSyntax start ||
            start.Expression is not AssignmentExpressionSyntax creationAssignment ||
            !creationAssignment.IsKind(SyntaxKind.SimpleAssignmentExpression) ||
            !IsSimpleCreation(creationAssignment.Right) ||
            model.GetSymbolInfo(creationAssignment.Left).Symbol is not IFieldSymbol field ||
            !IsThisField(creationAssignment.Left, model, field) ||
            field.IsStatic || field.DeclaredAccessibility != Accessibility.Private ||
            !SymbolEqualityComparer.Default.Equals(field.ContainingType, form) ||
            !IsControl(model.GetTypeInfo(creationAssignment.Right).Type, control) ||
            !SymbolEqualityComparer.Default.Equals(field.Type, model.GetTypeInfo(creationAssignment.Right).Type))
            throw new InvalidOperationException("Setup must start with a private control field and a parameterless creation.");
        var fieldSyntax = field.DeclaringSyntaxReferences.Single().GetSyntax().Parent?.Parent as FieldDeclarationSyntax;
        if (fieldSyntax == null || fieldSyntax.SyntaxTree != code.SyntaxTree ||
            fieldSyntax.Declaration.Variables.Count != 1 || fieldSyntax.Declaration.Variables[0].Initializer != null ||
            fieldSyntax.AttributeLists.Count != 0 || fieldSyntax.Modifiers.Any(m => !m.IsKind(SyntaxKind.PrivateKeyword)))
            throw new InvalidOperationException("Field must be a single private declaration without an initializer.");

        string identifier = fieldSyntax.Declaration.Variables[0].Identifier.Text;
        string type = field.Type.ToDisplayString(SymbolDisplayFormat.FullyQualifiedFormat);
        var moved = new List<string> { $"this.{identifier} = new {type}();" };
        bool added = false;
        foreach (var statement in statements.Skip(2))
        {
            if (added || statement is not ExpressionStatementSyntax expression)
                throw new InvalidOperationException("Only property assignments followed by Controls.Add are supported.");
            if (expression.Expression is AssignmentExpressionSyntax assignment &&
                assignment.IsKind(SyntaxKind.SimpleAssignmentExpression) &&
                assignment.Left is MemberAccessExpressionSyntax property &&
                IsThisField(property.Expression, model, field) &&
                model.GetSymbolInfo(property).Symbol is IPropertySymbol { IsStatic: false } &&
                IsLiteral(assignment.Right))
            {
                moved.Add($"this.{identifier}.{property.Name} = {assignment.Right};");
                continue;
            }
            if (expression.Expression is InvocationExpressionSyntax add &&
                add.Expression is MemberAccessExpressionSyntax { Name.Identifier.ValueText: "Add", Expression: var receiver } &&
                model.GetSymbolInfo(receiver).Symbol is IPropertySymbol { Name: "Controls" } controls &&
                SymbolEqualityComparer.Default.Equals(controls.ContainingType, control) &&
                (receiver is IdentifierNameSyntax || receiver is MemberAccessExpressionSyntax { Expression: ThisExpressionSyntax }) &&
                model.GetSymbolInfo(add).Symbol is IMethodSymbol { Name: "Add" } &&
                add.ArgumentList.Arguments.Count == 1 &&
                IsThisField(add.ArgumentList.Arguments[0].Expression, model, field))
            {
                moved.Add($"this.Controls.Add(this.{identifier});");
                added = true;
                continue;
            }
            throw new InvalidOperationException("Setup contains an operation requiring manual review.");
        }
        if (!added) throw new InvalidOperationException("Control must be added to the form's Controls collection.");

        var codeText = code.SyntaxTree.GetText();
        var designerText = designer.SyntaxTree.GetText();
        var removals = statements.Skip(1).ToArray();
        return WriteMove(compilation, root, args, code, designer, init, fieldSyntax, removals, moved, type, identifier, codeText, designerText);
    }

    private static bool IsSimpleCreation(ExpressionSyntax expression) => expression switch
    {
        ObjectCreationExpressionSyntax c => c.ArgumentList?.Arguments.Count == 0 && c.Initializer == null,
        ImplicitObjectCreationExpressionSyntax c => c.ArgumentList.Arguments.Count == 0 && c.Initializer == null,
        _ => false
    };

    private static bool IsThisField(ExpressionSyntax expression, SemanticModel model, IFieldSymbol field) =>
        (expression is IdentifierNameSyntax ||
         expression is MemberAccessExpressionSyntax { Expression: ThisExpressionSyntax }) &&
        SymbolEqualityComparer.Default.Equals(model.GetSymbolInfo(expression).Symbol, field);

    private static bool IsLiteral(ExpressionSyntax expression) =>
        expression is LiteralExpressionSyntax ||
        expression is PrefixUnaryExpressionSyntax unary &&
        (unary.IsKind(SyntaxKind.UnaryMinusExpression) || unary.IsKind(SyntaxKind.UnaryPlusExpression)) &&
        unary.Operand is LiteralExpressionSyntax;

    private static int WriteMove(Compilation compilation, string root, string[] args, ClassDeclarationSyntax code,
        ClassDeclarationSyntax designer, MethodDeclarationSyntax init, FieldDeclarationSyntax field,
        StatementSyntax[] statements, List<string> moved, string type, string identifier,
        SourceText codeText, SourceText designerText)
    {
        string newline = designerText.ToString().Contains("\r\n") ? "\r\n" : "\n";
        TextSpan WholeLine(SyntaxNode node, SourceText source)
        {
            var first = source.Lines.GetLineFromPosition(node.SpanStart);
            var last = source.Lines.GetLineFromPosition(node.Span.End);
            if (first.ToString().Trim() != node.ToString() || first.LineNumber != last.LineNumber ||
                node.DescendantTrivia().Any(t => !t.IsKind(SyntaxKind.WhitespaceTrivia) && !t.IsKind(SyntaxKind.EndOfLineTrivia)))
                throw new InvalidOperationException("Moved declarations and statements must occupy single lines without comments.");
            return TextSpan.FromBounds(first.Start, first.EndIncludingLineBreak);
        }
        int InsertionLine(SyntaxToken brace)
        {
            var line = designerText.Lines.GetLineFromPosition(brace.SpanStart);
            if (line.ToString().Trim() != "}") throw new InvalidOperationException("Closing braces must occupy separate lines.");
            return line.Start;
        }
        string Indent(SyntaxToken brace)
        {
            var line = designerText.Lines.GetLineFromPosition(brace.SpanStart).ToString();
            return line[..(line.Length - line.TrimStart().Length)] + "    ";
        }
        var changes = statements.Select(s => new TextChange(WholeLine(s, codeText), ""))
            .Append(new TextChange(WholeLine(field, codeText), "")).OrderBy(c => c.Span.Start).ToArray();
        string body = string.Concat(moved.Select(s => Indent(init.Body!.CloseBraceToken) + s + newline));
        string declaration = Indent(designer.CloseBraceToken) + $"private {type} {identifier};" + newline;
        var insertions = new[]
        {
            new TextChange(new TextSpan(InsertionLine(init.Body!.CloseBraceToken), 0), body),
            new TextChange(new TextSpan(InsertionLine(designer.CloseBraceToken), 0), declaration)
        }.OrderBy(c => c.Span.Start);
        var newCode = codeText.WithChanges(changes);
        var newDesigner = designerText.WithChanges(insertions);
        var codeTree = code.SyntaxTree.WithChangedText(newCode);
        var designerTree = designer.SyntaxTree.WithChangedText(newDesigner);
        var updated = compilation.ReplaceSyntaxTree(code.SyntaxTree, codeTree).ReplaceSyntaxTree(designer.SyntaxTree, designerTree);
        var errors = updated.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).ToArray();
        if (errors.Length > 0)
            throw new InvalidOperationException("Move does not compile: " + string.Join(" | ", errors.Take(5).Select(d => d.ToString())));

        var edits = new[]
        {
            new Edit(code.SyntaxTree, codeText.ToString(), newCode.ToString()),
            new Edit(designer.SyntaxTree, designerText.ToString(), newDesigner.ToString())
        };
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        foreach (var edit in edits)
        {
            hash.AppendData(Encoding.UTF8.GetBytes(edit.Tree.FilePath + "\0" + edit.Before + "\0" + edit.After + "\0"));
        }
        string fingerprint = Convert.ToHexString(hash.GetHashAndReset()).ToLowerInvariant();
        if (args.Length == 1)
        {
            Console.WriteLine(JsonSerializer.Serialize(new { Preview = true, SHA256 = fingerprint,
                Files = edits.Select(e => Path.GetRelativePath(root, e.Tree.FilePath).Replace('\\', '/')), Statements = moved }));
            return 0;
        }
        if (!string.Equals(args[2], fingerprint, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("Preview hash changed. Run preview again.");
        var outputs = edits.Select(e =>
        {
            byte[] bytes = File.ReadAllBytes(e.Tree.FilePath);
            bool bom = bytes.AsSpan().StartsWith(Encoding.UTF8.Preamble);
            var utf8 = new UTF8Encoding(bom, true);
            string original = utf8.GetString(bytes, bom ? 3 : 0, bytes.Length - (bom ? 3 : 0));
            if (original != e.Before) throw new InvalidOperationException("Source changed: " + e.Tree.FilePath);
            return (Path: e.Tree.FilePath, Original: bytes, Updated: utf8.GetPreamble().Concat(utf8.GetBytes(e.After)).ToArray());
        }).ToArray();
        int written = 0;
        try
        {
            foreach (var output in outputs)
            {
                written++;
                File.WriteAllBytes(output.Path, output.Updated);
            }
        }
        catch
        {
            foreach (var output in outputs.Take(written)) File.WriteAllBytes(output.Path, output.Original);
            throw;
        }
        Console.WriteLine(JsonSerializer.Serialize(new { Preview = false, SHA256 = fingerprint,
            Files = edits.Select(e => Path.GetRelativePath(root, e.Tree.FilePath).Replace('\\', '/')) }));
        return 0;
    }
}
