using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Text;

internal static class SafeReplacement
{
    internal sealed record Options(string Project, string[] Files, string? Apply, bool Diff, string? NamedMode);
    private sealed record Change(string Path, byte[] Before, byte[] After, TextChange[] Edits);

    internal static Options Parse(string[] args)
    {
        string? project = null, apply = null, namedMode = null;
        bool diff = false, preview = false, safe = false;
        var files = new List<string>();
        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--safe-get-object-value": safe = true; break;
                case "--named-arguments" when ++i < args.Length: namedMode = args[i]; break;
                case "--project" when ++i < args.Length: project = args[i]; break;
                case "--file" when ++i < args.Length: files.Add(args[i]); break;
                case "--apply" when ++i < args.Length: apply = args[i]; break;
                case "--preview": preview = true; break;
                case "--diff": diff = true; break;
                default: throw new ArgumentException("Unknown or incomplete option: " + args[i]);
            }
        }
        if (safe && namedMode != null) throw new ArgumentException("Select one replacement mode.");
        if (namedMode != null && namedMode is not ("add" or "check" or "remove"))
            throw new ArgumentException("Named argument mode must be add, check or remove.");
        if (namedMode == "check" && apply != null) throw new ArgumentException("Check is read-only.");
        if (project == null || preview && apply != null)
            throw new ArgumentException("Use replace --named-arguments add|check|remove or --safe-get-object-value with --project FILE.csproj [--file FILE] [--preview | --apply SHA256] [--diff].");
        return new Options(Path.GetFullPath(project), files.ToArray(), apply, diff, namedMode);
    }

    private static bool ReferenceClass(ITypeSymbol? type)
    {
        if (type is IArrayTypeSymbol) return true;
        if (type?.TypeKind is not (TypeKind.Class or TypeKind.Delegate)) return false;
        return type.SpecialType is not (SpecialType.System_Object or SpecialType.System_ValueType or SpecialType.System_Enum);
    }

    internal static bool SafeCast(InvocationExpressionSyntax call, SemanticModel model)
    {
        if (call.Parent is CastExpressionSyntax cast && cast.Expression == call)
            return ReferenceClass(model.GetTypeInfo(cast.Type).Type);

        if (call.Parent is not EqualsValueClauseSyntax equals ||
            equals.Parent is not VariableDeclaratorSyntax variable ||
            variable.Parent is not VariableDeclarationSyntax declaration || declaration.Variables.Count != 1 ||
            declaration.Parent is not LocalDeclarationStatementSyntax local ||
            local.Parent is not BlockSyntax block ||
            model.GetDeclaredSymbol(variable) is not ILocalSymbol symbol ||
            symbol.Type.SpecialType != SpecialType.System_Object)
            return false;

        int index = block.Statements.IndexOf(local);
        if (index < 0 || index + 1 >= block.Statements.Count ||
            block.Statements[index + 1] is not ReturnStatementSyntax { Expression: CastExpressionSyntax result } ||
            result.Expression is not IdentifierNameSyntax name ||
            !SymbolEqualityComparer.Default.Equals(model.GetSymbolInfo(name).Symbol, symbol))
            return false;
        return ReferenceClass(model.GetTypeInfo(result.Type).Type);
    }

    internal static int Run(Compilation compilation, Options options)
    {
        string root = Path.GetDirectoryName(options.Project)!;
        var utf8 = new UTF8Encoding(false, true);
        var requested = options.Files.Select(f => Path.GetFullPath(f, root)).ToHashSet(
            OperatingSystem.IsWindows() ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal);
        var seen = new HashSet<string>(requested.Comparer);
        var changes = new List<Change>();
        var replacements = new Dictionary<SyntaxTree, SourceText>();
        int total = 0, removed = 0;
        int named = 0, skipped = 0;
        var details = new List<string>();
        var warnings = new List<string>();
        foreach (var tree in compilation.SyntaxTrees)
        {
            if (string.IsNullOrEmpty(tree.FilePath)) continue;
            string path = Path.GetFullPath(tree.FilePath);
            string relative = Path.GetRelativePath(root, path);
            if (Path.IsPathRooted(relative) || relative == ".." || relative.StartsWith(".." + Path.DirectorySeparatorChar)) continue;
            if (requested.Count > 0 && !requested.Contains(path)) continue;
            if (requested.Contains(path)) seen.Add(path);
            if (path.EndsWith(".g.cs", StringComparison.OrdinalIgnoreCase) ||
                path.EndsWith(".g.i.cs", StringComparison.OrdinalIgnoreCase)) continue;

            var model = compilation.GetSemanticModel(tree);
            var text = tree.GetText();
            var edits = new List<TextChange>();
            if (options.NamedMode != null)
            {
                var result = NamedArguments.Plan(tree, model, options.NamedMode, edits);
                total += result.Calls;
                named += result.Named;
                removed += result.Changed;
                skipped += result.Skipped;
                details.AddRange(result.Details);
                warnings.AddRange(result.Warnings.Take(Math.Max(0, 10 - warnings.Count)));
            }
            else foreach (var call in tree.GetRoot().DescendantNodes().OfType<InvocationExpressionSyntax>())
            {
                string name = call.Expression switch
                {
                    MemberAccessExpressionSyntax access => access.Name.Identifier.ValueText,
                    SimpleNameSyntax simple => simple.Identifier.ValueText,
                    _ => ""
                };
                if (name != "GetObjectValue") continue;
                if (model.GetSymbolInfo(call).Symbol is not IMethodSymbol method ||
                    method.Name != "GetObjectValue" ||
                    method.ContainingType.ToDisplayString() != "System.Runtime.CompilerServices.RuntimeHelpers" ||
                    !method.IsStatic || method.Parameters.Length != 1)
                    continue;
                total++;
                if (call.ArgumentList.Arguments.Count != 1) continue;
                var argument = call.ArgumentList.Arguments[0];
                if (argument.NameColon != null || argument.RefKindKeyword.RawKind != 0 || !SafeCast(call, model)) continue;
                if (call.DescendantTrivia(descendIntoTrivia: true).Any(t =>
                    !argument.Expression.Span.Contains(t.Span) &&
                    !t.IsKind(Microsoft.CodeAnalysis.CSharp.SyntaxKind.WhitespaceTrivia) &&
                    !t.IsKind(Microsoft.CodeAnalysis.CSharp.SyntaxKind.EndOfLineTrivia))) continue;
                if (edits.Any(e => e.Span.OverlapsWith(call.Span))) continue;
                string value = text.ToString(argument.Expression.Span);
                string replacement = model.GetTypeInfo(argument.Expression).Type?.SpecialType == SpecialType.System_Object
                    ? "(" + value + ")" : "(object)(" + value + ")";
                edits.Add(new TextChange(call.Span, replacement));
            }
            if (edits.Count == 0) continue;
            byte[] before = File.ReadAllBytes(path);
            bool bom = before.AsSpan().StartsWith(Encoding.UTF8.Preamble);
            string original = utf8.GetString(before, bom ? 3 : 0, before.Length - (bom ? 3 : 0));
            if (original != text.ToString()) throw new InvalidOperationException("Source changed: " + relative);
            SourceText updated = text.WithChanges(edits);
            byte[] body = utf8.GetBytes(updated.ToString());
            byte[] after = bom ? Encoding.UTF8.Preamble.ToArray().Concat(body).ToArray() : body;
            changes.Add(new Change(path, before, after, edits.ToArray()));
            replacements.Add(tree, updated);
            if (options.NamedMode == null) removed += edits.Count;
        }
        foreach (string warning in warnings)
            Console.Error.WriteLine("C#: skipped named argument: " + warning);
        if (seen.Count != requested.Count)
            throw new ArgumentException("A requested file is outside the selected project or is not compiled.");
        if (changes.Count > 0)
        {
            Compilation updated = compilation;
            foreach (var pair in replacements)
                updated = updated.ReplaceSyntaxTree(pair.Key, pair.Key.WithChangedText(pair.Value));
            var errors = updated.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).Take(10).ToArray();
            if (errors.Length > 0)
                throw new InvalidOperationException("Compilation errors; no files written.\n" + string.Join("\n", errors.Select(e => e.ToString())));
        }
        var manifest = changes.OrderBy(c => c.Path, StringComparer.Ordinal).Select(c => new
        {
            Path = Path.GetRelativePath(root, c.Path).Replace('\\', '/'),
            Before = Convert.ToHexString(SHA256.HashData(c.Before)),
            After = Convert.ToHexString(SHA256.HashData(c.After))
        });
        string digest = Convert.ToHexString(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(manifest))).ToLowerInvariant();
        if (options.Apply != null && !string.Equals(options.Apply, digest, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("Preview mismatch. Run preview again.");
        if (options.Diff)
            foreach (var change in changes)
            {
                var source = SourceText.From(utf8.GetString(change.Before).TrimStart('\uFEFF'));
                foreach (var edit in change.Edits)
                    Console.WriteLine($"{Path.GetRelativePath(root, change.Path)}:{source.Lines.GetLinePosition(edit.Span.Start).Line + 1}: {source.ToString(edit.Span)} => {edit.NewText}");
            }
        if (options.Apply != null)
        {
            var written = new List<Change>();
            try
            {
                foreach (var change in changes)
                {
                    if (!File.ReadAllBytes(change.Path).SequenceEqual(change.Before))
                        throw new IOException("Source changed: " + change.Path);
                    written.Add(change);
                    File.WriteAllBytes(change.Path, change.After);
                }
            }
            catch
            {
                foreach (var change in written.AsEnumerable().Reverse())
                    File.WriteAllBytes(change.Path, change.Before);
                throw;
            }
        }
        if (options.NamedMode != null)
        {
            if (options.NamedMode == "check" || options.Diff)
                foreach (string detail in details) Console.WriteLine(detail);
            Console.WriteLine($"{(options.NamedMode == "check" ? "CHECK" : options.Apply == null ? "PREVIEW" : "APPLIED")} | Calls: {total} | Named: {named} | Changed: {removed} | Skipped: {skipped} | Files: {changes.Count}");
        }
        else Console.WriteLine($"{(options.Apply == null ? "PREVIEW" : "APPLIED")} | Files: {changes.Count} | Removed: {removed} | Remaining: {total - removed}");
        if (options.Apply == null && options.NamedMode != "check") Console.WriteLine("--apply " + digest);
        return 0;
    }
}
