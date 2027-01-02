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

## Opt-in receiver-owner request planning

For an existing evaluated compiler export, collect advisory receiver-owner
requests during the ordinary Python source V2 build without another source
scan. Keep the sidecar outside the V2 directory (for a clean first index):

```console
python xanylizer.py index Example.csproj --engine python --evaluated evaluated.json --receiver-hints analysis-out/receiver-hints.json
python xanylizer.py candidate-build analysis-out/python-syntax/index.json --output analysis-out/broad.sqlite --include-external-names
python xanylizer.py external-plan --project Example.csproj --msbuild-json evaluated.json --candidates analysis-out/broad.sqlite --receiver-hints analysis-out/receiver-hints.json --max-groups 250 --max-names 160 --output analysis-out/request-plan.json
```

Create the sidecar's parent directory first. The sidecar is local to the
indexed snapshot: the planner checks source commit/fingerprint, manifest
digest, evaluated export SHA and actual globally visible reference hashes.
It aggregates direct external receiver owner/name candidates from existing
source binding routes, excludes source-bound positions, and publishes no
FindUsage edges. A receiver owner can differ from a member's declaring owner.
Only discovered declaration groups are ranked, and the existing catalog and
external binder must still prove all positions and target identities.
Without the flag, both the ordinary source V2 bytes and planner ranking are
unchanged. Nested, generic, opaque/static-qualifier routes are deliberately
not inferred by this hint collector.

For inherited external groups, optionally add `--inherit-receiver-hints` to
`external-plan` with a newly generated receiver-hint sidecar. Declaration
discovery reuses the same exact reference decode to inspect assembly-scoped
class base edges and complete declared-name inventories (including hiding
blockers). An actual receiver such as `StringWriter` may prioritize the
nearest discovered declaring group `TextWriter::NewLine`, but ambiguous
classes, interfaces, source collisions, unsupported closer declarations
and unresolved forwarder/base identities abstain. Direct receiver counts
remain separate from `InheritedDeclaringOwnerHints`; both are advisory and
the exact external binder is unchanged. The default direct-only ranking
and ordinary V2 files are unchanged.

## Repeated and batch queries

For repeated FindUsage, avoid re-reading and validating the entire sidecar for
each identity. A JSON batch file contains an ordered, nonempty array; each
element is either a group discovery object or a full exact identity object:

```json
[
  {"member": "System.String::Substring"},
  {"sha256": "<64 lowercase hex>", "mvid": "<canonical UUID>",
   "token": 100663297, "kind": "Method", "owner": "System.String"}
]
```

Use actual identity values from a catalog response (the values above are
illustrative only; the token in a batch is a JSON integer). One process
validates the snapshot once, builds a target-to-position index, and returns
one result per request in the same order. Group responses still contain
declarations, not combined overload usage.

```console
python xanylizer.py external-findusage --sidecar external-usage.json \
  --batch requests.json --sidecar-sha256 <trusted sidecar file SHA-256>
```

The batch wrapper includes the exact sidecar byte SHA-256 and independent
compilation/source fingerprints. The optional SHA pin rejects different bytes.
It is a snapshot identity check, not a signature authenticating an untrusted
file. Python clients can reuse `ExternalUsageSession.open(path, expected_sha256)`
from `csharp_external_query` and call `group`, `usage`, or `batch`. Returned
objects are copies; an open session represents only the original snapshot,
never a live view of disk. Reopen after rebuilding the sidecar.

For independent, interactive CLI queries, a separately pinned compact lookup
can avoid parsing the same large inheritance graphs every time:

```console
python xanylizer.py external-findusage --sidecar external-usage.json \
  --sidecar-sha256 <trusted-sidecar-SHA256> --build-lookup usage-lookup.json
python xanylizer.py external-findusage --sidecar external-usage.json \
  --sidecar-sha256 <trusted-sidecar-SHA256> --lookup usage-lookup.json \
  --lookup-sha256 <trusted-LookupSha256-from-build> --batch requests.json
```

