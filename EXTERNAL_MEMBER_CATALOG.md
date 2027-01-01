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
