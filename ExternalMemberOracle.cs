using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.CodeAnalysis;

internal static class ExternalMemberOracle
{
    // Verification only. No call from the default index path; no source text,
    // reference absolute paths or source symbol bodies are published.
    private sealed record ReferenceFile(string FileName, string Sha256, string ModuleMvid,
        string[] Aliases, bool EmbedInteropTypes, string Kind);
    private sealed record ReferenceInput(string? AssemblyIdentity, string Status, ReferenceFile? File);
    private sealed record Target(string AssemblyIdentity, string MetadataOwner, string MetadataName,
        string Kind, string? DocumentationId, string DisplaySignature, int MetadataToken, bool IsStatic, int GenericArity, bool IsExtension,
        string? ModuleMvid, string? ModuleName, string Attribution, ReferenceFile? DefiningReference,
        string[] ForwardedVia);
    private sealed record Position(string File, int Line, int Column, string Operation, int TargetId);

    private static string Digest(string file)
    {
        using var stream = File.OpenRead(file);
        return Convert.ToHexString(SHA256.HashData(stream)).ToLowerInvariant();
    }

    private static string MetadataOwner(INamedTypeSymbol type)
    {
        type = type.OriginalDefinition;
        if (type.ContainingType != null)
            return MetadataOwner(type.ContainingType) + "+" + type.MetadataName;
        var space = type.ContainingNamespace;
        return space.IsGlobalNamespace ? type.MetadataName : space.ToDisplayString() + "." + type.MetadataName;
    }

    private static string? ModuleMvid(IModuleSymbol? module)
    {
        var reader = module?.GetMetadata()?.GetMetadataReader();
        return reader == null ? null : reader.GetGuid(reader.GetModuleDefinition().Mvid).ToString("D");
    }

    private static ReferenceFile? FileEvidence(PortableExecutableReference reference)
    {
        if (reference.FilePath is not string path || !File.Exists(path) || reference.Properties.Kind != MetadataImageKind.Assembly)
            return null;
        using var stream = File.OpenRead(path);
        using var pe = new PEReader(stream, PEStreamOptions.LeaveOpen);
        if (!pe.HasMetadata) return null;
        var reader = pe.GetMetadataReader();
        if (!reader.IsAssembly || reader.AssemblyFiles.Any(handle => reader.GetAssemblyFile(handle).ContainsMetadata))
            return null; // No multi-module attribution in this prototype.
        var mvid = reader.GetGuid(reader.GetModuleDefinition().Mvid).ToString("D");
        stream.Position = 0;
        var sha = Convert.ToHexString(SHA256.HashData(stream)).ToLowerInvariant();
        return new(Path.GetFileName(path), sha, mvid,
            reference.Properties.Aliases.IsDefaultOrEmpty ? ["global"] : reference.Properties.Aliases.Order(StringComparer.Ordinal).ToArray(),
            reference.Properties.EmbedInteropTypes, reference.Properties.Kind.ToString());
    }

    public static bool CanReuse(string root, string key, IndexSourceState state, string? expectedSha)
    {
        // This path is only used with the explicit trusted cache option.
        // The Python restore seal supplies the expected byte digest; the
        // actual Roslyn compiler key is independently recomputed.
        if (state.IsDirty || expectedSha == null || expectedSha.Length != 64) return false;
        try
        {
            string folder = Path.Combine(root, "analysis-out");
            string sidecar = Path.Combine(folder, "external-member-oracle.json");
            byte[] bytes = File.ReadAllBytes(sidecar);
            if (Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant() != expectedSha) return false;
            using var report = JsonDocument.Parse(bytes);
            var value = report.RootElement;
            return value.GetProperty("Schema").GetInt32() == 1 &&
                value.GetProperty("CompilerInputKey").GetString() == key &&
                value.GetProperty("SourceCommit").GetString() == state.Commit &&
                value.GetProperty("SourceFingerprint").GetString() == state.Fingerprint &&
                value.GetProperty("RoslynManifestSha256").GetString() == Digest(Path.Combine(folder, "index.json"));
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or
            InvalidOperationException or KeyNotFoundException or ArgumentException) { return false; }
    }