The build validates the complete original sidecar before making the projection
and returns its `LookupSha256`. Keep both trusted hashes from your validated
build; never use a lookup/hash pair from an untrusted source as producer proof.
Every lookup query rehashes the original sidecar and compact file, checks the
original snapshot and validator-source fingerprint, and validates all compact
catalog identities, reference inputs, positions and coanchors through the same
sidecar validator. The projection omits already-validated inheritance graphs
unused by group/identity queries (retaining qualifier ancestry if the catalog
format requires it), plus the redundant target array. The build verifies target
equality before removal; the query restores it from the catalog member list.
The original graph checks are not repeated for each query: this is explicit
reuse of a trusted validated projection, never a semantic binding proof or
replacement for the original sidecar. The reported snapshot retains the
original sidecar SHA. Any changed sidecar, lookup bytes or validator version
requires rebuilding; there is no implicit cache or fallback to stale data.
Use batches/open sessions when queries can be grouped: a compact lookup is
most useful when an AI agent makes separate CLI invocations.

B45 expands exact inherited method lookup (`--inherit-method NAME`), conservative `var` object creation and one-hop typed aliases, exact nominal property receiver chains, and opt-in direct indexer groups (`--indexers`, requested `OWNER::Item`). Indexer keys remain scalar-identity only, and unsupported nominal keys are cataloged but not selected. No name-only fallback.

B46 opt-ins: `--qualifier-ancestry` proves absence of same-spelled inherited members/nested types along an exact source/CLR class chain before accepting simple static qualifiers; incomplete or unresolved facade chains abstain. `--generic-properties` supports exact closed ordinary generic receiver definitions for scalar `Count`/`Capacity`, preserving original TypeDef arity and PropertyDef token. Property/indexer chains use independently attributed nominal return identities. When nested indexers use one Roslyn source anchor, only independently proved AST containment permits multiple exact target IDs, recorded with `IndexerCoanchors`; unrelated conflicts still fail.

B47 additionally proves bounded exact source-method return receivers, verified nested nominal properties/collection receiver identities, and opt-in `--generic-methods` for closed generic ordinary Add/Remove/Contains with exact owner slot identity. `--linq-extensions` admits only the complete verified framework Enumerable.Where overload family and bounded exact Boolean predicate shapes after source-extension shadow checks. Unknown conversions, generic slots, and opaque predicates remain unbound.

### Reusing a trusted local Roslyn verification oracle

To repeat verification of the **same** clean source snapshot without repeating
the external semantic export, use the explicit bundle option:

```console
python tools/verify-csharp-project.py --project Example.csproj --dll path/to/Xanylizer.dll \
  --external-oracle-cache /dedicated/local/cache --require-complete
```

This replaces the plain `--external-oracle` option for that run; the ordinary
source index cache mode remains separate. Each immutable entry pins the project
commit, evaluated source/reference bytes and reference aliases/interop flags,
evaluated properties and analyzer DLL SHA-256. It seals the Roslyn manifest,
all manifest-listed type shards, compiler cache metadata and external sidecar.
The actual Roslyn compiler input key (including actual arguments and runtime)
is recomputed by the C# verifier before reuse. Mismatches or corrupt entries
fall back to full analysis. Python semantic indexing and independent comparison
still execute; reuse is **not** an assertion of Python parity.

Use a dedicated trusted local cache, not an untrusted downloaded bundle. Keep
it outside the checkout, and start verification without a preexisting
`analysis-out`. The summary records `roslyn_oracle_cache: reused` or `full`.
Default verification remains uncached.

B48 adds exact closed generic foreach element receivers, bounded nested ordinary methods with exact nominal class formal and proved reference-subclass conversions, `--generic-indexers` for closed List/Dictionary Item scalar-key owner-slot proof, and Select alongside Where via `--linq-extensions`. Generic slots/open or uncertain receiver identity and overload conversions remain unsupported.

Exact explicit typed foreach receivers, rank-one typed array element receivers, and fully-qualified Designer static qualifiers with representable integral constant cast chains extend bounded external usage proof. No uncertain inferred array, collection, conversion, or namespace/value shadow is admitted.

For exact controlled warm timing after a cold verified external oracle cache run, use `python tools/probe-external-oracle-cache.py --project PROJECT --dll DLL --expected-sidecar-sha256 SHA`. It compares the previously verified cold Roslyn CLI time against one strict cache-hit compiler invocation, validates all immutable artifacts and current compiler inputs, and does not rebuild or modify the Python index. A miss fails closed. Cross-run reuse is only for trusted immutable bundles and identical evaluated physical paths and analyzer/compiler-input identities.

