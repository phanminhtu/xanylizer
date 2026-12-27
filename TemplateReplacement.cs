using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Text;

internal static class TemplateReplacement
{
    internal sealed record Options(string Rule, string Project, string[] Paths, string[] Directories, string? Apply, bool Diff);
    private sealed record Change(string Path, byte[] Before, byte[] After, TextChange[] Edits);
    private sealed record Candidate(LocalDeclarationStatementSyntax Statement, VariableDeclaratorSyntax Variable,
        ExpressionSyntax Creation, ITypeSymbol Type, string? SkipReason);

    internal static int Run(Compilation compilation, Options options)
    {
        string root = Path.GetDirectoryName(options.Project)!;
        var comparer = OperatingSystem.IsWindows() ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal;
        var requested = options.Paths.Select(p => Path.GetFullPath(p, root)).ToHashSet(comparer);
        var directories = options.Directories.Select(p => Path.GetFullPath(p, root)).ToArray();
        var seen = new HashSet<string>(comparer);
        var changes = new List<Change>();
        var replacements = new Dictionary<SyntaxTree, SourceText>();
        var handledCreations = new HashSet<SyntaxNode>();
        var skipped = new Dictionary<string, int>(StringComparer.Ordinal);
        int converted = 0;

        foreach (var tree in compilation.SyntaxTrees)
        {
            if (string.IsNullOrEmpty(tree.FilePath)) continue;
            string path = Path.GetFullPath(tree.FilePath);
            string relative = Path.GetRelativePath(root, path);
            if (Path.IsPathRooted(relative) || relative == ".." || relative.StartsWith(".." + Path.DirectorySeparatorChar)) continue;
            bool inDirectory = directories.Any(directory =>
            {
                string rel = Path.GetRelativePath(directory, path);
                return !Path.IsPathRooted(rel) && rel != ".." && !rel.StartsWith(".." + Path.DirectorySeparatorChar);
            });
            if ((requested.Count > 0 || directories.Length > 0) && !requested.Contains(path) && !inDirectory) continue;
            if (requested.Contains(path)) seen.Add(path);
            if (path.EndsWith(".g.cs", StringComparison.OrdinalIgnoreCase) || path.EndsWith(".g.i.cs", StringComparison.OrdinalIgnoreCase)) continue;

            var model = compilation.GetSemanticModel(tree);
            var text = tree.GetText();
            var edits = new List<TextChange>();
            foreach (var statement in tree.GetRoot().DescendantNodes().OfType<LocalDeclarationStatementSyntax>())
            {
                if (statement.Declaration.Variables.Count != 1) continue;
                var variable = statement.Declaration.Variables[0];
                if (variable.Initializer?.Value is not (ObjectCreationExpressionSyntax or ImplicitObjectCreationExpressionSyntax)) continue;
                if (variable.Initializer.Value is not ExpressionSyntax creation) continue;
                var initializer = creation switch
                {
                    ObjectCreationExpressionSyntax explicitCreation => explicitCreation.Initializer,
                    ImplicitObjectCreationExpressionSyntax implicitCreation => implicitCreation.Initializer,
                    _ => null
                };
                if (initializer == null) continue;
                handledCreations.Add(creation);

                string? reason = null;
                ITypeSymbol? type = model.GetDeclaredSymbol(variable) is ILocalSymbol local ? local.Type : model.GetTypeInfo(creation).Type;
                if (type == null || type.TypeKind == TypeKind.Error) reason = "unresolved type";
                else if (type.TypeKind is not (TypeKind.Class or TypeKind.Struct)) reason = "unsupported object type";
                else if (model.GetTypeInfo(creation).Type is not ITypeSymbol createdType || !SymbolEqualityComparer.Default.Equals(type, createdType)) reason = "created type differs from local type";
                else if (variable.Initializer.Value.DescendantNodes().Any(n => n is AnonymousObjectCreationExpressionSyntax || n is WithExpressionSyntax)) reason = "nested or anonymous/with initializer";
                else if (statement.Parent is not BlockSyntax block) reason = "declaration cannot expand inside this statement";
                else if (initializer.Expressions.Any(e => e is not AssignmentExpressionSyntax { RawKind: (int)SyntaxKind.SimpleAssignmentExpression, Left: IdentifierNameSyntax })) reason = "collection or nested initializer";
                else if (initializer.Expressions.Any(e => e.DescendantNodes().Any(n => n is InitializerExpressionSyntax))) reason = "nested initializer";
                else if (initializer.Expressions.Any(e => model.GetSymbolInfo(((AssignmentExpressionSyntax)e).Left).Symbol is not IPropertySymbol)) reason = "unresolved property";
                else if (initializer.Expressions.Any(e =>
                {
                    var property = (IPropertySymbol)model.GetSymbolInfo(((AssignmentExpressionSyntax)e).Left).Symbol!;
                    return property.IsIndexer || property.SetMethod == null || property.SetMethod.IsInitOnly || property.IsRequired;
                })) reason = "required or init-only property";
                else if (initializer.DescendantTrivia(descendIntoTrivia: true).Any(t =>
                    (t.IsKind(SyntaxKind.SingleLineCommentTrivia) || t.IsKind(SyntaxKind.MultiLineCommentTrivia) || t.IsKind(SyntaxKind.SingleLineDocumentationCommentTrivia) || t.IsKind(SyntaxKind.MultiLineDocumentationCommentTrivia)) &&
                    !initializer.Expressions.OfType<AssignmentExpressionSyntax>().Any(e => e.Right.Span.Contains(t.Span)))) reason = "comment cannot be preserved safely";
                else if (variable.Initializer.Value.DescendantNodesAndSelf().Any(n => n is ObjectCreationExpressionSyntax nested && nested != creation && nested.Initializer != null)) reason = "nested object initializer";

                if (reason != null)
                {
                    skipped[reason] = skipped.GetValueOrDefault(reason) + 1;
                    continue;
                }

                string newline = text.ToString().Contains("\r\n", StringComparison.Ordinal) ? "\r\n" : "\n";
                int lineStart = text.Lines.GetLineFromPosition(statement.SpanStart).Start;
                string indent = text.ToString(TextSpan.FromBounds(lineStart, statement.SpanStart));
                string declaredType = text.ToString(statement.Declaration.Type.Span);
                string creationType = creation is ObjectCreationExpressionSyntax typed ? text.ToString(typed.Type.Span) : declaredType;
                var args = creation switch
                {
                    ObjectCreationExpressionSyntax constructed => constructed.ArgumentList?.ToString() ?? "()",
                    ImplicitObjectCreationExpressionSyntax implicitCreation => implicitCreation.ArgumentList?.ToString() ?? "()",
                    _ => "()"
                };
                string name = variable.Identifier.Text;
                var lines = new List<string> { $"{declaredType} {name} = new {creationType}{args};" };
                foreach (var expression in initializer.Expressions.Cast<AssignmentExpressionSyntax>())
                    lines.Add($"{indent}{name}.{text.ToString(expression.Left.Span)} = {text.ToString(expression.Right.Span)};");
                string replacement = string.Join(newline, lines);
                edits.Add(new TextChange(statement.Span, replacement));
                converted++;
            }
            foreach (var creation in tree.GetRoot().DescendantNodes().Where(n =>
                n is ObjectCreationExpressionSyntax { Initializer: not null } or ImplicitObjectCreationExpressionSyntax { Initializer: not null }))
            {
                if (handledCreations.Contains(creation)) continue;
                string reason = creation.Ancestors().Any(a => a is FieldDeclarationSyntax or PropertyDeclarationSyntax)
                    ? "field/property initializer requires structural change"
                    : "object creation is not a direct local initializer";
                skipped[reason] = skipped.GetValueOrDefault(reason) + 1;
            }
            if (edits.Count == 0) continue;
            byte[] before = File.ReadAllBytes(path);
            bool bom = before.AsSpan().StartsWith(Encoding.UTF8.Preamble);
            var utf8 = new UTF8Encoding(false, true);
            string original = utf8.GetString(before, bom ? 3 : 0, before.Length - (bom ? 3 : 0));
            if (original != text.ToString()) throw new InvalidOperationException("Source changed: " + relative);
            SourceText updated = text.WithChanges(edits);
            byte[] body = utf8.GetBytes(updated.ToString());
            byte[] after = bom ? Encoding.UTF8.Preamble.ToArray().Concat(body).ToArray() : body;
            changes.Add(new Change(path, before, after, edits.ToArray()));
            replacements.Add(tree, updated);
        }
        if (seen.Count != requested.Count)
            throw new ArgumentException("A requested file or directory is outside the selected project or contains no compiled C# files.");
        foreach (string directory in directories)
        {
            string relative = Path.GetRelativePath(root, directory);
            if (!Directory.Exists(directory) || Path.IsPathRooted(relative) || relative == ".." || relative.StartsWith(".." + Path.DirectorySeparatorChar))
                throw new ArgumentException("A requested directory is outside the selected project or does not exist: " + directory);
        }

        if (changes.Count > 0)
        {
            Compilation updated = compilation;
            foreach (var pair in replacements) updated = updated.ReplaceSyntaxTree(pair.Key, pair.Key.WithChangedText(pair.Value));
            var errors = updated.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).Take(10).ToArray();
            if (errors.Length > 0) throw new InvalidOperationException("Compilation errors; no files written.\n" + string.Join("\n", errors.Select(e => e.ToString())));
        }