    public static void Write(Compilation compilation, string root, string projectPath, IndexSourceState source,
        string fingerprint, List<ISymbol> symbols, List<string> files, List<string> kinds, List<int[]> references,
        string preInputs, string[] compilerArguments)
    {
        var refs = new Dictionary<IAssemblySymbol, List<ReferenceFile?>>(SymbolEqualityComparer.Default);
        var referenceInputs = new List<ReferenceInput>();
        var forwarders = new Dictionary<INamedTypeSymbol, HashSet<string>>(SymbolEqualityComparer.Default);
        foreach (var reference in compilation.References)
        {
            var assembly = compilation.GetAssemblyOrModuleSymbol(reference) as IAssemblySymbol;
            ReferenceFile? file = reference is PortableExecutableReference pe ? FileEvidence(pe) : null;
            referenceInputs.Add(new(assembly?.Identity.GetDisplayName(),
                assembly == null ? "unknown_assembly_symbol" : file == null ? "unattributed_reference_file" : "observed_reference_file", file));
            if (assembly == null) continue;
            if (!refs.TryGetValue(assembly, out var entries)) refs[assembly] = entries = [];
            entries.Add(file);
            foreach (var forwarded in assembly.GetForwardedTypes())
            {
                if (forwarded.TypeKind == TypeKind.Error) continue;
                var type = forwarded.OriginalDefinition;
                if (!forwarders.TryGetValue(type, out var origins))
                    forwarders[type] = origins = new(StringComparer.Ordinal);
                origins.Add(assembly.Identity.GetDisplayName());
            }
        }

        var targets = new List<Target>();
        var ids = new Dictionary<int, int>();
        var positions = new HashSet<Position>();
        var external = references.Where(row => row[0] >= 0 && symbols[row[0]] is IMethodSymbol or IPropertySymbol)
            .Where(row => symbols[row[0]].ContainingAssembly is IAssemblySymbol assembly &&
                !SymbolEqualityComparer.Default.Equals(assembly, compilation.Assembly) &&
                !symbols[row[0]].Locations.Any(location => location.IsInSource))
            .OrderBy(row => symbols[row[0]].ContainingAssembly!.Identity.GetDisplayName(), StringComparer.Ordinal)
            .ThenBy(row => symbols[row[0]].ContainingType?.ToDisplayString(SymbolDisplayFormat.CSharpErrorMessageFormat), StringComparer.Ordinal)
            .ThenBy(row => symbols[row[0]].MetadataToken)
            .ThenBy(row => symbols[row[0]].ToDisplayString(SymbolDisplayFormat.CSharpErrorMessageFormat), StringComparer.Ordinal)
            .ThenBy(row => row[0]);
        foreach (var row in external)
        {
            int index = row[0];
            if (!ids.TryGetValue(index, out int targetId))
            {
                ISymbol symbol = symbols[index];
                if (symbol is IMethodSymbol reduced && reduced.ReducedFrom != null)
                    symbol = reduced.ReducedFrom;
                symbol = symbol.OriginalDefinition;
                IAssemblySymbol assembly = symbol.ContainingAssembly!;
                INamedTypeSymbol owner = symbol.ContainingType!.OriginalDefinition;
                INamedTypeSymbol top = owner;
                while (top.ContainingType != null) top = top.ContainingType.OriginalDefinition;
                string[] origins = forwarders.TryGetValue(top, out var originSet)
                    ? originSet.Order(StringComparer.Ordinal).ToArray() : [];
                string? mvid = ModuleMvid(symbol.ContainingModule);
                int token = symbol.MetadataToken;
                int tokenTag = symbol is IMethodSymbol ? 0x06 : 0x17;
                ReferenceFile? defining = null;
                string status;
                if (mvid == null || (token >> 24) != tokenTag || (token & 0xffffff) == 0)
                    status = "unknown_metadata_token_or_module";
                else if (!refs.TryGetValue(assembly, out var entries) || entries.Count == 0)
                    status = origins.Length != 0 ? "forwarded_definition_reference_missing" : "definition_reference_missing";
                else if (entries.Count != 1)
                    status = "ambiguous_reference_attribution";
                else if (entries[0] == null || entries[0]!.ModuleMvid != mvid)
                    status = "unknown_or_mismatched_reference_module";
                else
                {
                    defining = entries[0];
                    status = origins.Length == 0 ? "exact_definition_reference" : "exact_definition_reference_with_forwarders";
                }
                targetId = targets.Count;
                ids[index] = targetId;
                targets.Add(new(assembly.Identity.GetDisplayName(), MetadataOwner(owner), symbol.MetadataName,
                    symbol.Kind.ToString(), symbol.GetDocumentationCommentId(),
                    symbol.ToDisplayString(SymbolDisplayFormat.CSharpErrorMessageFormat), token, symbol.IsStatic,
                    (symbol as IMethodSymbol)?.Arity ?? 0, (symbol as IMethodSymbol)?.IsExtensionMethod ?? false,
                    mvid, symbol.ContainingModule?.MetadataName, status, defining, origins));
            }
            positions.Add(new(files[row[1]].Replace('\\', '/'), row[2], row[3], kinds[row[5]], targetId));
        }

        var now = IndexV2.GetStateSource(root);
        if (now.IsDirty || now.Fingerprint != source.Fingerprint ||
            IndexV2.CSharpCacheKey(projectPath, compilation, compilerArguments) != preInputs)
            throw new InvalidOperationException("Compiler inputs changed during external member oracle export.");
        string folder = IndexV2.OutputDirectory(root);
        string manifest = Path.Combine(folder, "index.json");
        var report = new
        {
            Schema = 1, Scope = "Explicit Roslyn external method and property symbols already observed by the V2 index. Not a Python runtime binding input.",
            SourceCommit = source.Commit, SourceFingerprint = source.Fingerprint, Project = Path.GetFileName(projectPath),
            CompilationFingerprint = fingerprint, CompilerInputKey = preInputs, RoslynManifestSha256 = Digest(manifest),
            ReferenceInputs = referenceInputs.OrderBy(r => r.AssemblyIdentity, StringComparer.Ordinal)
                .ThenBy(r => r.File?.FileName, StringComparer.Ordinal).ThenBy(r => r.File?.Sha256, StringComparer.Ordinal).ToArray(),
            Targets = targets, Positions = positions.OrderBy(p => p.File, StringComparer.Ordinal)
                .ThenBy(p => p.Line).ThenBy(p => p.Column).ThenBy(p => p.Operation, StringComparer.Ordinal).ThenBy(p => p.TargetId).ToArray()
        };
        string destination = Path.Combine(folder, "external-member-oracle.json");
        string temp = destination + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllBytes(temp, JsonSerializer.SerializeToUtf8Bytes(report, new JsonSerializerOptions { WriteIndented = false }));
            now = IndexV2.GetStateSource(root);
            if (now.IsDirty || now.Fingerprint != source.Fingerprint || Digest(manifest) != report.RoslynManifestSha256 ||
                IndexV2.CSharpCacheKey(projectPath, compilation, compilerArguments) != preInputs)
                throw new InvalidOperationException("Compiler inputs or manifest changed before external member oracle publication.");
            File.Move(temp, destination, overwrite: true);
        }
        finally { if (File.Exists(temp)) File.Delete(temp); }
        Console.Error.WriteLine($"External member oracle: {targets.Count} targets; {positions.Count} position-targets; {destination}");
    }
}