Optional `--trace-positions` (max 16 exact file/line/column anchors) and `--trace-output` emit bounded structural gate diagnostics during the same collector pass, without source text or changing sidecar bytes.

### Additional exact receiver and scalar groups

- Direct static public getter accesses reuse exact CLR type-qualifier proof; no static property write or inferred inherited static property is emitted.
- Ordinary direct static field initializer calls accept exact intrinsic scalar arguments only, with a complete nongeneric containing source-class inventory and explicit qualifier-shadow guards.
- DataRow/indexer scalar keys include explicitly typed `int` loop variables in ordinary block bodies and exact rank-one scalar local/parameter array element reads; unsupported arithmetic, inferred, range and call expressions remain unresolved.
- A unique ordinary own-source call with an explicitly declared closed `List<T>` result can identify a direct receiver or a provably immutable `var` alias, without guessing a generic type argument.
- External hierarchy blocker membership is precomputed only after validated catalog ingestion; no change to exact member evidence, usage bytes or trace ordering.

- Parsed XML documentation comments are not member declarations; they no longer mark an otherwise complete partial class inventory opaque. Actual hidden or unsupported members remain conservative blockers.

- Ordinary non-shadowing `for`/`foreach` bodies retain existing exact lexical external receivers; opaque loop headers, shadowed locals, unsupported scopes and captures still abstain.
- An exact explicit selected, nonstatic source field/property on a complete declared source-class inventory can supply its declared external CLR result for a property chain; no opaque or competing declarations.
- Unique ordinary static method groups permit exact byte/sbyte/short/ushort widening to int only when no competing same-arity member exists. Identity overloads remain preferred; no general conversion or overload guessing.

- An explicitly qualified CLR interface cast on a proven ordinary reference operand can bind a unique public direct zero-argument void interface method; no inherited interface, unknown operand, dynamic type, or competing overload is inferred.
- Exact ordinary non-public indexer metadata is retained only as competitor evidence. Same required arity blocks selection; a provably disjoint required arity does not block a public exact match. Non-public getter edges are never emitted, and the comparator independently rejects same-arity competitor emissions.

## Opt-in automatic external request planning

A qualified member spelling may be missing from the source-declared member
inventory. Build an optional broad syntax candidate DB from the fresh Python
syntax index, then intersect its name counts with public CLR declaration names
from evaluated global references:

```console
python xanylizer.py candidate-build analysis-out/python-syntax/index.json \
  --include-external-names --output candidates.sqlite
python xanylizer.py external-plan --project Example.csproj \
  --msbuild-json evaluated.json --candidates candidates.sqlite \
  --max-names 128 --max-groups 100 --owner-prefix System \
  --member 'System.String::Length' --output request-plan.json
python xanylizer.py external-index --project Example.csproj \
  --msbuild-json evaluated.json --request-plan request-plan.json \
  --inherit-plan --nominal-properties --resolve-forwarders \
  --output external-usage.json
```

The plan is advisory, **not** a FindUsage result. It performs no Roslyn-oracle
lookup and reads no C# source bytes after candidate construction. Exact
declaration catalog validation and semantic binding remain independent.
Suggestions rank by observed syntax count divided by the number of candidate
declaring owners, with deterministic ties. A group limit bounds new suggestions
(1–1,000), not required baseline groups supplied with repeated `--member`.
The optional namespace/owner prefixes narrow discovery; ordinary public
top-level nongeneric owner groups are the first automatic scope. Generic,
nested, and constructor groups can still be supplied explicitly; no full
external-recall claim is made. `--inherit-plan` is opt-in and proves hierarchy
lookup for planned names using existing exact catalog rules. Default candidate
DB and manually requested external-index behavior are unchanged.

The request-plan consumer checks the source commit/fingerprint and evaluated
input digest against the current clean project; it still independently
verifies actual reference bytes and rejects unproved/ambiguous catalog groups.

### Opt-in fixed constructor arity partition

Use `--constructor-arity` with explicit `Owner::.ctor` requests to allow a
partial ordinary constructor group **only** when every declared constructor,
including non-public and unsupported-signature candidates, has an exactly
decoded fixed required arity. Any arity containing an omitted candidate is
excluded in its entirety. Varargs, optional/default parameters, arrays,
opaque/custom-modified signatures and attributed parameters remain fail-closed
on the partial-group path (including nominal params collections). The existing
fully supported constructor path is unchanged.