        var manifest = changes.OrderBy(c => c.Path, StringComparer.Ordinal).Select(c => new
        {
            Path = Path.GetRelativePath(root, c.Path).Replace('\\', '/'),
            Before = Convert.ToHexString(SHA256.HashData(c.Before)), After = Convert.ToHexString(SHA256.HashData(c.After))
        });
        string digest = Convert.ToHexString(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(manifest))).ToLowerInvariant();
        if (options.Apply != null && !string.Equals(options.Apply, digest, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("Preview mismatch. Run preview again.");
        if (options.Diff)
            foreach (var change in changes)
            {
                var source = SourceText.From(new UTF8Encoding(false, true).GetString(change.Before).TrimStart('\uFEFF'));
                Console.WriteLine($"--- {Path.GetRelativePath(root, change.Path)}");
                foreach (var edit in change.Edits)
                {
                    int line = source.Lines.GetLinePosition(edit.Span.Start).Line + 1;
                    Console.WriteLine($"@@ line {line} @@\n-{source.ToString(edit.Span)}\n+{edit.NewText}");
                }
            }
        if (options.Apply != null)
        {
            var written = new List<Change>();
            try
            {
                foreach (var change in changes)
                {
                    if (!File.ReadAllBytes(change.Path).SequenceEqual(change.Before)) throw new IOException("Source changed: " + change.Path);
                    written.Add(change);
                    File.WriteAllBytes(change.Path, change.After);
                }
            }
            catch
            {
                foreach (var change in written.AsEnumerable().Reverse()) File.WriteAllBytes(change.Path, change.Before);
                throw;
            }
        }
        Console.WriteLine($"{(options.Apply == null ? "PREVIEW" : "APPLIED")} | Files: {changes.Count} | Positions: {converted} | Skipped: {skipped.Values.Sum()}");
        foreach (var item in skipped.OrderBy(x => x.Key, StringComparer.Ordinal)) Console.WriteLine($"Skipped ({item.Key}): {item.Value}");
        if (options.Apply == null) Console.WriteLine("--apply " + digest);
        return 0;
    }

    internal static Options Parse(string[] args)
    {
        if (args.Length == 1 && args[0] == "--list-rules")
        {
            Console.WriteLine("ObjectInitializerToAssignments");
            return new Options("", "", [], [], null, false);
        }
        string? rule = null, project = null, apply = null;
        bool preview = false, diff = false;
        var paths = new List<string>();
        var directories = new List<string>();
        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--template-rule" when ++i < args.Length: rule = args[i]; break;
                case "--project" when ++i < args.Length: project = args[i]; break;
                case "--file" when ++i < args.Length: paths.Add(args[i]); break;
                case "--directory" when ++i < args.Length: directories.Add(args[i]); break;
                case "--apply" when ++i < args.Length: apply = args[i]; break;
                case "--preview": preview = true; break;
                case "--diff": diff = true; break;
                default: throw new ArgumentException("Unknown or incomplete option: " + args[i]);
            }
        }
        if (rule != "ObjectInitializerToAssignments" || project == null || preview && apply != null || paths.Count > 0 && directories.Count > 0)
            throw new ArgumentException("Use replace --template-rule ObjectInitializerToAssignments --project FILE.csproj [--file FILE | --directory DIR] [--preview | --apply SHA256] [--diff]. Use --list-rules to list rules.");
        return new Options(rule, Path.GetFullPath(project), paths.ToArray(), directories.ToArray(), apply, diff);
    }
}
