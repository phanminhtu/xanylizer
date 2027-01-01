using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.CodeAnalysis;

internal sealed record IndexSymbol(string Name, string Kind, string? Owner, int[][] Declarations,
    string? Base, string[]? Interfaces)
{
    public string Type => Kind == "NamedType" ? Name : Owner ?? "<global>";
    public int[][] SourceSpans { get; init; } = [];
    public string? ValueType { get; init; }
    public int Flags { get; init; }
    public int ContainingMember { get; init; } = -1;
    public string? Overrides { get; init; }
    public string[] Implements { get; init; } = [];
    public string? TypeKind { get; init; }
}

internal sealed record IndexSourceState(string Commit, string Fingerprint, bool IsDirty);
internal sealed record IndexCSharpSource(string Path, string TextSha256);
internal sealed record IndexCSharpOptions(string LanguageVersion, string DocumentationMode,
    string SourceKind, string[] PreprocessorSymbols, IndexCSharpSource[] Sources, int UnmappedTrees);

internal static class IndexV2
{
    // Git tree identity survives index-only commits. Actual compilation inputs have a separate hash.
    private const string PathsSource = ". :(exclude,glob)**/analysis-out/** :(exclude)AGENTS.md";
    private static readonly string[] kindsStable = ["Unknown", "Read", "Write", "ReadWrite", "Invocation"];
    private static readonly JsonSerializerOptions options = new()
    {
        // These files are standalone UTF-8 JSON, never inline HTML or JavaScript.
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping
    };