Catalog rows on this path carry the same sorted `ConstructorArityBlockers`
list of excluded MethodDef tokens and arities, and the catalog declares
`ConstructorArity: true`. The validator rejects overlap with retained targets,
inconsistent groups or retained arities; the oracle comparison counts matching
excluded identities separately as `catalog_constructor_arity_blocked`. It
never treats a blocker as a target or an emission. Existing exact intrinsic
argument and explicit `new` anchor requirements still apply.

### Exact ordinary String.Trim overloads

The explicitly requested `System.String::Trim` group retains every exact public
ordinary instance overload in the supported CLR shape: parameterless and
`char[]`, with a separate fixed `char` overload where defined. The vector
competitor keeps its exact MethodDef identity but is not emitted or counted as
a supported operation; its applicability (including any expanded params call)
is intentionally not inferred. Only a fixed parameterless or exact char
identity call may emit, and a fixed candidate wins over possible params
expansion. Unknown/inaccessible/duplicate declarations, incomplete groups,
wrong argument shapes, and the desktop char→params expansion abstain.

### Additional exact initializer and extension receiver shapes

- Direct whole auto-property initializer static getter reads can prove a fully guarded CLR qualifier from a complete source/CLR ancestry and exact auto-accessor shape. Nested or expression-body initializers abstain.
- The first explicit by-value `this` parameter of a static ordinary method in a static nonnested nongeneric source class retains its exact declared external receiver type; byref, scoped, captured, opaque and invalid contexts abstain.

### Prioritizing ambiguous member names

The broad candidate planner uses direct explicit receiver spellings when present
in the existing SQLite columns. A fully qualified spelling (or C# intrinsic
keyword) matching a discovered declaring owner receives full ranking weight;
a simple spelling uniquely matching one candidate owner receives half weight.
Other occurrences retain the distributed name-frequency score. The broad
candidate DB may also retain a syntactically fully qualified receiver as a
`qualified_receiver_syntax` hint (not a type binding). Root lexical types of
chains, implicit types, conditional accesses and source-bound positions are not
used as direct receiver hints. Suggestions report the two hint counts.
This affects ranking only; the exact catalog and binder still must prove each
reference independently. Existing required requests remain preserved.
A new broad candidate DB also records planning-only dotted receiver prefixes.
If an unbound matched prefix has no known lexical/source-bound root or local
alias and a unique public top-level CLR TypeDef from the evaluated references
matches its receiver chain, that prefix occurrence contributes 1/32 of its
normal name-frequency weight. This is not a namespace/type binding; candidate
rows and ordinary value-member occurrences remain queryable unchanged.
Suggestions report raw SyntaxCount, QualifierPrefixHints, and
EffectiveSyntaxCount. The planner chooses the name budget after discounting;
older DBs without prefix contexts keep the previous ranking.


### Exact scoped and inferred receiver groups

- An explicitly typed single local declared by an ordinary `using (...)` resource declaration may supply its CLR receiver within the guarded resource body, including an ordinary nested loop collection expression. Multiple/inferred resources, opaque captures and shadows abstain.
- Static dictionary delegate field lambdas can use the exact declared Action parameter slots through the existing field-lambda context proof; only an ordinary statically declared callback, local scope and direct receiver/key slot are accepted.
- A single immutable `var` initializer that is an exactly selected external getter/indexer chain can retain its declared external receiver identity. Exact static source scalar getter/field proofs may supply a supported indexer key. Unstable aliases or opaque/instance source getters abstain.

- A qualified explicitly declared closed List receiver from complete source property/field evidence, ordinary non-shadowing loops, exact typed for index keys and bounded class-slot member chains retains exact generic Add/Item/Count identity. Exact interpolated string argument selects only a proved List<string> receiver; opaque aliases and captures abstain.

- Direct ordinary foreach collection expressions can retain an exact previously declared nonshadowed receiver, including a single explicit var creation or one-hop alias; await/ref/deconstruction/opaque header scopes abstain.
- A closed List slot with an exact nested nongeneric source DTO can supply its member identities only when its full containing type chain and accessibility are verified. No generic enclosing, opaque, inaccessible or ambiguous source type proof.

### Reusing trusted local syntax and CLR metadata models

The external collector accepts the same opt-in model DB as `syntax-index`:

