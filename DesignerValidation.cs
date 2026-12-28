using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.Text;

internal static class DesignerValidation
{
    internal sealed record FilePlan(string Path, string Before, string After);
    internal sealed record Plan(FilePlan[] Files, string CompilationFingerprint);

    internal static int Run(Compilation compilation, string root, string[] args, bool hasErrors)
    {
        if (args.Length != 2 || args[0] != "--plan")
            throw new ArgumentException("Use designer-validate --plan FILE.");
        if (hasErrors) throw new InvalidOperationException("Resolve compiler and workspace errors before validating.");
        var plan = JsonSerializer.Deserialize<Plan>(File.ReadAllBytes(args[1]))
            ?? throw new InvalidOperationException("Invalid designer plan.");
        if (string.IsNullOrEmpty(plan.CompilationFingerprint) ||
            !IndexV2.FingerprintCompilation(root, compilation).Equals(plan.CompilationFingerprint, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("Compilation changed since indexing. Regenerate the index.");
        if (plan.Files.Length != 2) throw new InvalidOperationException("Expected two designer files.");
        var paths = new HashSet<string>(OperatingSystem.IsWindows() ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal);
        var trees = compilation.SyntaxTrees.Where(t => !string.IsNullOrEmpty(t.FilePath))
            .ToDictionary(t => Path.GetFullPath(t.FilePath), paths.Comparer);
        var updated = compilation;
        var utf8 = new UTF8Encoding(false, true);
        foreach (var file in plan.Files)
        {
            string path = Path.GetFullPath(file.Path, root);
            string relative = Path.GetRelativePath(root, path);
            if (Path.IsPathRooted(file.Path) || relative == ".." ||
                relative.StartsWith(".." + Path.DirectorySeparatorChar) || !paths.Add(path) ||
                !trees.TryGetValue(path, out var tree))
                throw new InvalidOperationException("Invalid or uncompiled source: " + file.Path);
            byte[] before = File.ReadAllBytes(path);
            if (!Convert.ToHexString(SHA256.HashData(before)).Equals(file.Before, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("Source changed: " + file.Path);
            bool bom = before.AsSpan().StartsWith(Encoding.UTF8.Preamble);
            string original = utf8.GetString(before, bom ? 3 : 0, before.Length - (bom ? 3 : 0));
            if (original != tree.GetText().ToString()) throw new InvalidOperationException("Compilation source changed: " + file.Path);
            byte[] after = Convert.FromBase64String(file.After);
            bool afterBom = after.AsSpan().StartsWith(Encoding.UTF8.Preamble);
            if (afterBom != bom) throw new InvalidOperationException("Encoding changed: " + file.Path);
            string replacement = utf8.GetString(after, afterBom ? 3 : 0, after.Length - (afterBom ? 3 : 0));
            updated = updated.ReplaceSyntaxTree(tree, tree.WithChangedText(SourceText.From(replacement, Encoding.UTF8)));
        }
        var errors = updated.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).Take(10).ToArray();
        if (errors.Length > 0)
            throw new InvalidOperationException("Move does not compile: " + string.Join(" | ", errors.Select(d => d.ToString())));
        Console.WriteLine(JsonSerializer.Serialize(new { Valid = true }));
        return 0;
    }
}
