using Microsoft.CodeAnalysis;

internal sealed record IndexUnresolved(int File, int Line, int Column, string Reason, string[] Candidates);

[Flags]
internal enum IndexFlags
{
    None = 0,
    Public = 1, Private = 2, Protected = 4, Internal = 8,
    ProtectedOrInternal = 16, ProtectedAndInternal = 32,
    Static = 64, Abstract = 128, Virtual = 256, Override = 512,
    Sealed = 1024, ReadOnly = 2048, Const = 4096, Async = 8192,
    HasGetter = 16384, HasSetter = 32768, InitOnly = 65536,
    Implicit = 131072, Extension = 262144, RefReturn = 524288
}

internal static class IndexMetadata
{
    private static readonly SymbolDisplayFormat format = SymbolDisplayFormat.CSharpErrorMessageFormat
        .WithMiscellaneousOptions(SymbolDisplayFormat.CSharpErrorMessageFormat.MiscellaneousOptions |
            SymbolDisplayMiscellaneousOptions.IncludeNullableReferenceTypeModifier);

    public static string GetName(ISymbol symbol) => symbol.OriginalDefinition.ToDisplayString(format);

    public static string? GetValueType(ISymbol symbol)
    {
        ITypeSymbol? type = symbol switch
        {
            IMethodSymbol m => m.ReturnType,
            IPropertySymbol p => p.Type,
            IFieldSymbol f => f.Type,
            IEventSymbol e => e.Type,
            IParameterSymbol p => p.Type,
            ILocalSymbol l => l.Type,
            _ => null
        };
        return type?.ToDisplayString(format);
    }

    public static SortedDictionary<string, string?> GetTypeBases(IEnumerable<ISymbol> symbols)
    {
        var bases = new SortedDictionary<string, string?>(StringComparer.Ordinal);
        var visited = new HashSet<INamedTypeSymbol>(SymbolEqualityComparer.Default);
        foreach (var symbol in symbols)
        {
            var type = symbol switch
            {
                INamedTypeSymbol named => named,
                IMethodSymbol { MethodKind: MethodKind.Constructor } constructor => constructor.ContainingType,
                _ => null
            };
            var current = type?.OriginalDefinition;
            while (current is { TypeKind: TypeKind.Class or TypeKind.Delegate } && visited.Add(current))
            {
                string name = current.ToDisplayString(SymbolDisplayFormat.CSharpErrorMessageFormat);
                var parent = current.BaseType?.OriginalDefinition;
                string? baseName = parent?.ToDisplayString(SymbolDisplayFormat.CSharpErrorMessageFormat);
                if (bases.TryGetValue(name, out var previous) && previous != baseName)
                    bases[name] = null;
                else
                    bases[name] = baseName;
                current = parent;
            }
        }
        return bases;
    }

    public static int GetFlags(ISymbol symbol)
    {
        IndexFlags flags = symbol.DeclaredAccessibility switch
        {
            Accessibility.Public => IndexFlags.Public,
            Accessibility.Private => IndexFlags.Private,
            Accessibility.Protected => IndexFlags.Protected,
            Accessibility.Internal => IndexFlags.Internal,
            Accessibility.ProtectedOrInternal => IndexFlags.ProtectedOrInternal,
            Accessibility.ProtectedAndInternal => IndexFlags.ProtectedAndInternal,
            _ => IndexFlags.None
        };
        if (symbol.IsStatic) flags |= IndexFlags.Static;
        if (symbol.IsAbstract) flags |= IndexFlags.Abstract;
        if (symbol.IsVirtual) flags |= IndexFlags.Virtual;
        if (symbol.IsOverride) flags |= IndexFlags.Override;
        if (symbol.IsSealed) flags |= IndexFlags.Sealed;
        if (symbol.IsImplicitlyDeclared) flags |= IndexFlags.Implicit;
        switch (symbol)
        {
            case IFieldSymbol field:
                if (field.IsReadOnly) flags |= IndexFlags.ReadOnly;
                if (field.IsConst) flags |= IndexFlags.Const;
                break;
            case ILocalSymbol local:
                if (local.IsConst) flags |= IndexFlags.Const;
                break;
            case IMethodSymbol method:
                if (method.IsAsync) flags |= IndexFlags.Async;
                if (method.IsReadOnly) flags |= IndexFlags.ReadOnly;
                if (method.IsExtensionMethod) flags |= IndexFlags.Extension;
                if (method.ReturnsByRef || method.ReturnsByRefReadonly) flags |= IndexFlags.RefReturn;
                break;
            case IPropertySymbol property:
                if (property.IsReadOnly) flags |= IndexFlags.ReadOnly;
                if (property.GetMethod != null) flags |= IndexFlags.HasGetter;
                if (property.SetMethod != null) flags |= IndexFlags.HasSetter;
                if (property.SetMethod?.IsInitOnly == true) flags |= IndexFlags.InitOnly;
                if (property.ReturnsByRef || property.ReturnsByRefReadonly) flags |= IndexFlags.RefReturn;
                break;
            case INamedTypeSymbol type:
                if (type.IsReadOnly) flags |= IndexFlags.ReadOnly;
                break;
        }
        return (int)flags;
    }

    public static string? GetOverride(ISymbol symbol)
    {
        ISymbol? parent = symbol switch
        {
            IMethodSymbol m => m.OverriddenMethod,
            IPropertySymbol p => p.OverriddenProperty,
            IEventSymbol e => e.OverriddenEvent,
            _ => null
        };
        return parent == null ? null : GetName(parent);
    }

    // Map explicit and implicit interface implementations declared by source types.
    // Inherited implementations remain attached to their declaring member.
    public static Dictionary<ISymbol, HashSet<string>> GetImplementations(IEnumerable<INamedTypeSymbol> types)
    {
        var dic = new Dictionary<ISymbol, HashSet<string>>(SymbolEqualityComparer.Default);
        foreach (var type in types)
        foreach (var contract in type.AllInterfaces)
        foreach (var member in contract.GetMembers())
        {
            if (member is not (IMethodSymbol or IPropertySymbol or IEventSymbol)) continue;
            var implementation = type.FindImplementationForInterfaceMember(member)?.OriginalDefinition;
            if (implementation == null || !SymbolEqualityComparer.Default.Equals(
                    implementation.ContainingAssembly, type.ContainingAssembly)) continue;
            if (!dic.TryGetValue(implementation, out var names))
                dic.Add(implementation, names = new HashSet<string>(StringComparer.Ordinal));
            names.Add(GetName(member));
        }
        return dic;
    }
}