```console
python xanylizer.py syntax-index Example.csproj --evaluated evaluated.json \
  --model-cache /outside/project/models.sqlite
python xanylizer.py external-index --project Example.csproj \
  --msbuild-json evaluated.json --member 'System.String::Length' \
  --model-cache /outside/project/models.sqlite --output external-usage.json
```

Use only a trusted local DB outside the project checkout and output files.
Syntax reuse requires the exact raw and preprocessed file hashes and parser
fingerprint; CLR metadata reuse additionally requires the actual assembly SHA
and **identical** selected member-name inventory. Source and external passes
can have different inventories, so a shared DB may reuse syntax but not CLR
metadata on the first external pass. It never substitutes a superset, skips
source/reference byte checks, or reuses semantic declarations/bindings.
The external member identity catalog is still independently decoded from
reference bytes on each run. Cold cache writes can take longer; warm hits are
reported in the CLI timing/telemetry only, and don't change the exact sidecar,
trace output, or existing source V2 index.

### Exact scalar expression chains

A bounded expression receiver can use the intrinsic result of a previously
proved ordinary catalog MethodDef, PropertyDef or indexed getter, rather than
guessing from the member name. Ordinary scalar source call arguments and
exact Int32 addition/subtraction are supported only after their operands
independently prove the required static type. Unknown delegates, conditional
access, other arithmetic, nominal-conversion and unsupported call shapes
abstain. The transient per-file proof cache does not change the default
source V2 index or persisted sidecar data.

### Opt-in explicit attribute constructor edges

With `--qualifier-ancestry` and `--attribute-constructors`, explicit
`OwnerAttribute::.ctor` requests also prove member-level attribute uses.
The independent Python collector resolves ordinary or fully-qualified attribute
names including the C# `Attribute` suffix rule, demands a unique eligible
namespace/type with complete lexical and inherited type-name absence, and
proves exact CLI ancestry to `System.Attribute` in the same framework core
reference as `System.Object`. Only positional literal string, Boolean,
Int32, and zero-argument exact public ordinary constructors are emitted.
Alias/escaped names, ambiguous exact/suffix types, named arguments, conversions,
null, opaque scopes and targeted or non-member attribute lists abstain.

The edge is `Read` at the complete attribute name start, matching Roslyn's
`AttributeSyntax` position. No additional `Unknown` edge is emitted for the
child simple name. The oracle's unsupported operation count remains independent.
This mode does not affect ordinary object creation or the default source index.

### Reusing previous request names without rediscovery

If only binder implementation or evaluated JSON serialization changed, preserve
previous selected/required owner-member groups without rebuilding the structural
candidate DB or passing hundreds of command-line arguments:

```console
python xanylizer.py external-index --project Example.csproj \
  --msbuild-json current-evaluated.json --prior-requests previous-plan.json \
  --inherit-plan --nominal-properties --resolve-forwarders \
  --output external-usage.json
```

`--prior-requests` accepts the recognized request-plan format, but treats **only
its Requests strings** as repeated explicit mandatory `--member` arguments.
Prior source/evidence digests are not current input proof. The collector still
requires the current clean source checkout and evaluated reference bytes,
decodes an independent exact declaration catalog, binds every position anew,
and rechecks current compiler inputs. The strict `--request-plan` option is
unchanged and still requires its exact current evidence. Prior plans can be
repeated and combined with a strict current plan or explicit `--member`; no
previous request is discarded. `--inherit-plan` applies to planned names from
both current and prior files (except constructors).

With explicit `--resolve-forwarders`, inherited class member lookup may now
consume an independently converged forwarded top-level TypeDef chain too.
The graph retains the exact facade and concrete binary identities; assembly
reference mismatch is permitted only through that verified facade chain
and never for a same-module base. Unknown/ambiguous/alias-only forwarding,
nearer hidden declarations and malformed chains remain blockers. Without
the flag, forwarded class owners still abstain.

For receiver typing only, an exact ordinary `System.Convert.ToString(value)`
static qualifier may prove String when the complete CLI declaration inventory
matches the 36 desktop/modern String-returning overload signatures and the
single by-value operand has a fixed exact formal identity. This does not
publish a Convert invocation edge when the member was not requested.
Unknown or conversion-only operands, null, two-argument/radix calls, malformed
overload groups and source-shadowed qualifiers abstain.