    public static string OutputDirectory(string root)
    {
        string? project = Environment.GetEnvironmentVariable("XANYLIZER_INDEX_PROJECT");
        if (project == null) return Path.Combine(root, "analysis-out");
        if (project is "" or "." or ".." || project.Contains('/') || project.Contains('\\') ||
            project.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
            throw new InvalidOperationException("Invalid index project name.");
        return Path.Combine(root, "analysis-out", "projects", project);
    }

    public static int Write(string root, string? project, string fingerprintCompilation, List<IndexSymbol> symbols,
        List<string> files, List<string> kinds, List<int[]> references, string[] workspaceDiagnostics,
        Array compilerErrors, List<IndexUnresolved> unresolved, IndexSourceState stateSource,
        string engine = "Roslyn", string level = "Semantic", string? scope = null,
        IReadOnlyDictionary<string, string?>? typeBases = null, IndexCSharpOptions? csharpOptions = null)
    {
        string folder = OutputDirectory(root);
        string folderTypes = Path.Combine(folder, "types");
        Directory.CreateDirectory(folderTypes);
        files = files.Select(f => f.Replace('\\', '/')).ToList();
        var groups = Enumerable.Range(0, symbols.Count).GroupBy(i => symbols[i].Type)
            .OrderBy(g => g.Key, StringComparer.Ordinal).ToArray();
        var dicGroups = groups.ToDictionary(g => g.Key, g => new List<int[]>(), StringComparer.Ordinal);
        foreach (var r in references)
        {
            string target = symbols[r[0]].Type;
            dicGroups[target].Add(r);
            if (r[4] >= 0 && symbols[r[4]].Type != target) dicGroups[symbols[r[4]].Type].Add(r);
        }

        string KeyDeclaration(int id) => string.Join("|", symbols[id].Declarations
            .Select(d => files[d[0]] + ":" + d[1] + ":" + d[2]).Order(StringComparer.Ordinal));
        string CompactName(int id) => symbols[id].Name.StartsWith(symbols[id].Type + ".", StringComparison.Ordinal)
            ? symbols[id].Name[symbols[id].Type.Length..] : symbols[id].Name;
        var dicKeys = new Dictionary<int, string>();
        foreach (var group in groups)
        foreach (var same in group.GroupBy(i => (symbols[i].Name, symbols[i].Kind)))
        {
            if (same.Count() == 1) continue;
            foreach (int i in same) dicKeys[i] = KeyDeclaration(i);
        }

        var typeNames = new List<string>();
        var typeIds = new Dictionary<string, int>(StringComparer.Ordinal);
        int? TypeId(string? name)
        {
            if (name == null) return null;
            if (typeIds.TryGetValue(name, out int id)) return id;
            id = typeNames.Count;
            typeIds.Add(name, id);
            typeNames.Add(name);
            return id;
        }

        var entries = new List<object?[]>();
        var paths = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var kindsOutput = level is "Syntax" or "Hybrid" ? kindsStable.Concat(new[] { "SyntaxReference", "SyntaxInvocation", "LspDefinition" }).ToArray() : kindsStable;
        var dicKinds = kindsOutput.Select((k, i) => (k, i)).ToDictionary(x => x.k, x => x.i);
        foreach (var group in groups)
        {
            string type = group.Key;
            var ids = group.OrderBy(i => symbols[i].Name, StringComparer.Ordinal)
                .ThenBy(i => symbols[i].Kind, StringComparer.Ordinal)
                .ThenBy(KeyDeclaration, StringComparer.Ordinal).ToArray();
            var dicLocal = ids.Select((id, i) => (id, i)).ToDictionary(x => x.id, x => x.i);
            var refs = dicGroups[type];
            var filesUsed = ids.SelectMany(i => symbols[i].Declarations.Select(d => d[0]))
                .Concat(ids.SelectMany(i => symbols[i].SourceSpans.Select(d => d[0])))
                .Concat(refs.Select(r => r[1])).Distinct()
                .OrderBy(i => files[i], StringComparer.Ordinal).ToArray();
            var dicFiles = filesUsed.Select((id, i) => (id, i)).ToDictionary(x => x.id, x => x.i);
            var foreign = refs.SelectMany(r => new[] { r[0], r[4] })
                .Concat(ids.Select(i => symbols[i].ContainingMember))
                .Where(i => i >= 0 && !dicLocal.ContainsKey(i)).Distinct()
                .OrderBy(i => symbols[i].Type, StringComparer.Ordinal)
                .ThenBy(i => symbols[i].Name, StringComparer.Ordinal)
                .ThenBy(i => symbols[i].Kind, StringComparer.Ordinal)
                .ThenBy(KeyDeclaration, StringComparer.Ordinal).ToArray();
            var types = foreign.Select(i => symbols[i].Type).Distinct(StringComparer.Ordinal).ToArray();
            var dicTypes = types.Select((t, i) => (t, i)).ToDictionary(x => x.t, x => x.i);
            var dicForeign = foreign.Select((id, i) => (id, i)).ToDictionary(x => x.id, x => -1 - x.i);
            int? Endpoint(int id) => id < 0 ? null : dicLocal.TryGetValue(id, out int local) ? local : dicForeign[id];

            var strings = ids.SelectMany(i => new[] { symbols[i].ValueType, symbols[i].Overrides, symbols[i].TypeKind }
                    .Concat(symbols[i].Implements))
                .OfType<string>().Distinct(StringComparer.Ordinal).Order(StringComparer.Ordinal).ToArray();
            var dicStrings = strings.Select((s, i) => (s, i)).ToDictionary(x => x.s, x => x.i, StringComparer.Ordinal);
            int? StringId(string? value) => value == null ? null : dicStrings[value];
            var members = ids.Select(i => new object?[] { CompactName(i), symbols[i].Kind,
                symbols[i].Declarations.Select(d => new[] { dicFiles[d[0]], d[1], d[2] })
                    .OrderBy(d => d[0]).ThenBy(d => d[1]).ThenBy(d => d[2]).ToArray(),
                StringId(symbols[i].ValueType), symbols[i].Flags, Endpoint(symbols[i].ContainingMember),
                StringId(symbols[i].Overrides), symbols[i].Implements.Select(s => dicStrings[s]).ToArray(),
                StringId(symbols[i].TypeKind), symbols[i].SourceSpans.Select(d => new[] { dicFiles[d[0]], d[1], d[2], d[3], d[4] }).ToArray() }).ToArray();
            var rows = refs.Select(r => new int?[] { Endpoint(r[0]), dicFiles[r[1]], r[2], r[3],
                    Endpoint(r[4]), dicKinds[kinds[r[5]]] })
                .OrderBy(r => r[1]).ThenBy(r => r[2]).ThenBy(r => r[3])
                .ThenBy(r => r[0]).ThenBy(r => r[4]).ThenBy(r => r[5]).ToArray();
            var shard = new
            {
                Type = type, Files = filesUsed.Select(i => files[i]), Types = types, Strings = strings, Members = members,
                Foreign = foreign.Select(i => new object?[] { dicTypes[symbols[i].Type], CompactName(i),
                    symbols[i].Kind, dicKeys.GetValueOrDefault(i) }),
                References = rows
            };
            string safe = new(type.Take(80).Select(c => char.IsAsciiLetterOrDigit(c) || c == '.' || c == '_' ? c : '_').ToArray());
            string file = safe + "_" + Hash(Encoding.UTF8.GetBytes(type))[..24] + ".json";
            if (!paths.Add(file)) throw new InvalidOperationException("Shard filename collision: " + type);
            byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(shard, options);
            WriteChanged(Path.Combine(folderTypes, file), bytes);
            var declaration = ids.Select(i => symbols[i]).FirstOrDefault(s => s.Kind == "NamedType" && s.Name == type);
            entries.Add(new object?[] { type, "types/" + file, TypeId(declaration?.Base),
                declaration?.Interfaces?.Order(StringComparer.Ordinal).Select(TypeId).ToArray() ?? [],
                TypeId(declaration?.Owner), Hash(bytes), members.Length, rows.Length,
                declaration?.Declarations.Select(d => files[d[0]]).Distinct(StringComparer.Ordinal)
                    .Order(StringComparer.Ordinal).ToArray() ?? [] });
        }

        var manifest = new
        {
            Format = 2,
            Revision = 5,
            FingerprintMode = "project-tree-v2",
            SourceRoot = Path.GetRelativePath(folder, root).Replace('\\', '/'),
            SourceCommit = stateSource.Commit,
            SourceFingerprint = stateSource.Fingerprint,
            CompilationFingerprint = fingerprintCompilation,
            CSharpOptions = csharpOptions,
            Engine = engine,
            AnalysisLevel = level,
            IsDirty = stateSource.IsDirty,
            Project = project,
            Scope = scope ?? "Explicit source-bound symbols and resolved external method and property references in Debug configuration; dynamic, reflection, implicit and unresolved references are not complete.",
            WorkspaceDiagnostics = workspaceDiagnostics.Order(StringComparer.Ordinal).ToArray(),
            CompilerErrors = compilerErrors,
            UnresolvedCandidates = unresolved.Count,
            Unresolved = unresolved.OrderBy(r => files[r.File], StringComparer.Ordinal).ThenBy(r => r.Line).ThenBy(r => r.Column)
                .Select(r => new { File = files[r.File], r.Line, r.Column, r.Reason, r.Candidates }).ToArray(),
            Flags = Enum.GetValues<IndexFlags>().Where(f => f != IndexFlags.None)
                .ToDictionary(f => f.ToString(), f => (int)f),
            Kinds = kindsOutput,
            SymbolKinds = symbols.GroupBy(s => s.Kind).OrderBy(g => g.Key, StringComparer.Ordinal)
                .ToDictionary(g => g.Key, g => g.Count()),
            FileCount = files.Count, SymbolCount = symbols.Count, ReferenceCount = references.Count,
            TypeNames = typeNames,
            TypeBases = typeBases,
            TypeColumns = new[] { "Type", "Path", "BaseId", "InterfaceIds", "OwnerId", "SHA256", "Members", "References", "DeclarationFiles" },
            MemberColumns = new[] { "Name", "Kind", "Declarations", "ValueTypeId", "Flags", "ContainingMember", "OverrideId", "ImplementsIds", "TypeKindId", "SourceSpans" },
            ForeignColumns = new[] { "TypeId", "Name", "Kind", "Discriminator" },
            ReferenceColumns = new[] { "Target", "FileId", "Line", "Column", "Owner", "KindId" },
            Types = entries
        };
        var stateCurrent = GetStateSource(root);
        if (stateCurrent.Fingerprint != stateSource.Fingerprint || stateCurrent.IsDirty != stateSource.IsDirty)
        {
            Console.Error.WriteLine("Source changed during indexing. Regenerate before publishing.");
            return 1;
        }
        string output = Path.Combine(folder, "index.json");
        WriteChanged(output, JsonSerializer.SerializeToUtf8Bytes(manifest, options));
        foreach (string file in Directory.GetFiles(folderTypes, "*.json"))
            if (!paths.Contains(Path.GetFileName(file))) File.Delete(file);
        Console.WriteLine(output);
        // Publication success and analysis quality are independent.
        // A partial index is useful, but its diagnostics remain in the manifest.
        if (compilerErrors.Length > 0 || workspaceDiagnostics.Length > 0)
            Console.Error.WriteLine($"Index written with diagnostics: {compilerErrors.Length} compiler errors, {workspaceDiagnostics.Length} workspace diagnostics. AnalysisLevel={level}. Inspect query status and query diagnostics before relying on coverage.");
        return 0;
    }

    public static IndexSourceState GetStateSource(string root)
    {
        string commit = Git(root, "rev-parse HEAD");
        string tree = string.Join("\n", Git(root, "-c core.quotePath=true ls-tree -r HEAD -- .")
             .Split('\n').Where(line =>
            {
                string file = line.Split('\t').Last().Trim('"');
                return file != "AGENTS.md" && !file.StartsWith("analysis-out/", StringComparison.Ordinal);
            }));
        bool dirty = Git(root, "status --porcelain --untracked-files=normal -- " + PathsSource) != "";
        return new IndexSourceState(commit, Hash(Encoding.UTF8.GetBytes(tree)), dirty);
    }

    public static string FingerprintCompilation(string root, Compilation compilation)
    {
        var inputs = new List<string>();
        foreach (var tree in compilation.SyntaxTrees)
            inputs.Add("S:" + Path.GetRelativePath(root, tree.FilePath).Replace('\\', '/') + ":" +
                Hash(Encoding.UTF8.GetBytes(tree.GetText().ToString())));
        foreach (var reference in compilation.References.OfType<PortableExecutableReference>())
        {
            if (reference.FilePath is not string file) continue;
            using var stream = File.OpenRead(file);
            inputs.Add("R:" + Path.GetFileName(file) + ":" + Convert.ToHexString(SHA256.HashData(stream)));
        }
        return Hash(Encoding.UTF8.GetBytes(string.Join("\n", inputs.Order(StringComparer.Ordinal))));
    }

    public static IndexCSharpOptions? GetCSharpOptions(string root, Compilation compilation)
    {
        var trees = compilation.SyntaxTrees.ToArray();
        var options = trees.Select(t => t.Options as Microsoft.CodeAnalysis.CSharp.CSharpParseOptions).Distinct().ToArray();
        if (options.Length != 1 || options[0] == null) return null;
        var option = options[0]!;
        var sources = trees.Where(t => !string.IsNullOrEmpty(t.FilePath)).Select(t => (Tree: t,
            Path: Path.GetRelativePath(root, Path.GetFullPath(t.FilePath, root)).Replace('\\', '/')))
            .Where(s => !Path.IsPathRooted(s.Path) && s.Path != ".." && !s.Path.StartsWith("../", StringComparison.Ordinal))
            .Select(s => new IndexCSharpSource(s.Path, Hash(Encoding.UTF8.GetBytes(s.Tree.GetText().ToString()))))
            .OrderBy(s => s.Path, StringComparer.Ordinal).ToArray();
        return new IndexCSharpOptions(option.LanguageVersion.ToString(), option.DocumentationMode.ToString(),
            option.Kind.ToString(), option.PreprocessorSymbolNames.Order(StringComparer.Ordinal).ToArray(),
            sources, trees.Length - sources.Length);
    }

    // Separate from the public compilation fingerprint: cache identity is deliberately stricter.
    public static string? CSharpCacheKey(string project, Compilation compilation, string[] arguments)
    {
        // Response files may contain inputs not visible in the exported argument list.
        if (arguments.Any(a => a.TrimStart().StartsWith("@", StringComparison.Ordinal))) return null;
        try
        {
            var inputs = new List<string>
            {
                "csharp-whole-v2", Path.GetFullPath(project),
                typeof(IndexV2).Assembly.ManifestModule.ModuleVersionId.ToString(),
                typeof(Compilation).Assembly.ManifestModule.ModuleVersionId.ToString(),
                typeof(Microsoft.CodeAnalysis.CSharp.CSharpCompilation).Assembly.ManifestModule.ModuleVersionId.ToString(),
                typeof(Workspace).Assembly.ManifestModule.ModuleVersionId.ToString(),
                System.Runtime.InteropServices.RuntimeInformation.FrameworkDescription,
                System.Globalization.CultureInfo.CurrentCulture.Name,
                System.Globalization.CultureInfo.CurrentUICulture.Name,
                compilation.AssemblyName ?? ""
            };
            inputs.AddRange(arguments.Select(a => "A:" + a));
            foreach (var tree in compilation.SyntaxTrees)
            {
                // Cache only ordinary file-backed trees; validate disk against the Roslyn snapshot.
                if (!File.Exists(tree.FilePath)) return null;
                var text = tree.GetText();
                using var stream = File.OpenRead(tree.FilePath);
                var disk = Microsoft.CodeAnalysis.Text.SourceText.From(stream, text.Encoding);
                if (!text.ContentEquals(disk)) return null;
                inputs.Add("S:" + Path.GetFullPath(tree.FilePath) + ":" + Hash(Encoding.UTF8.GetBytes(text.ToString())));
            }
            foreach (var reference in compilation.References)
            {
                if (reference is not PortableExecutableReference pe || pe.FilePath is not string file || !File.Exists(file)) return null;
                using var stream = File.OpenRead(file);
                inputs.Add("R:" + JsonSerializer.Serialize(new
                {
                    Path = Path.GetFullPath(file), Digest = Convert.ToHexString(SHA256.HashData(stream)),
                    pe.Properties.Kind, pe.Properties.EmbedInteropTypes, pe.Properties.Aliases
                }));
            }
            return Hash(JsonSerializer.SerializeToUtf8Bytes(inputs));
        }
        catch (IOException) { return null; }
        catch (UnauthorizedAccessException) { return null; }
    }

    private static string CSharpCachePath(string root, bool external = false) => Git(root, "rev-parse --path-format=absolute --git-path xanylizer-cache/csharp/" + (external ? "external-manifest.json" : "manifest.json"));

    public static bool TryReuseCSharp(string root, string key, IndexSourceState state, bool external = false)
    {
        if (state.IsDirty) return false;
        try
        {
            string folder = Path.Combine(root, "analysis-out");
            string path = Path.Combine(folder, "index.json");
            using var cache = JsonDocument.Parse(File.ReadAllBytes(CSharpCachePath(root, external)));
            var entry = cache.RootElement;
            if (entry.GetProperty("Key").GetString() != key ||
                entry.GetProperty("SourceFingerprint").GetString() != state.Fingerprint) return false;
            byte[] bytes = File.ReadAllBytes(path);
            if (entry.GetProperty("ManifestHash").GetString() != Hash(bytes)) return false;
            using var manifest = JsonDocument.Parse(bytes);
            var m = manifest.RootElement;
            if (m.GetProperty("Engine").GetString() != "Roslyn" ||
                m.GetProperty("AnalysisLevel").GetString() != "Semantic" ||
                m.GetProperty("IsDirty").GetBoolean() ||
                m.GetProperty("SourceFingerprint").GetString() != state.Fingerprint ||
                m.GetProperty("CompilerErrors").GetArrayLength() != 0 ||
                m.GetProperty("WorkspaceDiagnostics").GetArrayLength() != 0) return false;
            var files = new HashSet<string>(StringComparer.Ordinal);
            foreach (var row in m.GetProperty("Types").EnumerateArray())
            {
                string relative = row[1].GetString()!;
                if (!relative.StartsWith("types/", StringComparison.Ordinal) ||
                    relative != "types/" + Path.GetFileName(relative) || !files.Add(relative)) return false;
                if (Hash(File.ReadAllBytes(Path.Combine(folder, relative))) != row[5].GetString()) return false;
            }
            if (Directory.GetFiles(Path.Combine(folder, "types"), "*.json").Length != files.Count) return false;
            var current = GetStateSource(root);
            if (current.IsDirty || current.Fingerprint != state.Fingerprint) return false;
            // SourceCommit can legitimately differ after an index-only commit; retain the
            // original source provenance, as the source fingerprint remains identical.
            Console.Error.WriteLine("C#: whole index cache hit; manifest and all shards verified");
            Console.WriteLine(path);
            return true;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or
            InvalidOperationException or KeyNotFoundException or ArgumentException) { return false; }
    }

    public static void SaveCSharpCache(string root, string key, IndexSourceState state, bool external = false)
    {
        try
        {
            var current = GetStateSource(root);
            if (current.IsDirty || current.Fingerprint != state.Fingerprint) return;
            string path = Path.Combine(root, "analysis-out", "index.json");
            string cachePath = CSharpCachePath(root, external);
            Directory.CreateDirectory(Path.GetDirectoryName(cachePath)!);
            WriteChanged(cachePath, JsonSerializer.SerializeToUtf8Bytes(new
            {
                Key = key, SourceFingerprint = state.Fingerprint,
                ManifestHash = Hash(File.ReadAllBytes(path))
            }, options));
        }
        catch (IOException ex) { Console.Error.WriteLine("C#: cache save skipped: " + ex.Message); }
        catch (UnauthorizedAccessException ex) { Console.Error.WriteLine("C#: cache save skipped: " + ex.Message); }
        catch (InvalidOperationException ex) { Console.Error.WriteLine("C#: cache save skipped: " + ex.Message); }
    }

    private static string Hash(byte[] bytes) => Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();

    private static void WriteChanged(string path, byte[] bytes)
    {
        if (File.Exists(path) && File.ReadAllBytes(path).AsSpan().SequenceEqual(bytes)) return;
        string temp = path + ".tmp";
        File.WriteAllBytes(temp, bytes);
        File.Move(temp, path, true);
    }

    private static string Git(string root, string arguments)
    {
        using var process = Process.Start(new ProcessStartInfo("git", arguments)
        {
            WorkingDirectory = root, RedirectStandardOutput = true, UseShellExecute = false, CreateNoWindow = true,
            StandardOutputEncoding = Encoding.UTF8
        })!;
        string result = process.StandardOutput.ReadToEnd().Replace("\r\n", "\n").Trim();
        process.WaitForExit();
        if (process.ExitCode != 0) throw new InvalidOperationException("Git command failed: " + arguments);
        return result;
    }
}
