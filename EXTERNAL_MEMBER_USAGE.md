# Experimental external FindUsage sidecar

This opt-in Python path does **not** change the default Roslyn engine or write,
replace, or modify the ordinary source V2 index. It collects only proved
external method/property usages for explicitly requested exact catalog groups.
The bounded binder is not a complete C# semantic analyzer.

Use a clean project checkout and evaluated MSBuild compiler inputs including
the actual Compile and ReferencePath lists:

```console
python xanylizer.py external-index --project Example.csproj \
  --msbuild-json evaluated.json --member 'System.String::Substring' \
  --member 'System.String::Length' --output external-usage.json
```

The output file must be new. The CLI validates the exact reference bytes,
global aliases and interop metadata; a forwarded, ambiguous, unsupported or
missing group is retained in the declaration catalog's `Unresolved` list.
Only supported exact method/property identities are eligible. The catalog's
declaration universe is independent of the observed positions.

Discover exact declaration identities for a requested group:

```console
python xanylizer.py external-findusage --sidecar external-usage.json \
  --member 'System.String::Substring'
```

For FindUsage, use the exact five-part key from a catalog row (sample values
below are placeholders, not actual CLR identities):

```console
python xanylizer.py external-findusage --sidecar external-usage.json \
  --sha256 <DefiningReference.Sha256> --mvid <ModuleMvid> \
  --token <MetadataToken> --kind Method --owner System.String
```

Full identity query has no name, overload count or documentation-ID fallback.
Results distinguish `observed_matches`, `cataloged_zero_observed` and
`not_cataloged`. A cataloged zero means zero **proved, indexed positions**, not
that there are no usages in the compiler. Group discovery also distinguishes
`unresolved_catalog_group` and returns its reason. Unsupported binding shapes
can be absent even for an exact catalog declaration; use independent Roslyn
verification to measure coverage and precision.

The `ExternalMemberUsage/v1` JSON contains the original declaration catalog,
all exact catalog rows as `Targets` (including targets with zero positions),
and normalized one-based UTF-16 `Positions` keyed by target index. It records
source commit/tree fingerprint, independently computed physical compilation
fingerprint, evaluated-input SHA-256, preprocessor symbols, all evaluated
reference identities (including aliases), and the source file inventory.
No absolute source paths or source text are exported. The query validates
sidecar consistency and returns the recorded snapshot; rerun the opt-in build
if current project contents changed.

The command prints separate opt-in wall-clock stage timings (input pin,
catalog decode, source/reference prepass, declaration binding prepass,
targeted AST collection, and final input recheck). Timings are not written
into the deterministic sidecar. The sidecar pass shares the ordinary syntax
model within its own build, but omits source-only deferred edge resolution
and source V2 serialization/publication. It does not claim to replace the
separate full source-index parity gate.

The standalone scripts under `tools/` remain supported. The optional .NET CLI forwards these two commands to the same Python implementation; it is not needed to execute the Python workflow.

Additional opt-in proof modes: `--resolve-forwarders` (exact assembly chain only), `--nominal-properties` (verified return TypeDef identity), and `--inherit-property NAME` (exact external and complete source subclass hierarchy with hiding guards). Request constructors as `OWNER::.ctor`; the exact bounded binder recognizes explicit positional scalar constructions at the `new` keyword. Direct static calls and same-owner nominal static signatures require exact qualifier and scalar arguments. Use the grouped report tool described in [coverage report](tools/EXTERNAL_COVERAGE_REPORT.md) to classify unbound and unsupported positions independently from observed usages.