Explicit `System.Array` member requests may use an actual CLR array
declaration as the receiver. The proof starts from array-type syntax on
ordinary lexical locals or parameters (including by-value params/extension
parameters and exact ref/in parameters), explicit/new-array initializers,
or an independently inventoried readable source array field/property.
Rank-one, multidimensional, jagged and known type-parameter array declarations
remain arrays regardless of element type. A legacy collection-to-vector
binding encoding alone is never accepted. Ordinary array Length/Rank/
LongLength reads in index-key addition or subtraction, including an index
assignment's key, retain getter-Read semantics. Unknown call results,
stackalloc, target-typed collections, dynamic values and opaque scopes abstain.

### Explicit enum constructor arguments

With nominal properties and qualifier ancestry enabled, repeat
`--constructor-enum Fully.Qualified.EnumType` to permit positional exact
constructor arguments of those enum types. The catalog independently resolves
the formal signature TypeDef/TypeRef to an exact CLI enum definition and
records its public static literal same-TypeDef fields, with FieldDef tokens
and constant-table evidence. Every declared constructor must already have
proved fixed required arity on this new path. Scope and static qualifier
proofs exclude unknown/aliased/shadowed names; only a directly named enum
constant is admitted, not arbitrary arithmetic, enum conversion or a
nominal class argument.

For a representable plain Int32 literal to Byte, the only allowed extra
conversion, every same-arity competitor must have that same Byte formal
at the converted coordinate. The remaining selected formals are exact
identities, and each competitor must differ in an identity coordinate;
no ambiguous or arbitrary overload ranking is attempted. Explicit
representable integral casts and ordinary declared scalar arguments retain
their exact intrinsic identities. Existing scalar constructor and attribute
modes are unchanged.

- Exact selected external/source scalar getter or safe two-string concatenation may supply an ordinary scalar indexer key, including a getter read on the left index assignment. For `var` loop index, only a directly inferred literal Int32 declaration is accepted.
- Exact source-to-CLR property roots retain lexical proof in ordinary nonshadowing loop bodies and collection headers. An unqualified inherited getter used as an ordinary member receiver is emitted only with exact complete class/CLR ancestry and lexical type/value shadow guards; unqualified indexer anchor uses the getter internally without publishing conflicting coanchor getter evidence.

Ordinary identifier receivers may also use the existing exact positive
declaration-pattern proof: the right side of a proved short-circuit condition
or a dominated branch/negative-return guard supplies the declared static
type. Opaque assigned-pattern, anonymous captures and nonpositive paths
continue to abstain. A proved Object-valued DataRowView indexer therefore
supports the ordinary Object.ToString declaration, not a runtime override.

- Ordinary local functions admit only exactly declared own parameters/locals as external receivers; captured outer fields/locals and opaque inferred scope abstain.
- A direct exact unqualified inherited getter followed by a direct exact indexer can publish a shared anchor only with serialized strict getter-first span evidence and identical returned TypeDef/next owner identity. Exact query validator checks all evidence; arbitrary same-anchor conflicts remain rejected. Compact lookup engine pin includes the getter identity validator.

With both attribute-constructor mode and explicit constructor enum domains
enabled, a direct positional enum field such as
`[DesignerSerializationVisibility(DesignerSerializationVisibility.Hidden)]`
can use the same exact CLI TypeDef/FieldDef proof. In the special suffix
lookup case where the exact short type is the proved non-attribute CLR enum
and the matching suffix class is its attribute, the non-attribute enum is
not an eligible attribute-name candidate. This exception requires the
exact enum constructor formal evidence, not a spelling heuristic. Ordinary
attribute-name ambiguity remains fail-closed.

Enum qualifiers in argument expression position also require absence of
lexical value/type shadows. Only direct named enum constants with exact
identity apply; no enum conversion, numeric narrowing, OR combinations,
aliases, named arguments or duplicate Unknown edges are produced.

The explicitly requested ResourceManager.GetObject group retains both genuine
public ordinary signatures (string) and (string,CultureInfo) and exact
same-module CultureInfo TypeDef evidence. The binder accepts only an exact
string key and optional exact lexical CultureInfo argument (when matching the
two-argument declaration), including direct same-owner readable static source
fields/properties in static contexts. ComponentResourceManager's inherited
method requires the ordinary hierarchy proof. Unknown, null, derived nominal
conversion, source-shadowed and incomplete overload groups abstain.
