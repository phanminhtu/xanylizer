# Experimental external member identity catalog

This opt-in Python utility reads exact CLI reference DLLs and emits **declarations**, not usage edges.
It does not change the active V2 index, the default Roslyn engine, or the project.
It can serve as a foundation for validating external FindUsage identities against an
independent compiler oracle.

```console
python tools/catalog-external-members.py --project Example.csproj \
  --reference path/to/System.Runtime.dll \
  --member 'System.String::Length' --member 'System.String::Substring'
```

Alternatively, pass `--msbuild-json evaluated.json` instead of `--reference` to
consume the evaluated MSBuild `Items.ReferencePath` list for the same project.
The referenced files must be accessible on the current machine.

The output records the exact defining reference SHA-256, assembly identity, module
MVID, MethodDef or Property token, owner, metadata name, documentation ID and
intrinsic signature. A property row additionally proves the actual MethodSemantics
getter and optional setter association; setter visibility is retained. The
cross-engine exact join key is reference SHA-256 + module MVID + metadata token +
symbol kind + metadata owner.

Current bounded scope:

- Public top-level non-generic declaring types; complete ordinary public
  non-generic method groups with intrinsic by-value parameter/return signatures.
- Non-indexed properties with an exact public getter and optional matching setter.
- Duplicate owner definitions, requested exported/forwarded owners, embedded interop,
  incomplete signatures, generic/ref/array/nominal signatures and unknown members
  remain unresolved. No name-only or overload-count fallback.
- Alias-only references are outside the global catalog. Unreadable, non-managed or
  malformed references abort rather than returning a partial trusted catalog.
- Tokens identify the exact reference binary, not arbitrary builds or facades. This
  utility does not infer inherited member lookup, constructed generics, or call-site
  overload resolution. It does not imply full external FindUsage parity.

The source-binding index remains unchanged. Any future external edge publication
must separately prove the call/access receiver and selected declaration against
the exact evaluated compiler inputs.

## Verification of experimental external usage edges

An independently generated `ExternalMemberUsage/v1` sidecar can be checked
against a Roslyn `external-member-oracle.json`:

```console
python tools/compare-external-member-usage.py analysis-out/external-member-oracle.json external-member-usage.json
```

The adjacent Roslyn `index.json` (or `--roslyn-manifest PATH`) is required.
Its exact hash is pinned by the oracle. The comparison checks matching source
commit/fingerprint, project, compilation fingerprint, preprocessor symbols,
and the complete evaluated reference inventory (filenames, SHA-256, aliases,
embedded interop flags). Symbol identities are exact defining reference SHA-256,
MVID, token, kind and metadata owner; an operation and source coordinate must
also match. No name-only matching is used.

The independent catalog, including exact declarations with zero observed uses,
defines the supported denominator. Unsupported or unresolved oracle targets,
unattributed references and unsupported operations are reported separately.
Missing edges for catalog-supported declarations count against supported recall;
wrong or unverified Python emissions (and an exact oracle identity absent from
a claimed catalog-supported group) fail the comparison. A zero-emission result
does not establish precision, and an empty supported denominator does not
establish recall. Use `--require-complete-supported` to additionally fail on
missing supported edges. This bounded verification is **not** a claim of full
external usage parity or evidence that an unsupported symbol has no usages.

See [external usage sidecar](EXTERNAL_MEMBER_USAGE.md) for opt-in exact declaration queries and bounded direct-receiver scalar invocation/property reads, writes, and readwrites. Source V2 remains unchanged.

### Forwarded nominal property return types (explicit opt-in)

With both `nominal_properties=True` and `resolve_forwarders=True`, the
catalog may attribute a non-indexed property's nominal return/setter type
through the same exact assembly-forwarder graph used for declaration owners.
The signature's TypeDefOrRef must name the concrete defining assembly or a
proved facade in the graph, every observed facade must resolve to that one
definition, and the TypeDef kind must agree with the signature. Value types
also require an exact System.ValueType/System.Enum base definition. The nested
`ReturnTypeIdentity` records the concrete TypeDef token and exact physical
reference, plus `ForwardedVia` and `ForwardingChains` when forwarding was
observed. Missing assemblies, mismatched versions/tokens, alias-only scope,
broken/cyclic chains, ambiguous definitions and unknown exports abstain.
No general zero-version wildcard or name-only resolution is used. The known
strong-identity .NET compatibility facades mscorlib → System.Runtime,
System.Data → System.Data.Common, System → System.ComponentModel.TypeConverter,
and System.Drawing → System.Drawing.Primitives
may follow their zero-version AssemblyRef only if the concrete versioned
framework definition is unique and a distinct exact netstandard 2.1 facade
independently forwards the same owner to that precise AssemblyDef. Every
observed chain must still converge; mismatched nonzero versions abstain.

B44 opt-in groups: `OWNER::.ctor` catalogs complete ordinary explicit constructors. Exact metadata nominal parameter rows are retained as competitors; the binder accepts only fixed positional scalar identity arguments. `--resolve-forwarders` follows exact AssemblyRef chains from every observed facade to a unique physical defining assembly, without general zero-version fallback or alias guessing. Hierarchy proof is separately opt-in: nearest external direct declaration wins, and any unsupported hide/override blocks a base binding.

B46 closed generic property mode records a public nongeneric accessor group on an exact generic type definition with complete arity metadata, and validates a fully closed receiver separately. It is intentionally not general generic method, generic indexer or arbitrary constraint substitution coverage.
