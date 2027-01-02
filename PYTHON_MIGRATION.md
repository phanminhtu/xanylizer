# Python migration

Baseline 2026-12-28, main at f1a4291e, package version 4.13.6. The source and current tests define the contracts below. Cloud has Python 3.12 and Git. GitHub Actions runs .NET integration tests on Windows and Ubuntu. Full Roslyn output equivalence remains unverified.

## Phase 0 — inventory

The C# entry point is Program.cs. It dispatches Python commands to xanylizer.py and loads C# projects through MSBuild evaluation and Roslyn compilations. IndexV2.cs writes the existing V2 manifest, type shards and cache records. query_index.py consumes the published format. context_index.py combines queries, source excerpts and Markdown rules. Preserve these contracts while migrating.

| Command or API | Input and output | Current implementation and dependency | Migration and acceptance |
|---|---|---|---|
| projects, project-info | Root or project and optional index path → JSON project paths or index status | xanylizer.py, index_all.discover, deepfull.project_path, query_index | Python implemented. Test exclusions, missing index and wrong-project index |
| files | Root, suffixes and paging → source candidates | index_all.discover_files uses Git or filesystem discovery | Python implemented. This does not evaluate MSBuild Compile items |
| index-all | Root, dry-run, skip-fresh, exclude, report → project report | index_all.py discovers projects and launches .NET for indexing | Discovery and reporting in Python. Index generation still depends on the selected backend |
| deepfull | Project, optional target → rebuilt index and report | deepfull.py orchestrates .NET, lookup generation and diagnostics | Orchestration in Python. Verify generated artifacts and cleanup with a built DLL |
| index | csproj, xcodeproj, platformio.ini or compile_commands.json → V2 manifest and shards | Program.cs, IndexV2.cs. C# uses Roslyn and MSBuild. C/C++ uses LibClang via analyze_cpp.py. iOS uses analyze_ios.py and optional LSP or Xcode index store | C# semantic generation remains Roslyn. Preserve schema and compare identical input and configuration |
| diagnostics | Project → compiler and workspace diagnostics | Program.cs, Compilation.GetDiagnostics | Keep Roslyn until independent diagnostics are verified |
| refs, members, inheritance | Project and target names → JSON declarations, references or hierarchy | Program.cs, SymbolFinder.FindReferencesAsync, INamedTypeSymbol and SemanticModel | Direct commands use Roslyn. Indexed equivalents are read-only and have snapshot coverage limits |
| designer, designer-move | Project, form and optional apply hash → control inventory or validated edits | DesignerMining.cs, DesignerControls.cs, semantic model, symbols and compilation diagnostics | Retain Roslyn. Compare detected controls and exact edits on Windows fixtures |
| replace --named-arguments add/check/remove | Project, file, preview/apply and diff options → bound argument edits | NamedArguments.cs, IArgumentOperation, GetSymbolInfo, SymbolEqualityComparer | Keep Roslyn. Differential tests must cover overloads, optional, params and ref arguments |
| replace --safe-get-object-value | Project and preview/apply options → validated edits | SafeReplacement.cs, GetTypeInfo, GetDeclaredSymbol, GetSymbolInfo, compilation diagnostics | Keep Roslyn. Require equivalent binding and clean compilation |
| replace --list-rules / --template-rule | Rule, project, file or directory, preview/apply and diff → edits | TemplateReplacement.cs, semantic type and property checks | Keep Roslyn. Validate source encoding, conflicts and compilation |
| query | Path, target, paging, kind and detail → JSON | query_index.py reads V1/V2, lookup pages and shards | Python implemented. Index.query shares a bounded session cache. Test parity with one-shot queries |
| query status, stats, diagnostics | Index path → freshness, counts or diagnostics | query_index.py, Git and shard hashes | Python implemented. Check dirty sources and missing or changed shards |
| query lookup, tim, lookup-path, build-lookup | Symbol name, kind, extension or Vietnamese matching → paged matches or lookup pages | query_index.py, SHA-256 buckets and JSON | Python implemented. Preserve bucket format and index digest checks |
| query search, symbol, typed, members, inheritance, derived, refs, calls | Target, paging and filters → indexed symbols or edges | query_index.py, V2 shards and manifest | Python implemented for available index levels. Coverage is limited by producer diagnostics and unresolved references |
| query source | Symbol ID, index, optional source root, paging → bounded declaration lines | Index.source uses V2 source spans without Git | Python implemented. Missing spans, files and paths outside the source root are reported. Verify source freshness separately |
| query dependencies | Exact type, direction, depth and edge limit → cross-type reference graph | Index.dependencies traverses existing V2 shards | Python implemented. External types are reported without traversal. Cycles are visited once and truncation is explicit |
| query strings | Root, encoding-errors and paging → suspected encoding problems | query_index.py scans tracked text | Python implemented. Candidate repairs require review |
| context, capabilities | JSON plan, budget, paging, index path → bounded context or protocol description | context_index.py, markdown_index.py, Index | Python implemented. Preserve source bounds, warnings and omitted rules |
| replace | Search pattern, replacement, types and file scope → preview or hash-checked edits | replace_pattern.py, Tree-sitter C#; optional exported type snapshot | Python structural matching. Do not treat syntax or supplied types as full semantic binding |
| literal | JSON edit plan, root, apply hash → preview or checked writes | replace_code.py, standard library | Python implemented. Preserve encoding and reject stale previews |
| align | File scope, tab size, preview/apply → alignment edits | align.py | Python implemented. Preserve existing formatting behavior and apply safeguards |
| codex-audit | Session, days, compare, detail, causes and format → usage report | codex_audit.py, local JSONL logs | Python implemented. Retain unknown values and avoid exposing raw prompts |
| C/C++ analysis | Compilation database or PlatformIO, compiler and headers → V2 index | analyze_cpp.py, LibClang, optional orjson, toolchain | Python backend exists. Compare translation units and diagnostics with cache disabled |
| iOS analysis | Xcode project, optional LSP or index store → V2 index | analyze_ios.py, ios_lsp.py, ios_indexstore.py, Tree-sitter and Apple tools | Partial Python backend. Validate on macOS with Xcode |

### Existing test coverage and risk

| Feature | Existing tests | Migration risk |
|---|---|---|
| Discovery, batch and deepfull | test_index_all.py, test_deepfull.py, test_python_api.py | Low for discovery, high for build orchestration |
| Index export and cache | test_index_metadata.py, test_external_methods.py, test-csharp-cache.ps1 | High for C# semantics and cache invalidation |
| Query, lookup and context | test_query_index.py, test_lookup.py, test_context_index.py | Low for format-preserving reads, high if producer coverage changes |
| Guidance and encoding | test_agent_guidance.py, test_query_index.py | Medium for path and encoding differences |
| Designer and semantic replacements | test_designer_controls.py, test_named_arguments.py, test_safe_replacement.py | High. Tests require a built .NET tool. Validate binding and edits on fixtures |
| Structural and text edits | test_replace_pattern.py, test_replace_code.py, test_align.py | Medium to high. Preserve bytes and reject stale previews |
| Audit | test_codex_audit.py | Medium for evolving log formats |
| C/C++ and iOS | test_analyze_cpp.py, test_analyze_ios.py, test_ios_lsp.py | High for platform and compiler-specific coverage |

The existing tests exercise specific behavior. They do not establish full Roslyn equivalence. Add differential fixtures for each new semantic capability before changing its default engine.

The V2 index stores snapshot-local IDs, source positions, type hierarchy and reference edges. The manifest records source and compilation fingerprints, engine, analysis level, diagnostics and unresolved candidates. IndexV2.cs manages C# cache identity using source, compiler arguments, references and runtime identity. The Git-local cache must not be mistaken for incremental compilation. query_index.index_status verifies Git state and shard hashes. A fresh index can still be incomplete.

### C# dependency map

| Source | Roslyn or build dependency | Replacement difficulty |
|---|---|---|
| Program.cs LoadProject | MSBuild evaluation, compiler arguments, references, AdhocWorkspace, Project.GetCompilationAsync | High. XML alone cannot evaluate conditional projects, imports and generated files |
| Program.cs index analysis | SyntaxTree, GetDeclaredSymbol, GetSymbolInfo, GetSemanticModel, GetOperation, SymbolEqualityComparer | High. Declaration syntax does not resolve overloads, conversions or external symbols |
| Program.cs refs | SymbolFinder.FindReferencesAsync, GetEnclosingSymbol, operation kinds | High. Compare implicit and external references separately |
| IndexMetadata.cs | ISymbol, INamedTypeSymbol, OriginalDefinition, FindImplementationForInterfaceMember | High for semantic identity and interface mapping |
| IndexV2.cs | Compilation syntax trees and metadata references, PE file hashes | Medium for storage and hashing, high for compiler input equivalence |
| DesignerControls.cs, DesignerMining.cs | Syntax nodes, GetTypeInfo, GetDeclaredSymbol, GetSymbolInfo, inheritance | High for safe control identification |
| NamedArguments.cs, SafeReplacement.cs, TemplateReplacement.cs | IArgumentOperation, IMethodSymbol, IPropertySymbol, conversions and GetDiagnostics | High. Preserve binding and reject uncertain rewrites |

## Technology assessment

These are initial source and documentation findings. No alternative has been shown equivalent to Roslyn on the target repositories. Recheck licenses and supported versions before distributing dependencies.

| Technology | Scope and decision |
|---|---|
| [Tree-sitter](https://github.com/tree-sitter/py-tree-sitter) and [C# grammar](https://github.com/tree-sitter/tree-sitter-c-sharp) | Existing Python integration provides incremental concrete syntax trees and byte spans. Grammar documents differences from C#. No compiler symbol, overload or conversion resolution. Native wheels are required. Existing requirements pin versions. Test syntax coverage before extending |
| [ANTLR C# grammar](https://github.com/antlr/grammars-v4/tree/master/csharp) | Grammar and generated parsers can provide syntax. Runtime and generated code add dependencies. No semantic binding is supplied. Inspect grammar-specific licenses. No replacement justified yet |
| [dnfile](https://github.com/malwarefrank/dnfile) | MIT Python PE/CLR metadata reader with pefile dependency. Candidate for assembly tables and signatures. Does not evaluate projects or resolve C# expressions |
| [dncil](https://github.com/mandiant/dncil) | Python CIL disassembly for method bodies. Useful for optional IL inspection. Does not replace source binding or project evaluation |
| [Python.NET](https://pythonnet.github.io/) | Interoperates with CLR. Useful for a transitional adapter with a runtime installed. Does not remove the .NET dependency |
| [SQLite](https://docs.python.org/3/library/sqlite3.html) | Standard-library access to local relational storage. Can support indexed queries and transactions. Keep current shards until measurements show a storage bottleneck |
| [Serena](https://github.com/oraios/serena) | LSP-based navigation and editing orchestration. Server capabilities and runtime determine accuracy. Study its workflow; review GPL terms before reusing code |
| [Sourcegraph SCIP](https://github.com/scip-code/scip) and [LSIF](https://microsoft.github.io/language-server-protocol/) | Exchange formats for indexed navigation. Neither produces C# semantics. Consider adapters after contract tests. LSIF is described alongside LSP in the linked specification |
| [Code Property Graph](https://github.com/joernio/joern) | Joern demonstrates graph-based analysis with additional language frontends and infrastructure. Graphs need trustworthy extracted facts. Defer until concrete flow queries justify the cost |
| [Language Server Protocol](https://microsoft.github.io/language-server-protocol/) | Defines navigation, references and rename requests. A server supplies semantics and may require .NET. Report backend and coverage explicitly |
| [MSBuild](https://learn.microsoft.com/en-us/visualstudio/msbuild/evaluate-items-and-properties) | Evaluated items and properties depend on imports, conditions and targets. Consume exported build evidence where available. Fail explicitly when inputs cannot be evaluated |
| Other Python static analysis | Existing structural matching and source audit are useful for bounded tasks. Python analysis tools do not automatically provide C# binding. Benchmark candidates against Roslyn before adopting |

## Phase 1 and 2

The public Python entry point is xanylizer.py. It uses the existing index format and query implementation. No MCP, .NET or third-party packages are needed to read an existing C# index.

```python
from xanylizer import Index, context, discover_files, discover_projects, project_info

projects = discover_projects("path/to/root")
info = project_info("path/to/project.csproj")
if info["status"]["fresh"]:
    index = Index(info["index"])
    print(index.query("members", "Example.Type"))
    print(index.query("refs", "Example.Type.Method", limit=20))
    print(index.source("Example.Type#1", limit=20))
    print(index.dependencies("Example.Type", direction="out", depth=2, limit=20))
```

```powershell
python xanylizer.py projects R:\Projects --exclude build
python xanylizer.py project-info R:\Star\Star.csproj
python xanylizer.py query status --path R:\Star\analysis-out\index.json
```

Index sessions read the manifest once and cache at most 32 shards. Reopen after a manifest change. Do not run publication concurrently with queries. A status of fresh describes source and shard checks, and does not guarantee complete semantic coverage. Project discovery follows the same exclusions as index-all. project-info prefers a project-specific batch index when present and checks the project name.

## Phase 3 — syntax foundation

### Python C# declaration index

The opt-in syntax index uses the supplied MSBuild Compile list and
DefineConstants. Export them for the intended configuration first.

```powershell
xanylizer index PROJECT.csproj --engine python --configuration Debug
xanylizer index PROJECT.csproj --engine python --framework net9.0 --replace
dotnet msbuild PROJECT.csproj -nologo -p:Configuration=Debug -getProperty:MSBuildProjectFullPath,TargetFramework,DefineConstants -getItem:Compile > msbuild.json
xanylizer index PROJECT.csproj --engine python --evaluated msbuild.json
xanylizer query members Namespace.Type --path PROJECT_DIR/analysis-out/python-syntax/index.json
xanylizer query status --path PROJECT_DIR/analysis-out/python-syntax/index.json
```

The default index engine remains Roslyn. The Python engine evaluates MSBuild
automatically unless an export is supplied. Multi-target projects require
`--framework`. The index is written to `analysis-out/python-syntax`.
Use `--replace` to rebuild an intact index from the same project. Unknown
files or modified shards prevent replacement. The manifest marks the engine as
`PythonTreeSitter` and the analysis level as `Syntax`. It records source
hashes and the Git tree fingerprint. Status verifies both. The evaluated
Compile list and compiler options are unverified. The index contains named
type and member declarations. Overloads have separate positions. It records
`SyntaxInvocation` candidates for explicit `this.Name()` calls, calls
through typed parameters and local variables, and `this.field.Name()` or
`this.Property.Name()` through instance members. Members can be declared in
another partial file. Source types may be globally qualified or simple names
in the same namespace. Compilation-unit and global aliases to `global::` types
are supported. Simple names can be resolved in a known source hierarchy when
no nested type shadows the name. Unknown bases, generic scopes and conflicting
aliases or nested types are skipped. Instance fields and properties can be
used as unqualified receivers when no local name may shadow them. Inferred
locals and static fields remain unsupported. Inherited calls through typed
receivers require public methods. Direct `base.Name()` and ancestor fallback
support restricted source method groups.
A unique method
name is accepted as a candidate. Overloads can be selected for supported
scalar arguments and non-generic instance signatures using identity and
numeric widening. Optional, named, by-reference, generic, ambiguous and
unsupported overloads are skipped. Unqualified and nested function calls
are skipped. Explicitly typed scalar locals are recognized in enclosing blocks.
Inferred locals and unsupported scopes are skipped. These references are inferred. Bound types,
inheritance and compiler diagnostics are unavailable. A fresh
syntax index always reports `complete: false`. Keep Roslyn indexes for
semantic queries and validated edits.

Compare emitted invocation candidates against a fresh Roslyn index from the
same project and Git tree with

```powershell
python tools/compare-csharp-syntax-index.py PROJECT_DIR/analysis-out/python-syntax/index.json PROJECT_DIR/analysis-out/index.json
```

The comparison checks target declaration positions. It fails for mismatched
or unverified edges and for an empty result. It measures emitted edges only.

The `syntax` command and `csharp_syntax.analyze` inspect source using the existing Tree-sitter C# dependency. They emit lexical owners, declaration kinds, modifiers and byte spans. UTF-8 and BOM-marked UTF-16 are supported. Parsing preserves the original bytes and line endings. Preprocessor conditions are not evaluated. Opaque else/elif regions are reported separately and may contain declarations absent from the result. Symbol identity, binding, overloads and safe edits remain unimplemented. No index is published by this command.

The parser was run on the eight Xanylizer C# files without Tree-sitter error nodes. This checks grammar acceptance of these files. It does not establish semantic equivalence or full declaration coverage. Tests cover nested declarations, BOMs, CRLF, invalid input, paging and parser errors.

Use `python tools/compare-csharp-syntax.py INDEX TYPE --source-root ROOT` to compare declaration positions against one verified V2 type shard. The source must correspond to the indexed revision. The comparison checks positions only and exits nonzero for missing positions or read errors. A match does not verify symbol identity or binding.

The CreateModel snapshot at `b5dba45f` matched 46 of 46 indexed declaration positions for `CreateModel.CSharpClassReplacement`. This sample exposed missing local declarations, which were added to the syntax extractor. Broader coverage and semantic comparison remain open.

## Phase 4 — project evidence foundation

`python xanylizer.py project-evidence PROJECT.csproj --root ROOT` reports selected MSBuild properties, items, imports and their conditions as written in the project. Literal local reference hint paths are fingerprinted with SHA-256. Additional files can be supplied with `--assembly PATH`. Paths are resolved relative to the project and must remain within the evidence root. PE/CLI headers provide machine and metadata version information without loading the assembly.

The report is explicitly unevaluated. Imports, SDK defaults, conditions, globs, property expansion, package resolution and assembly identities still require build evidence. Header recognition does not validate a complete CLR assembly or resolve dependencies.

An optional `--evaluated msbuild.json` imports selected properties and items from MSBuild JSON. Include `MSBuildProjectFullPath` to verify the project path. The report records the export hash and whether target results are present. It cannot verify when or under which toolchain the export was produced. The static section remains unevaluated.

MSBuild 17.8 and later support [getProperty and getItem](https://learn.microsoft.com/en-us/visualstudio/msbuild/evaluate-items-and-properties). Without a target these options return evaluation values. Evaluation may still execute MSBuild property functions, so run it only for trusted projects. For example in PowerShell

```powershell
dotnet msbuild Xanylizer.csproj -nologo '-getProperty:MSBuildProjectFullPath,MSBuildVersion,Configuration,TargetFramework' '-getItem:Compile,Reference,ProjectReference,PackageReference' | Set-Content -Encoding utf8 msbuild.json
if ($LASTEXITCODE -ne 0) { throw 'MSBuild evaluation failed.' }
python xanylizer.py project-evidence Xanylizer.csproj --evaluated msbuild.json
```

The export is not a compiler invocation or a resolved assembly list. Requesting `ReferencePath` alone during evaluation may return no items.

## Phase 5 — type declaration catalog foundation

`python xanylizer.py type-catalog PROJECT.csproj --evaluated msbuild.json --root ROOT` reads the supplied Compile items inside the root and catalogs lexical type declarations. Use `--type 'Namespace.Type'` for an exact key. Generic arity uses a backtick, nested types use `+`, and file-local keys include the relative file path. The catalog records partial declarations, duplicate conflicts, source hashes and byte locations.

The catalog is not a semantic symbol table. It does not resolve references, aliases, inheritance or overloads. By default it does not select conditional branches. Opaque branches, missing files and parser errors are reported as issues and make the CLI exit nonzero. A conflict in conditional code is only a candidate conflict. The MSBuild export and source freshness are unverified.

### Conditional source projection

Export MSBuild properties and Compile items for the desired configuration, then run

```powershell
dotnet msbuild PROJECT.csproj -nologo -p:Configuration=Debug -getProperty:MSBuildProjectFullPath,TargetFramework,DefineConstants -getItem:Compile > msbuild.json
python xanylizer.py type-catalog PROJECT.csproj --evaluated msbuild.json --configured
python xanylizer.py type-uses PROJECT.csproj --evaluated msbuild.json --configured --bases
python xanylizer.py preprocess FILE.cs --define "DEBUG;FEATURE"
```

The configured catalog selects branches using the exported `DefineConstants`,
including file-local `#define` and `#undef`. It preserves byte offsets and line
endings. The standalone command reports directives and the source hash. Supported
encodings are UTF-8 and BOM-marked UTF-16. Unsupported literals, directives and
expressions produce an error for the affected file. Single-line interpolation
supports quoted expressions. Single-dollar raw interpolation supports simple
identifier holes, including across lines. Interpolated verbatim strings,
multi-dollar raw interpolation and complex or multiline holes remain unsupported
when directive scanning is needed.

MSBuild evaluation can omit symbols added later by SDK targets. The export must
match the compiler's actual symbols for the configuration and target framework.
The catalog reports `compiler_options_verified: false`. Directives such as
`#nullable`, `#line` and `#pragma` are removed from the syntax projection and
their compiler effects are not modeled. This mode is read-only and does not
authorize rewrites. See the [C# lexical specification](https://learn.microsoft.com/en-us/dotnet/csharp/language-reference/language-specification/lexical-structure#65-pre-processing-directives).

For compiler-backed symbols, first build a fresh semantic Roslyn index with
`xanylizer index PROJECT.csproj`, then pass its manifest

```powershell
python xanylizer.py type-catalog PROJECT.csproj --evaluated msbuild.json --index analysis-out/index.json
python xanylizer.py type-uses PROJECT.csproj --evaluated msbuild.json --index analysis-out/index.json --aliases --scopes
```

The index records uniform C# parse options and UTF-8 text hashes for source
trees under the project root. The commands require a fresh semantic index for
the same project and reject individual files whose text does not match.
Older indexes and projects with differing parse options require a rebuild or
the MSBuild-only mode. The number of verified files is reported in
`configuration.compiler.verified_source_files`. The MSBuild Compile list may
omit generated or configuration-specific files, so `compile_list_verified`
remains false. The index does not establish that the supplied MSBuild export
contains the entire compilation.

To compare declaration positions with the compiler index, run

```powershell
python tools/compare-csharp-catalog.py PROJECT.csproj analysis-out/index.json --evaluated msbuild.json --strict
```

The report separates missing and extra positions, name differences and names
whose generic or file-local format remains unverified. Strict mode fails on
differences and catalog issues. The Verify workflow also indexes Xanylizer's
own project in a clean checkout and records a diagnostic report in
`analysis-out/csharp-catalog-comparison.json`. Compiler-generated anonymous
types and the top-level program are reported separately when their source
positions match the corresponding syntax. The self-check fails on remaining
declaration differences or catalog issues. It does not establish full semantic
equivalence.

### Type-use candidates

`python xanylizer.py type-uses PROJECT.csproj --evaluated msbuild.json --bases` lists base-list syntax with the declaring type and possible catalog matches. Omit `--bases` for other supported type contexts. Use `--owner` or `--file` to filter results. The file option limits usage analysis after the declaration catalog is built.

Names are matched by spelling and generic arity. Global-qualified names require an exact catalog key. Other names can match multiple declarations. Empty candidates can mean external or unsupported types. Scope, aliases, accessibility, type parameters, active preprocessor branches and compiler binding are not resolved by default. File-local types are excluded from candidate matching. The output does not authorize edits.

Add `--configured --aliases` to select active branches and report
`alias_hint` for supported file-local using aliases. Targets must be explicitly
global and non-generic. Namespace blocks and file-scoped namespaces are checked
from the use site outward. Potential type-name and type-parameter shadowing is
skipped. Global using aliases, extern aliases and generic targets are outside this check.
`Alias::Name` is supported for namespace aliases. The original `candidates` remain unchanged. An alias hint
can contain no source match or multiple matches and does not establish binding.
See the [C# namespace specification](https://learn.microsoft.com/en-us/dotnet/csharp/language-reference/language-specification/namespaces).

Add `--scopes` to include ordered `scope_hints` for direct declarations in
enclosing types and namespaces. For example,

```powershell
python xanylizer.py type-uses PROJECT.csproj --evaluated msbuild.json --configured --aliases --scopes --bases
```

The hints omit imported namespaces and inherited members. Type parameters and
file-local aliases can suppress hints. A hint can list multiple declarations
and does not establish compiler binding.

`tools/compare-csharp-bases.py PROJECT INDEX TYPE --evaluated msbuild.json --configured --aliases --scopes`
reports name-based hint comparisons with the indexed base types. It preserves
the original candidate comparison in the output. A successful comparison
establishes name agreement only. Conditional source still requires compiler
configuration verification before an edit can be approved.

`tools/compare-csharp-bases.py PROJECT INDEX TYPE --evaluated msbuild.json` compares direct base-list candidate names against a V2 manifest for a non-generic source type. It omits implicit framework bases and reports missing, extra and uncertain names. The source and index must be from the same revision. A name match does not establish binding.

Use `query at TYPE --path INDEX --file FILE --line N --column N` to inspect declarations and references at an exact indexed position in one type shard. Lines and UTF-16 columns are one-based. `Index.at` verifies the shard hash and returns indexed overload signatures where available. Foreign symbol IDs are unavailable in that shard. Source freshness remains unverified.

### Method candidates

`python xanylizer.py method-candidates PROJECT.csproj --evaluated msbuild.json --owner Namespace.Type` lists same-type methods for unqualified and `this`-qualified calls. Explicit generic arity filters candidates. Inherited, extension, receiver-qualified and local-function binding are outside the scope. Argument conversions and overload selection are not implemented.

`tools/compare-csharp-methods.py PROJECT INDEX TYPE --evaluated msbuild.json` checks whether the indexed Roslyn declaration is present among candidates. This measures candidate recall, not selection accuracy. Source paths and positions must match the indexed revision. The scoped CreateModel sample matched 8 of 8 indexed calls, each with one candidate. Synthetic tests cover overloads and partial declarations.

The method report also emits an `identity_hint` for a narrow subset of `this` calls with literal or enclosing-method parameter arguments and non-generic instance overloads using `int`, `string`, `bool` or `char` parameters. Optional, named, by-reference, static, generic, conditional and unsupported cases are skipped. The comparison harness reports matched, mismatched and unverified hints against Roslyn declaration positions. The hint never authorizes a rewrite. The [C# specification](https://learn.microsoft.com/en-us/dotnet/csharp/language-reference/language-specification/expressions#126445-better-conversion-from-expression) describes the broader conversion rules.

Pass `--index analysis-out/index.json` to `method-candidates` to include
accessible-looking source methods from indexed base types. The report lists
`base_chain`, `base_chain_complete` and `unavailable_source_bases`. External
methods, generic substitution, hiding and exact accessibility are unverified.
Indexed mode disables identity hints and cannot be used for edits.

```powershell
python xanylizer.py method-candidates PROJECT.csproj --evaluated msbuild.json --index analysis-out/index.json --owner Namespace.Derived
python tools/compare-csharp-methods.py PROJECT.csproj analysis-out/index.json Namespace.Derived --evaluated msbuild.json --include-inherited
```

The comparison checks whether the Roslyn-selected source declaration occurs
among the candidates. External targets can remain outside the source catalog.

Add `--scalar-hints` with `--index` to compare a restricted set of
non-generic instance overloads using identity and supported numeric widening
conversions. The comparison tool also accepts `--scalar-hints`. Unsupported
parameter forms, inherited overload groups and ambiguous conversions produce no
hint. Explicitly typed scalar locals in enclosing blocks and method parameters
are supported. Inferred locals and nested functions are skipped. Compiler or
workspace diagnostics prevent scalar hints. These hints never authorize edits.

Parenthesized scalar expressions, explicit casts to supported scalar types,
and signed numeric literals are also recognized. Integer literals may use
decimal, hexadecimal or binary notation. Values requiring unsupported unsigned
types and unary expressions on variables are skipped. To compare all emitted
hints across the project, run

```powershell
python tools/compare-csharp-methods.py PROJECT.csproj analysis-out/index.json --evaluated msbuild.json --all-scalar-hints
```

This mode checks only emitted hints and fails on mismatches, unverified targets
or an empty result. It does not measure how many calls were skipped.

### Parameter reference candidates

`python xanylizer.py parameter-refs PROJECT.csproj --evaluated msbuild.json --owner Namespace.Type` maps supported expression identifiers to a method parameter declaration by lexical name. Nested functions, lambdas and unsupported contexts are skipped. Conditional source is flagged. This is a candidate list and has no compiler binding.

`tools/compare-csharp-parameters.py PROJECT INDEX TYPE --evaluated msbuild.json` checks candidate declaration positions against the indexed Roslyn references. The scoped CreateModel sample matched 17 of 17 candidates. The comparison does not measure omitted references or verify source freshness.

### Named argument preview

`python xanylizer.py named-preview PROJECT.csproj --evaluated msbuild.json --file FILE --diff` produces insertion offsets and an optional diff for supported identity hints. It checks source hashes and preserves the original encoding and line endings. The target declaration may be in another partial-type file. The command never writes source and does not establish compiler binding. Existing named arguments, unsupported overloads and conditional types are skipped. The Roslyn `replace --named-arguments` path remains available for broader cases.


An independent opt-in read-only mode uses an existing fresh Python Syntax V2
index: `named-preview PROJECT.csproj --evaluated msbuild.json --file FILE
--syntax-index analysis-out/python-syntax/index.json --diff`. The mode verifies
the evaluated compile list, constants, source hashes and indexed cross-type
source invocation/declaration anchors. Initially it supports direct ordinary
calls through explicit source-class parameters, exact primitive identity
arguments and one complete public non-generic required positional signature. It also supports same-namespace source static
class qualifiers in ordinary method bodies, when every source overload is
known and required-positional, and exactly one overload has the supplied
arity and exact primitive identity signature. Region directives alone are
nonconditional; other preprocessor syntax still prevents suggestions.
Unknown, inherited/competing groups, named/optional/ref/params arguments,
ambiguous lexical scopes and conditional files are skipped. The output is
explicitly candidate-only, never validates or applies edits, and does not
change the legacy preview or compiler-validated application route.

`named-apply-python` adds a compiler-validated application path for those
Python plans. Supply a fresh semantic index, an MSBuild export and the
Xanylizer validator DLL. Running through the .NET tool supplies the DLL.
Preview returns a SHA256 token. Repeating with `--apply SHA256` rechecks
the plan and writes only after validation.

```powershell
xanylizer named-apply-python PROJECT.csproj --evaluated msbuild.json --index analysis-out/index.json --file FILE --diff
xanylizer named-apply-python PROJECT.csproj --evaluated msbuild.json --index analysis-out/index.json --file FILE --apply SHA256
```

The validator requires the original compilation fingerprint, verifies each
insertion against Roslyn's bound named-argument plan and compiles the result
in memory. Application requires a tracked UTF-8 file with consistent line
endings. Unsupported calls remain untouched. The original Roslyn replacement
command remains available.

### GetObjectValue preview

`python xanylizer.py safe-cast-preview PROJECT.csproj --evaluated msbuild.json --index INDEX --file FILE --diff` uses a fresh semantic Roslyn index to check the invocation and the argument's object type. It supports direct string casts and an object local followed by a string-cast return of that same indexed local. Source declarations named RuntimeHelpers, conditional files, comments inside the call and unsupported shapes are skipped. The command produces byte offsets and never writes source. Index evidence does not validate the edited compilation. The Roslyn replacement remains available for applying edits.

### Designer control scan

`python xanylizer.py designer-scan PROJECT.csproj --evaluated msbuild.json --index INDEX --file FILE`
reports control creations outside parameterless `InitializeComponent` using the
constructor binding and base-type chain in a fresh semantic Roslyn index. Source
files used for indexed results must match the tracked Git tree. The scan reports
unknown hierarchies and conditional source separately. New C# indexes include
`TypeBases` for source types and referenced constructors, including external
base chains. Older indexes may omit external ancestry. The scan can omit controls
whose hierarchy is unknown. It never moves code. The Roslyn `designer-move`
implementation retains its compilation checks and preview hash.

### Designer move

`designer-move-python` plans the single-control move from the indexed form
constructor to its separate Designer.cs partial class. The planner checks
field, property, constructor and method bindings, tracked source hashes and
the supported statement sequence. Rebuild the C# index to include external
property references. The Roslyn validation command checks the compilation
fingerprint and compiles the proposed two files in memory. Preview is the
default. Applying requires the returned SHA-256 and repeats validation.
Writes are staged and rolled back on failure when the files remain unchanged.
UTF-8 files with consistent line endings are supported. The original Roslyn
`designer-move` remains available.

## Verification and remaining work

- [Verify run 57](https://github.com/phanminhtu/xanylizer/actions/runs/52440060357) passed for `9783ead` on Windows and Ubuntu. Both ran 194 tests with 1 skipped. The strict self-check matched 27 explicit type declarations across 9 files, classified 4 compiler-generated positions separately, and reported no declaration differences or catalog issues.

- [Verify run 53](https://github.com/phanminhtu/xanylizer/actions/runs/52359203784) passed for `5dd73af` on Windows and Ubuntu. Both ran 190 tests with 1 skipped. The fixture compared inherited candidates and restricted scalar hints with Roslyn.

- [Verify run 51](https://github.com/phanminhtu/xanylizer/actions/runs/52357569288) passed for `0793e77` on Windows and Ubuntu. Both ran 189 tests with 1 skipped, including compiler-source verification and inherited method candidates.

- [Verify run 49](https://github.com/phanminhtu/xanylizer/actions/runs/52355928783) passed for `efb2615` on Windows and Ubuntu. Both ran 186 tests with 1 skipped, including namespace alias and direct scope comparisons.

- [Verify run 47](https://github.com/phanminhtu/xanylizer/actions/runs/52354036500) passed for `10f51ff` on Windows and Ubuntu. Both ran 183 tests with 1 skipped. The fixture compared a file-local alias base candidate with Roslyn.

- [Verify run 45](https://github.com/phanminhtu/xanylizer/actions/runs/52352619173) passed for `d2970ea` on Windows and Ubuntu. Both ran 181 tests with 1 skipped. The configured catalog and base candidates were compared with the Roslyn index and the fixture was built.

- [Verify run 38](https://github.com/phanminhtu/xanylizer/actions/runs/52349814656) passed for `5e8378d` on Windows and Ubuntu. Both ran 173 tests with 1 skipped. Integration tests compared the Python move byte-for-byte with Roslyn, validated compilation, and built the resulting source. The move requires a fresh C# index and .NET validation.

- [Verify run 36](https://github.com/phanminhtu/xanylizer/actions/runs/52345757079) passed for `35c2eb3` on Windows and Ubuntu. Both ran 170 tests with 1 skipped, including designer integration tests against source and external control types.

- [Verify run 35](https://github.com/phanminhtu/xanylizer/actions/runs/52344914176) passed for `8689c27` with 170 tests. Ubuntu skipped 1 test. Windows skipped 4, including the designer integration tests because the DLL lookup used the Debug path. The Windows test now uses the configured Release DLL.

- [Verify run 32](https://github.com/phanminhtu/xanylizer/actions/runs/52339352184) passed on Windows and Ubuntu for commit `cf18706`, including parameter reference integration tests. The local suite with the named preview ran 166 tests with 10 skipped. [Verify run 33](https://github.com/phanminhtu/xanylizer/actions/runs/52340457900) passed on Windows and Ubuntu for commit `50d8301`, including the Roslyn comparison and a build of the previewed fixture.

- The Linux suite ran 161 tests with 9 skipped after adding method candidates and the comparison harness. Windows and compiler-level equivalence remain unverified.

- The Linux suite ran 155 tests with 9 skipped after adding type-use and base-list candidates. The scoped CreateModel source sample contained 19 type syntax occurrences and no matches against its single-type catalog. This does not validate semantic binding.

On Windows, run `& ./tools/verify-windows-python-migration.ps1` from the repository. It builds Release, runs Python and .NET integration tests, checks the forwarded commands and imports a real MSBuild export. Install the existing Python requirements first. The script reports the tested Git revision and restores its environment variables. Windows and Ubuntu execution is also covered by the Verify workflow.

- The Linux suite ran 146 tests with 9 skipped after adding project evidence. Tests cover synthetic PE32/PE32+ headers, malformed files, conditions, path bounds, hashes and CLI output. No Windows build or real assembly identity comparison was run.

- The Linux suite ran 143 tests with 9 skipped after the syntax extractor and position comparator were added. The latest .NET forwarding and packaging changes still need a Windows build and integration test.
- The Linux suite ran 134 tests with 9 skipped after adding file discovery, source extraction and dependency traversal. A CreateModel source snapshot at `b5dba45f` verified indexed source lines and a bounded dependency query. The dependency sample used one shard and does not establish complete graph coverage.
- The Windows Release build was reported successful by the user. The Windows test suite and the new `files` .NET forwarding path still need verification.
- Linux Python suite on 2026-12-28 ran 123 tests with 9 skipped. The full run used the three existing requirements files.
- A synthetic V2 index with 503 types and 158,487 bytes was queried 100 times with `members Star.A`. Results matched. With tracemalloc enabled, one-shot queries took 0.363 s and the session took 0.136 s. These measurements include session setup and cover Python allocations only. They do not establish performance on Star or BMS.
- Run `python tools/benchmark-python-index.py PATH_TO_INDEX members Fully.Qualified.Type --repetitions 100` to measure an actual index. Repeat in different orders to assess filesystem cache effects.
- Targeted real-index runs used the manifest and one verified shard from [Star](https://github.com/phanminhtu/Star/tree/dbb14a7faa5be390af047b168fb374964856c1df/analysis-out) and [BMS](https://github.com/phanminhtu/BMS/tree/16ff62b9215264c1c0b3e9df99ae62d2bd4d8302/BMS/analysis-out). Both runs returned equal results for one-shot and session queries. With tracemalloc enabled, 30 `members Star.xGrid` queries took 2.48–2.51 s one-shot and 0.82–0.91 s in a session. For `members BMS.Desktop.FrmProcess`, times were 0.70–0.73 s and 0.39–0.43 s. Peak Python allocations were about 4.1 MB and 1.4 MB respectively in both modes.
- These runs used `--partial`. Star had 1,893 unavailable shards and BMS had 1,836. Only the manifest and queried shard were transferred, and shard hashes matched the manifests. Full index size, source freshness and semantic accuracy were not verified. The snapshots record source commits 680b379a and 895849fc respectively.
- A full [TestDb index](https://github.com/phanminhtu/testdb/tree/983ee0e5d90ddeaf3bc76aee4c4602f733eae0bd/analysis-out/projects/TestDb.csproj) contained 166 verified shards and 628,189 bytes. Three runs of 100 `members TestDb.AppUserPasswordHelper` queries matched. One-shot took 0.318–0.448 s and the session 0.125–0.156 s. Peak Python allocations were about 178 KB and 163 KB respectively. Tracemalloc was enabled and one-shot ran first.
- A targeted [CreateModel snapshot](https://github.com/phanminhtu/CreateModel/tree/def18d51fdf31ba6528d152a2905ccdb5812b74b/analysis-out/projects/CreateModel.csproj) used one verified shard of 203. Two runs of 30 `members CreateModel.CSharpClassReplacement` queries matched, at 0.116–0.159 s one-shot and 0.045–0.052 s in a session. The remaining shards and source freshness were not checked.
- When Git or the source checkout is unavailable, status reports `source_status_unavailable` and cannot certify freshness. Existing index queries remain available.
- Python unit and integration suite on Linux with requirements-pattern.txt, requirements-cpp.txt and requirements-ios.txt installed. Tests include session parity, cache reuse, changed manifests, discovery and missing indexes.
- CI runs .NET builds, Roslyn integration tests and Windows packaging checks. The local Linux suite skips tests requiring .NET. Full production-project semantic comparisons remain pending.
- Phase 1 and 2 have Windows packaging checks in CI. Additional API contract coverage and full Star and BMS measurements remain pending.
- Phase 3 still needs wider grammar and source-span differential coverage, including conditional compilation and modern C# forms. Phase 4 should collect project and assembly evidence. Phases 5–7 require independently tested symbol resolution and safe rewrites.
- Phase 8 compares normalized symbols, references, types, overloads and edits against Roslyn. Classify false positives, false negatives, unsupported cases and incorrect edits. Never apply unresolved edits.
- Phase 9 requires benchmarks on Star, BMS and smaller projects. Phase 10 requires a real Cloud run on a published index. Phase 11 keeps explicit engine selection and reports any fallback. Phase 12 requires user approval before removing Roslyn.

The existing Roslyn engine remains available. No semantic equivalence or performance improvement on production projects is claimed from the synthetic tests.

The CI self-check compares Python invocation candidates against
the Roslyn index for Xanylizer itself. It writes
`analysis-out/csharp-invocation-comparison.json` and fails on mismatched or
unverified candidates or an empty match set. The report also counts missed
source-declared method invocation positions, including unsupported forms.
The resulting recall is a position-based measure for the selected compilation.
Targets without declarations in the evaluated source set are excluded and
reported separately. Earlier runs counted external targets in the denominator.
The reported timings include the Roslyn CLI process and, separately, the Python
index build with an existing MSBuild export. They are not directly equivalent
end-to-end benchmarks.

Simple method calls and inherited `this` or `base` calls can produce
inferred edges when the source hierarchy is known. Simple calls with possible
local shadowing, unknown base types, generic methods, or method groups spanning
multiple declaring types are skipped. Scalar overload selection remains
restricted. A unique non-generic method can be recorded without proving argument
conversion. These edges cannot authorize edits.

### Published index reuse measurements

On 2026-12-29, 30 `members` queries on each published manifest returned
equal one-shot and session results. The benchmark used Python tracemalloc and
ran one-shot first. Only the queried shard was downloaded and its hash verified.

| Repository | One-shot seconds | Session seconds | Peak Python bytes, session | Missing shards |
|---|---:|---:|---:|---:|
| Star | 3.925 | 1.181 | 4,083,137 | 1,893 |
| BMS | 1.323 | 0.585 | 1,409,105 | 1,836 |
| CreateModel | 0.352 | 0.071 | 233,281 | 202 |

The manifests record source commits `680b379a`, `895849fc` and
`b5dba45f` respectively. These partial query measurements do not verify
current source freshness, full-index size, or Python binding accuracy on the
three projects.

Source static calls through simple type names, global aliases and
`global::` type names can produce candidates when the method group is
unambiguous and accessible. Simple type receivers in derived scopes remain
conservative. Use `--classify-misses` with the invocation comparison tool to
group missed positions by receiver syntax. Classification verifies source
hashes and reports unmatched forms as `other`.

### Declaration comparisons on published project snapshots

On 2026-12-29, the position comparator was run against source files for
the queried shards at their recorded source commits. It distinguishes
implicit accessor parameters, expression-bodied getters and lambda methods
from unmatched declarations. The comparison covers one type per project.

| Type | Indexed positions | Syntax positions matched | Implicit or generated | Unmatched |
|---|---:|---:|---:|---:|
| Star.xGrid | 913 | 796 | 117 | 0 |
| BMS.Desktop.FrmProcess | 18 | 17 | 1 | 0 |
| CreateModel.CSharpClassReplacement | 46 | 36 | 10 | 0 |

The Star generated group contains 86 implicit accessor values, 7
expression-bodied getters and 24 lambda methods. The BMS group contains one
implicit accessor value. The CreateModel group contains 10 lambda methods.
No parser errors were reported for these files. These counts establish
position agreement for the selected declarations, not symbol binding,
reference accuracy or full-project coverage.

The syntax index also follows a chain of source-declared instance fields
and readable properties from a known receiver. Intermediate members must be
declared on the resolved type and public when accessed from another type.
Static members, inaccessible getters, unresolved types and inherited
intermediate members are skipped. The final method lookup remains subject
to the existing hierarchy and overload restrictions. These edges are
read-only candidates and cannot authorize edits.

### Safe cast application

`safe-cast-apply-python` extends the read-only preview with an explicit
`--apply SHA256` step. It requires a clean semantic index and a matching
compilation fingerprint. The validator checks each replacement against the
Roslyn-bound RuntimeHelpers call and the supported string or array cast shape, then
compiles the updated tree in memory. The Python writer preserves UTF-8 BOM
and line endings and rejects changed sources or preview hashes. Roslyn
remains required for this operation.

### Partial invocation comparisons

`tools/benchmark-published-invocations.py INDEX TYPE SOURCE_ROOT` builds a
temporary Python index using only the source files present for the selected
published Roslyn shard. Supply `--defines` to set the compilation symbols and
`--memory` to measure Python allocations. The tool verifies the shard hash,
compares declaration positions and reports unmatched emissions and misses.
It cannot establish full-project binding or source freshness.

On 2026-12-29, with empty defines and the source snapshots listed above, the
following partial comparisons were observed after adding restricted lookup of
own scalar methods in types with unknown bases.

| Type | Source files | Roslyn positions | Python matched | Unmatched emissions | Missed |
|---|---:|---:|---:|---:|---:|
| Star.xGrid | 5 of 43 | 58 | 14 | 0 | 44 |
| BMS.Desktop.FrmProcess | 1 of 25 | 1 | 1 | 0 | 0 |
| CreateModel.CSharpClassReplacement | 1 of 2 | 8 | 5 | 0 | 3 |

These counts cover calls to the selected type's methods in the available
files only. The synthetic compile list omits other project files and does
not reproduce MSBuild configuration. Zero unmatched emissions in these
samples does not establish correctness on the full projects.

One additional run with `--memory` measured partial index builds as follows.
The timings include tracemalloc overhead and cover Python allocations only.

| Type | Seconds | Peak Python bytes |
|---|---:|---:|
| Star.xGrid | 7.743 | 5,968,278 |
| BMS.Desktop.FrmProcess | 0.412 | 1,193,014 |
| CreateModel.CSharpClassReplacement | 0.570 | 1,242,058 |

The syntax index can resolve an own scalar method when the base is unknown
and a unique applicable overload is established. Explicit generic calls
through a simple name or `this` are also considered when the method has no
constraints and its parameter types are supported scalars independent of
the type arguments. Generic inference, constrained methods and generic
receiver chains remain unsupported. The benchmark reports missed receiver
forms using the same classifier as the full-index comparison.

The Python syntax index records `SyntaxRead`, `SyntaxWrite` and
`SyntaxReadWrite` references for explicit instance field and property
access through `this` or a typed local or parameter. Cross-type access
requires a public accessor or field declared on the resolved source type.
Read-only fields, inaccessible accessors, init-only setters, null-coalescing
assignments, by-reference arguments, `nameof`, static members, inherited
members and unresolved receivers are skipped where applicable. Use
`--member-accesses` with the index comparison tool to compare these
references with Roslyn. Filter queries by kind when only invocations are
needed.

With `--classify`, the comparison also groups missed member accesses by
receiver form. Classification reads only files containing missed positions and
checks their source hashes before parsing.

Non-generic positional records without a base list also expose their
positional properties as read-only syntax candidates. An explicitly declared
member with the same name takes precedence. Directly nested non-generic
types can be resolved from their containing type. Inherited positional
properties and generated setter behavior remain outside this scope.

Member accesses are considered in property bodies and in simple field and
auto-property initializers (including a static member chain). The initializer
uses the exact declared field or source property as the enclosing member;
Roslyn may report the implicit backing field for auto-properties, which the
syntax index does not synthesize. Initializers cannot read implicit instance
members; nested lambdas and object initializer bindings remain excluded.
The
implicit setter parameter `value` is treated as a possible shadow.
Unqualified accesses in simple class methods and constructors are considered
when no parameter or local declaration can shadow the name. Loop variables,
catch variables and declaration patterns are included in the shadow check.
Source member receivers may also cross a switch when the declaration
inventory proves the switch does not introduce a possible same-name shadow.
Typed outer locals/parameters and implicit instance fields use the same
scope guard; the prepass can supply a known source field's member type before
the ordinary reference maps are populated.
Own instance members of structs and records are also considered, including
supported positional record properties.
Query expressions and complex patterns conservatively mark their identifiers
as possible shadows. Other member accesses in the enclosing body can still
be indexed.
This remains syntax inference and requires Roslyn comparison.

Instance fields and properties inherited through known source classes can be
resolved for unqualified, `this`, `base` and typed receiver accesses. Lookup
stops at a declaration that hides the name. Instance read and write access
respects public/internal, protected, protected internal and private protected
visibility within the evaluated compilation, including narrower accessors.
A protected instance receiver must be the accessing class or derived from it,
except explicit base access. Unknown inheritance paths remain skipped.
Scalar overload arguments and primitive extension receivers use the same
instance visibility rules, including restricted getters and qualified base
access; direct generic member values can be substituted for a known closed
receiver. Protected static binding and unproved generic constructions remain
outside this scope.

Member access can follow field and property chains rooted in `this`, `base`,
a typed local or parameter, or an unshadowed instance member. Each
intermediate member must have a known source type and be readable from the
calling type. A known source member can be reused as a receiver after reads
or assignments in the same body; only possible declarations, captures, and
unresolved scopes should shadow it, not ordinary references. The receiver
lookup checks the nearest known source declaration in the inheritance path.
A same-name instance field/property and source type can qualify
a member when their exact types agree: an instance member or verified value
call uses the field, while a static member or homogeneous static method group
uses the type. Local shadows remain excluded. Mixed static/instance overload
groups, external member visibility and static-result chains through ambiguous
names remain conservative.

One-dimensional arrays of known source types also support element receivers
such as `items[i].Name` and `this.Items[i].Run()`, including subsequent
field and property chains. The array itself must have an explicit type.
The same receiver handling supports `List<T>`, `IList<T>`,
`IReadOnlyList<T>`, `Dictionary<K,V>`, `IDictionary<K,V>` and
`IReadOnlyDictionary<K,V>` when the source value type is known. The
collection must be fully qualified with `global::System.Collections.Generic`,
or imported in the current scope, by a project-wide global using, or by
evaluated SDK implicit usings.
Source type and alias conflicts are skipped. A single `var` local can also
use the explicit type from a `new Type(...)` or `(Type)expression`
initializer. An implicit array initializer can also be inferred when every
element explicitly constructs the same known source type. Inference from
calls, other variables and target-typed `new()`
remains unresolved. Jagged arrays, multidimensional arrays and other indexers
remain unresolved. These references are syntax candidates and require
comparison with Roslyn.

Local functions declared in a block are indexed as methods of the containing
type for navigation. Unqualified calls are resolved by the nearest enclosing
block, including forward calls and recursion. Local functions are excluded
from type method lookup. Local functions can also access supported instance
members and call methods of the containing type. Enclosing parameters and
locals are checked for shadowing. Lambda and anonymous-method bodies
are attributed to the enclosing method or property for supported calls and
member accesses. Parameters and local declarations in the enclosing anonymous
functions are checked for shadowing. Captured explicitly typed locals,
parameters and instance members, along with explicitly typed anonymous
parameters, can serve as receivers. A simple `foreach` scope permits access
to captured receivers when its iteration variable does not shadow the name.
Simple `for`, `using` and `catch` scopes also allow captured receivers after
checking their headers for shadowing.
Explicitly typed iteration variables and `var` over known arrays and lists
can also be receivers. Dictionary indexing still uses the value type. For a verified nominal
IDictionary<TKey,TValue> with supported closed arguments, a LINQ predicate or
ordering lambda can use the exact KeyValuePair<TKey,TValue> element instead.
The CLI ancestry decoder preserves nested GENERICINST arguments with positional
VARs, including ICollection<KeyValuePair<TKey,TValue>> and
IEnumerable<KeyValuePair<TKey,TValue>>; missing or competing ancestry and
member-name collisions block inference. For a verified KeyValuePair element, First/Last/Single (and OrDefault)
with exactly one implicit positional predicate lambda also preserve that
struct result, so direct Key/Value access or a var holding the result can
bind the metadata getter. Other LINQ result shapes and ordinary dictionary
foreach remain unresolved. A closed source class with a single fully known
source base/interface chain ending at that verified IDictionary can use the
same predicate and element-result rules. Source generic parameters are
substituted through the chain, including proven unnamed scalar tuple type
arguments. Readable source instance fields and properties, including
accessible inherited members, can root this collection proof. Missing base-list
entries, competing bases, cycles, member collisions, inaccessible getters
and local/anonymous shadows prevent inference.
Single-parameter `Select` and `GroupBy` lambdas over known arrays or lists
can infer the element type when LINQ is imported. Source methods with either
name disable that inference for the corresponding operation.
Single-parameter LINQ predicates for First/Last/Single (and OrDefault),
Where, Any, All, Count and LongCount can also infer the element of an
explicitly declared array or nominal List<T>. The framework operation must
exist in reference metadata and System.Linq must be in scope. Competing
source method names, receiver member names, static imports, unverified
collections, named arguments and unproved implicit declarations are
conservative blockers. The declaration prepass records source operation
names independently of Compile item order.
The same verified collection inference supports one-parameter OrderBy and
OrderByDescending selectors. For subsequent LINQ operations, a zero-argument
ToList on either ordering preserves the verified element through the direct
chain or an ordinary var initializer. Both framework operations and nominal
IOrderedEnumerable<T>/List<T> must be present; source/member collisions,
unknown collection roots, unsupported selector shapes and arbitrary var
aliases do not establish a result. The inferred element is local to LINQ
contextual analysis, not an assertion that the ordered list is an array.
Explicitly typed source classes deriving from KeyedCollection<TKey,TItem>
can use these same LINQ rules. Source generic base parameters are substituted
through the closed source hierarchy. The CLI reader separately records
generic TypeSpec ancestry with positional VAR arguments; the proof checks
KeyedCollection<TKey,TItem> -> Collection<TItem> -> IEnumerable<TItem> and
member names on the class chain. Incomplete/competing ancestry, member
collisions and arbitrary dictionary/value-collection assumptions remain
unresolved. Existing nominal metadata contracts are preserved; constructed
ancestry is used only by the specific element proof.
A readable instance field or property of this proven keyed collection type
can also root the LINQ chain, including implicit or explicit this, typed
source instances and readable source member chains. Declaration-prepass
member accessibility, local/anonymous shadowing and static context must be
known; this does not infer arbitrary collection-returning methods.
For a proven LINQ predicate or ordering lambda, a known primitive extension
receiver can bind positional scalar literals, casts, captured int/string
arguments and string concatenation whose operands are both proven strings.
The resolver checks applicability even for a single candidate, including
optional external enum parameters and competing string/object overloads.
Unknown, named and by-reference arguments do not use the arity-only fallback.
Other anonymous parameter types and overload inference remain limited.

Top-level local functions are grouped under the synthesized `Program` type
for navigation. Calls between these functions and their nested local functions
are resolved lexically. Top-level statements can call these functions and
supported static methods on source types. Their calls appear under the
synthetic `Program.<top-level>` member. Local functions can also call supported
static methods on source types, including assembly-accessible internal methods.
Top-level member access and other expression forms remain outside this scope.

Static fields, constants and properties can be read or written by simple
unqualified names and by a source type qualifier. Accessor visibility and
readonly fields restrict writes. Type qualifiers are skipped when a local,
member or unknown base could change their meaning. Static member chains,
inherited protected access and constructor-only readonly writes remain outside
this scope.

An inferred local can use the return type of a unique parameterless source
method declared on the same class. Calls may be unqualified or use `this`.
Static methods are supported from a valid context. Overloaded methods,
generic methods, inherited factories, shadowed names and unresolved return
types are skipped.

The syntax index also considers source extension methods on explicitly typed
`string` and `object` receivers, and `object` extensions on source classes
without a declared base. It requires a single visible source
declaration after filtering by fixed parameter count and receiver type.
Non-generic static methods are supported. A parameterless string extension
can take precedence over an object extension in the same namespace.
Built-in member names, nested namespace imports, static imports and ambiguous
extension names are skipped. External extension methods are outside this
scope. Compare against Roslyn before relying on these inferred references.

### Whole-project verification

Run the verifier in a clean Git checkout of the target project, with its
dependencies restored and the matching .NET SDK installed. Build Xanylizer
first, then pass the target project and the built Xanylizer DLL. For example,
from a clean Xanylizer checkout on Windows or Linux

```text
dotnet build Xanylizer.csproj -c Release
python tools/verify-csharp-project.py --dll bin/Release/net9.0/Xanylizer.dll --project Xanylizer.csproj --memory
```

The verifier runs the target project's MSBuild `Build` target to obtain
generated Compile items and compiler constants. This may run project-defined
build targets. It then builds both indexes, compares
declarations and source references, and records timings and comparison results
under the target project's `analysis-out` directory. The optional memory
measurement covers Python allocations and adds tracing overhead. Use
`--require-complete` to fail when Roslyn source invocations or member accesses
are missed, or when the Python and Roslyn source lists or preprocessor symbols
differ. Unmapped Roslyn trees also fail the strict check. Without this flag,
missed positions and input differences are still reported in
`csharp-verification-summary.json` under `compiler_inputs` and the reference
counts. Passing this check alone does not establish full semantic equivalence.

The standalone Python indexer can request the same build-based MSBuild
evidence explicitly. From the target project directory, run

```text
python path/to/Xanylizer/python_index.py Project.csproj --engine python --compiler-inputs
```

Without `--compiler-inputs`, indexing uses evaluation-only MSBuild evidence
and may omit generated files and framework constants.

The runner refuses an existing `analysis-out` directory and a dirty checkout.
Use a disposable clean checkout for each run to preserve existing indexes.
Multi-target projects and sources outside the project directory are not
supported by this runner. Projects requiring Windows-specific build tools must
be verified on a suitable Windows machine.

For several projects, use the batch runner after building Xanylizer. Supply
each project in its own clean checkout and adjust the example paths to the
actual project files.

```powershell
dotnet build Xanylizer.csproj -c Release
if ($LASTEXITCODE -ne 0) { throw 'Xanylizer build failed' }
python tools/verify-csharp-projects.py --dll bin/Release/net9.0/Xanylizer.dll `
    --project R:\Star\Star.csproj `
    --project R:\BMS\BMS\BMS.csproj `
    --project R:\CreateModel\CreateModel.csproj
```

The runner processes projects sequentially and continues after individual
failures. It prints a JSON summary with report paths and returns a nonzero
exit code if any comparison fails. Existing `analysis-out` directories are
preserved and reported as failures. Add `--require-complete` to fail on
missing source references or differing compiler inputs. Add `--memory` to
measure Python allocations. The project build targets run as part of each
comparison, so use trusted checkouts and the appropriate SDKs.


### Nested types and static imports

The Python syntax index resolves source-declared nested types in supported
member signatures and recognizes scoped `using static` directives and
relative type aliases. It also records supported field and property reads
inside interpolated strings. Ambiguous, inaccessible and unsupported bindings
are skipped. Static imports from external assemblies and global static
imports remain outside this inference scope.

Tree-sitter parsing uses an equal-width spelling for the contextual
`async` identifier before a conditional operator when the original parse
fails. Source bytes and reported positions remain unchanged. Genuine syntax
errors still fail validation.

The Python engine remains incomplete. Keep Roslyn as the default until
reference coverage, binding accuracy, compiler inputs and performance have
been verified for the intended projects.

### Scope and projection reuse

The Python syntax build reuses each file's configured projection and parsed
tree, indexes local declarations once per block, and caches scope walks within
a file. Returned shadow sets remain independent. Scope caches are cleared
after each file. Scalar argument inference uses the same block index.
Interpolated strings and concatenations of known scalar values can be
inferred as string arguments. Unsupported overloads remain unresolved.

On Linux, three builds of the Xanylizer source with synthetic MSBuild evidence
took 1.427, 1.502 and 1.572 seconds before this change, and 0.859, 0.813 and
0.830 seconds after it. The type shard hashes matched. This is a small local
workload with 10 C# files, without a .NET SDK. It does not establish production
project speed or compiler equivalence. Use `tools/verify-csharp-project.py`
on the Windows runner to measure the real projects with compiler inputs.

A separate synthetic stress fixture with 180 local declarations and 360
member accesses/invocations took 0.792–0.839 seconds before and 0.079–0.092
seconds after the block and scalar lookup changes. The complete output hashes
matched for this fixture. These timings are not a substitute for the Windows
project verification.

### Source type and overload binding

A simple field initializer can bind a proven primitive source extension
call, attributed to its exact variable declarator (including multiple
fields in one declaration). Applicability must be verified even for a
single overload; ordinary instance lookup, complex initializer and
anonymous-function contexts are not inferred by this rule. A direct field
lambda initialized to a verified closed framework Action/Func can establish
its positional input parameters, including typed, implicit single and
parenthesized forms. The target delegate identity and arity, exact explicit
parameter types, lexical lambda body and source read/extension applicability
must all be established. A lambda assigned to the string-keyed indexer in
a field's exact nominal Dictionary initializer can use the same delegate
proof when both matching generic getter and void setter VAR signatures
are verified, the creation type matches the field, and its one key is
a string literal or an unshadowed nameof expression. An unqualified
source member in that verified nameof key retains its source read reference
without implying instance evaluation in the static field. Other nested or
unknown delegate contexts remain excluded.

A null-conditional zero-argument ToString call preserves its string result
when the receiver is an exactly known object or string, including an
external IList-style indexer with a verified scalar key signature. The
result may be used directly, via var, or as a scalar overload argument.
Dynamic, source types with unproved ToString returns, unsupported arguments,
unknown keys and incomplete indexer metadata remain unresolved.

A built-in '+' expression with an exactly proven string operand and
another supported primitive operand (including object) preserves string
type for extension receiver and scalar overload binding. This includes
nested concatenations of verified source extension return values.
Unknown/dynamic, source conversion, nullable and unsupported operator
shapes remain unresolved; existing numeric promotion remains unchanged.

The built-in string indexer with an exactly proven string receiver and
one positional int key has char type for extension receivers and scalar
overload arguments. Literal, scoped int local/parameter and readable
string receivers are supported; ranges, Index, unknown keys, custom
indexers and UTF-8 literals do not establish this char result.

The unnamed scalar tuple syntax supports Item1 through Item7 on a proven
local or parameter, including var initialized by a tuple of exact supported
scalar literals. Positions retain their own type for source extension receiver
and scalar argument binding. Named, nested, nullable-element and larger tuples,
unknown or inferred-name literal elements, deconstruction, and tuple-returning
collection operations remain unresolved; arbitrary ItemN members are not
assumed to be tuples.

For a nominal HashSet<string> or List<string> argument, exact external generic ancestry
can establish its IEnumerable<string> reference conversion. This allows a
source string extension's sequence overload to win over object while
excluding the incompatible string argument overload. A nominal explicitly
declared collection receiver can also select the reverse sequence extension
overload after checking framework instance members and all competing
signatures. Value-only [] encodings and unknown receiver declarations do
not establish this receiver identity. Missing TypeSpec
mappings, unknown/competing ancestry and other generic types do not
establish this conversion. A simple unshadowed source type
qualifier can invoke a unique accessible parameterless static method with
an exact nominal List<string>/HashSet<string> return. This preserves the
closed return type separately from legacy array-shaped references, both for
the immediate receiver and a single local var initialized from that call.
Competing declarations, missing metadata, unknown bases, shadows and a
non-implicit var type do not establish this result. The same exact nominal
enumerable ancestry proof can supply the source-class element of
foreach(var item in root.Nested.List), when the member chain is readable
and the loop variable's lexical scope and implicit var are verified.
An exact nullable primitive receiver retains its nullable type from an
explicit declaration or readable source member. It can select an exact
nullable receiver or an object boxing overload, never an implicit unwrapping
to the underlying scalar. Supported lifted scalar argument conversions are
separate from extension receiver applicability. Unknown competing receiver
types and unsupported argument shapes block the nullable binding. A nullable
external struct such as DateTime? additionally requires exact CLI metadata
for the framework Nullable<T> struct and its underlying value type. It
retains the closed nominal identity (including an underlying type alias)
and uses the same strict identity/boxing rule. Nonnullable external
struct receivers can select an exact nominal struct overload or verified
boxing to its class base/Object, including named optional arguments.
Complete ValueType/Enum-to-Object ancestry and member collision evidence
are required; unproved competing interface boxing remains excluded. A
verified nominal instance method result (the observed DateTime.AddDays
family) retains its exact type only with complete CLI signatures and a
unique applicable positional scalar overload, including standard numeric
widening. This supports direct and var extension receiver chains, including
a subsequent source extension returning the same nominal struct.

The Python index resolves source types through scoped namespace imports and
supports closed source generic types, their member substitutions, inherited
member chains, and restricted overload selection for known types. Supported
calls include named and optional arguments, explicit by-reference arguments,
simple generic inference, and expanded scalar or source-type `params` arrays.
When MSBuild supplies resolved reference assemblies, Python reads their public
type identities and base types directly from CLI metadata. It checks external
type member names before binding source object extensions, and supports
source methods returning a known type in receiver chains. A nominal external
interface receiver can select exact/base-interface or object source extension
overloads with named and optional arguments. This requires complete interface
ancestry and Object member evidence, all competing applicable signatures,
and a unique overload selected by the scalar argument rules. A same-name
external instance member remains a blocker unless CLI metadata proves every
declaration of that name is an exact zero-parameter public instance method
and the invocation supplies at least one argument. Such a call then requires
strict nominal extension applicability; the count alone never selects it. A source enum
constant passed as a scalar argument retains its exact enum type only when
the qualifier (including an alias) and member are verified against the
source declaration prepass and lexical shadows are excluded. An explicit
parenthesized cast of a proven reference-typed identifier to an exact
external class/interface identity can also provide a nominal extension
receiver; unknown/dynamic operands and missing target metadata do not. A typed local or
parameter with an exact source class can also supply a primitive result
from a selected instance method overload. The declaration prepass records
the competing scalar-return signatures, and the resolver requires a complete
accessible, non-generic positional scalar overload set, no unresolved class
base and a unique applicable winner; both direct and var extension receivers
use the selected return type. For source extension methods with a verified
full scalar signature and nominal external class/interface return, nested calls can
also retain the type of a uniquely selected extension result, directly or
through a single local var, including named optional calls on an interface
or an exact explicit reference cast. The strict nominal overload resolver
checks the complete external class/interface ancestry and instance-member collisions
before each selection. An exact readable source indexer on a typed
local/parameter or an unshadowed accessible source static property can also
return the source receiver for this method selection. Indexer declarations
are collected in the same prepass for order-independent extension inference
and ordinary indexer reads/writes, rather than using a value-only encoding.
The selected source indexer result can expose an exact readable instance
property of known external type for a nominal extension receiver, and
continue through that extension's verified nominal return.
For a known external nominal receiver, a source generic extension can
also receive one expression-bodied implicit Func<TInput,TResult> selector
per independent unconstrained method type parameter. The declaration
must verify the framework delegate identity and exact external input type.
The receiver can also be a verified nominal source extension result,
including a source indexer/getter chain or a local var holding that result.
The resolver requires a unique compatible receiver overload, a complete
external class ancestry, and an applicable scalar-return source extension
on each selector's exact contextual indexer/getter. A verified zero-argument
Object/String.ToString instance signature on such a contextual value can
instead supply the string result without emitting a source extension edge.
Both generic result types must be proven before recording any of the involved source calls.
Unknown competitors, missing signatures, ambiguous results and unsupported
lambda bodies do not establish the contextual binding. A closed nominal
Dictionary can also establish its KeyValuePair element through the complete
CLI generic interface ancestry. An exact source IEnumerable<T>, Action<T>
overload can then bind an expression-bodied implicit lambda containing a
proven Key/Value getter as an argument to a captured external receiver's
extension. That getter excludes the non-generic Action<object> competitor;
the inner named/optional overload, including source enum arguments, must
also be applicable before either source invocation is recorded.
Public external
indexers with a consistent return type and public instance property getters
can bind receiver chains, including through inherited library properties. Supported numeric, bool and char
getters also require a unique exact public instance zero-argument signature
(including the verified Decimal value type); no type is guessed from a
property's name. For the observed ToString method family, a separate
metadata entry records a complete set of exact public instance overloads
with a common scalar result. A typed nominal external receiver (including a
verified source member) and a unique exact positional argument signature
can supply that result to another extension or a var initializer. Missing,
private/static or unsupported overloads and guessed receiver types cannot
prove a return. A complete source class chain
can also expose an inherited public external getter via implicit or explicit
this access. Source members with the same name, lexical shadows, static
context, incomplete bases and missing/hidden public getters block the
proof; the known external value can continue through verified member chains.
The CLI decoder separately records exact public instance zero-argument
generic getters whose complete return signature is a type VAR position.
For a nominal closed external KeyValuePair<TKey,TValue> with supported
scalar arguments, Key/Value getters substitute their verified metadata
positions for extension receiver and scalar argument binding. Missing,
ambiguous, static, inaccessible or out-of-range getter signatures do not
establish a result. The same getter proof can return an unnamed scalar tuple argument. A
direct ItemN access or var initialized from that verified tuple getter
preserves the tuple element types, without treating the whole tuple as a
primitive. Other constructed getter results remain outside this proof.
The CLI decoder also records exact supported indexer parameter signatures
when all public getters have a common result. A separate exact generic
indexer signature records a single public instance getter returning one
VAR and accepting one VAR. Closed nominal Dictionary and ConcurrentDictionary declarations can
substitute these positions when the scalar key type is exact; source
getter chains or scalar results then bind without treating the legacy
[key] value-only encoding as proof. A simple unshadowed source enum qualifier
can provide an exact enum constant key if the declaration prepass verifies
the member and its nominal enum type. Enum constants also emit their
verified source static read references, including the existing same-name
value/type resolution case. An explicit cast to a declared source enum
from an exactly known int operand preserves that nominal key. Unknown or
shadowed names, other enum types, uncast numeric keys and unproved cast
operands do not establish that conversion.
Accessible readable source static Dictionary fields and properties rooted
in an unshadowed simple type qualifier (including a proven alias) use the
same indexer proof. Source getter read references share that proof with
extension receiver binding. Inaccessible, write-only, instance or shadowed
qualifiers and other key expressions remain unresolved. For an array extension lambda,
a captured explicitly typed int/string parameter, local or instance member (or a verified
getter on it) can serve as the index key only when that one-argument signature
is known. This proves the competing Action<object> cannot index the parameter.
An ordinary lambda-local int/string declaration in an enclosing block can
also provide the key after the declaration, including when it shadows an
instance member. Unknown, implicit, out-of-scope and lambda-parameter keys
remain excluded; no fallback to a shadowed outer declaration.
A simple source type qualifier can also supply an accessible static int/string
field, constant or property key. The declaration prepass must rule out local,
anonymous and inherited value shadows; a missing base or inaccessible getter
does not establish the key.
Nested external getter/indexer chains on the contextual array parameter
also require every getter and exact indexer signature to be known, even for
literal keys. Only a chain rooted in that parameter can exclude the competing
Action<object>; a captured receiver cannot provide that proof.
Once the enclosing array extension binds, a contextual primitive receiver may
also bind a source extension with positional scalar literal arguments,
explicit primitive casts, null, or proven int/string captures and lambda
locals. All competing signatures must be known non-generic scalar signatures,
and applicability must be established even for a single candidate; named,
by-reference, generic, unknown and complex argument shapes remain unresolved.
An implicit local initialized by a verified external indexer chain can retain
its known nominal or primitive result type (for example DataTable.Rows[int]
and DataRow[string]). Each external getter and indexer in the chain must be
known, including an exact int/string key signature; unsupported keys, missing
or inconsistent results and var aliases remain unresolved.
Only types decoded from reference metadata are used. A verified string
receiver also supports the parameterless `Trim()` call. Arithmetic expression
receivers with verified int, long, float, double, decimal or char operands use
built-in numeric promotion for +, -, *, / and %, including unary +/- and
nested expressions. Mixed decimal/floating point, unproved operand types,
other small/unsigned types, lifted arithmetic and other operators remain
unresolved. Scalar members of source elements indexed through a verified
List<T> or array field/property chain can supply a primitive receiver,
including arithmetic operands. The declaration prepass establishes the nominal
collection, accessible instance getters and exact int key; dictionary/custom
indexers or unproved keys do not establish it. Unique source methods returning
a supported primitive can supply extension receivers directly or through
`var`. Overloaded methods remain unresolved for this inference.
For source extension results, a declaration prepass collects signatures and
primitive return types across all Compile items. An extension call with a
proven primitive receiver and applicable non-generic scalar signature can
supply the receiver for a following extension directly or through var.
Overload selection must succeed even for a single candidate; known external
enum parameters (including omitted optional parameters) are supported.
Unknown, ambiguous, inaccessible, generic, or non-primitive returns do not
establish a result, and instance-member name collisions remain excluded. Static type
qualifiers on derived classes are checked against inherited member names.
Calls through a public source static field or property can resolve the
instance member of its declared type, including from derived callers.
Classes whose first base-list entry is a verified interface retain their
implicit object base. Source methods can be found through derived classes
even when the interface comes from a reference assembly. Unknown base types
remain unresolved.
Inherited source methods can also bind when the remaining external base
hierarchy is available in reference metadata and contains no member with
the requested name. Missing metadata or a matching external member keeps
the lookup unresolved unless an applicable source overload can be verified.
In that case the source overload must pass argument binding before it is emitted.
For an exact `object` receiver, extension lookup excludes known unrelated
receiver types. Unknown or generic receiver types remain conservative blockers.
A source extension with an exact external class receiver can also bind when
the full reference-metadata class chain is available and no instance member
with that name can compete. Simple scalar arguments select among known class
and object overloads; unrelated external classes are excluded by the proven
class chain. Unknown/interface or generic competitors, incomplete ancestry
and unsupported argument shapes remain unresolved.
This nominal receiver proof also applies directly to a verified external
getter/indexer chain rooted in an explicitly known local or parameter, without
requiring an intermediate variable. The same class ancestry, member collision
and argument checks apply to the result; missing metadata never establishes it.
An unsupported generic overload can be excluded when a type parameter occurs
only inside a verified external generic class and its positional argument is
a scalar or null. Named arguments, by-reference arguments and explicit type
arguments remain outside this inference check.
Object extensions on source classes can ignore unrelated class receivers
when the source class hierarchy is known and nongeneric. Interface and unknown
receiver conversions remain conservative.
Global static imports are also included. Reference hashes
are stored in the index and checked for freshness. Use `--compiler-inputs`
to resolve references through the build. Missing or ambiguous assemblies and
unsupported conversions remain unresolved.

Source-defined implicit conversions, complex inference, external member
signatures and unsupported signatures remain unresolved. The index continues to report
`complete: false`; Roslyn remains the default for semantic operations.


## Python search model (FindUsage and structural candidates)

The long-term goal is a prebuilt Python declaration/scope/type/reference model:
AI resolves an exact member by qualified name/signature or snapshot-local ID,
then reads paged usages without opening C# files or invoking a compiler. A
persistent model should eventually invalidate only affected files and dependent
bindings. Roslyn remains the comparison oracle until Python is verified.

First phase: `python xanylizer.py findusage TARGET --path INDEX` reads one
verified target shard. New Python manifests declare target-sorted references so
FindUsage can binary-search the target ordinal; older manifests retain bounded
in-process postings. Ambiguous overloads must be selected explicitly. The
result describes the published snapshot and marks source freshness unverified.
Use `tools/benchmark-findusage.py INDEX TARGET` to compare legacy refs and
FindUsage positions and cold/warm median query latency. In a synthetic
1,000-type / 100,000-reference test with 100 target references, positions were
identical: warm medians 24.363 vs 0.029 ms; cold medians 255.021 vs 169.247 ms
(100 warm / 7 cold iterations). This is a lookup microbenchmark, not STAR
indexing performance or semantic recall.

Next phase: group actual Roslyn comparison misses by Argument, Expression,
Identifier, Statement, and Type facets. Evidence should preserve lexical
scope and declared/implicit type distinctions, but structural matching alone
must never claim semantic identity. Cache compact structural position evidence,
not duplicate complete ASTs. Use the resulting groups for isolated regression
fixtures and future declaration/type binding caches.

The initial structural sidecar is now implemented as an opt-in
`compare-csharp-syntax-index.py --structure-output PATH` and Python
`structural-query` command. It records one position/operation rather than
duplicating rows per target. Verified file hashes and Roslyn preprocessor
symbols preserve source coordinates, and unsupported or ambiguous anchors remain
visible without a fabricated type. Argument ranges, receiver forms, identifier
regex, statement scope/count and declared type/mode/category are queryable.
Grouping uses shape and lexical evidence, so each group has a representative
location for an isolated binding fixture. This is a comparison diagnostic model,
not yet a persistent semantic/incremental binder.

Explicit `new SourceType { Member = value }` assignments now use the
constructed object's type rather than the enclosing instance/local shadow.
Ordinary source field/property setter and visibility checks still apply,
including hidden members in derived classes. Deeper nested member/collection
initializers, target-typed new, and init-only setters remain outside this
first proof; unsupported forms never fall back to an implicit this write.

Bare source-member reads used directly as if/while/do/for conditions,
switch governing values, foreach collection expressions, or lock operands
now enter the existing unqualified member resolver. Match only the actual
operand, never loop variables, declarations, patterns or statement bodies.
The ordinary lexical shadow, static context, visibility and inherited member
checks still apply.

For `var local = SourceMember` (or explicit `this.SourceMember`), infer
only a readable, lexically unshadowed instance field/property with an exact
source type from the declaration prepass. Local alias and unsupported
external/inferred types remain unresolved. For direct implicit foreach over
a source member whose nominal type has a closed KeyedCollection<TKey,TItem>
base, require the verified generic ancestry, absence of source GetEnumerator
hiding, exact inherited public Collection<T>.GetEnumerator returning
IEnumerator<T>, and the exact Current VAR getter. Missing/ambiguous metadata
or a custom enumerator prevents emitting the inferred iteration receiver.

Declaration prepass now fills the field/property name candidate index for
all Compile items before binding any references. In particular, an
unqualified inherited protected field in a closed generic base can be
resolved even when its declaration file is processed later; source member
lookup and lexical shadow/visibility checks still decide identity. The
two-file fixture checks both Compile orders (including a shadowing parameter).

The C# invocation pass now rejects qualified call names absent from the
complete source method/extension declaration prepass before receiver and
extension probing. Unknown signatures are still present as candidate names;
unqualified local functions retain their existing lookup. This is only a
source-reference candidate filter, not an assertion that an external method
does not exist. The synthetic `tools/benchmark-csharp-index.py BASELINE`
compares published shard digests as well as timing: 576 source calls and
2,016 external calls, five alternating builds each, identical shards,
1.056 s → 0.695 s median (34.25% less time). Real-project build timing
must be remeasured separately.

Within a build, retain an immutable per-file syntax model from the configured
catalog and reuse its parsed tree and declaration analysis for global imports,
source declaration prepass and binding. The cache uses a 128 MiB estimated
weight budget (projected bytes and declaration count); oversized/unretained
files fall back to normal parsing. Release each model after binding. This
is a bounded in-memory build cache, not a persisted incremental index or
a semantic binding cache. The cache-disabled and enabled builds publish
identical shard digests. A 1,296-source-call/4,536-external-call synthetic
comparison against the candidate-prefilter baseline (5 alternating builds)
measured 1.314 s → 0.999 s median (23.94% less time), identical shards.

Namespace-scoped using aliases no longer disable otherwise visible source
extension lookup: a type/namespace alias does not import extension methods.
Alias type resolution remains separate. Namespace-local ordinary and static
using imports still defer; do not add an alias target as a visible namespace.
The isolated alias case covers a string extension with optional external
enum flags, a chained source extension return, and normal external calls.

Readonly fields and getter-only auto-properties now have a narrow
constructor-assignment proof: direct simple assignment in the declaring
constructor, unqualified or explicit this, with matching instance/static
context. No ordinary setter is invented, no derived/other-instance write,
and no nested lambda/local function assignment is accepted. Computed,
abstract and extern properties remain outside this exception.

Explicit interface implementations retain their interface qualifier in the
source symbol index instead of merging with an ordinary same-name member.
For a source interface whose catalog type resolves, use its qualified
interface name; otherwise retain explicit syntax spelling (not a semantic
identity claim). Do not register explicit method/property implementations
in ordinary member/overload/receiver lookup. Direct ordinary references
and reads inside an explicit accessor can now bind to their correct
ordinary declaration; interface dispatch/implementation mapping is deferred.

The local declaration scope cache now retains simple block-local byte
intervals rather than only a method-wide name set. A member use outside
every same-name simple local block can bind to the source member; same or
ancestor block, parameters, pattern, query, foreach and other opaque
declarations remain blockers. The old whole-body name set is derived from
the same cached model for unchanged callers. Ordinary member visibility,
anonymous/outer capture and constructor/static checks remain in force.

Indexer getter, setter and expression bodies are now source member contexts.
The containing member is anchored at its declaration's exact this token,
so overload bodies retain separate IDs even when their compact names match.
Indexer parameters enter the ordinary scope/argument resolver; setter value
remains a shadow rather than being mistaken for a source field. Ordinary
source member reads/writes and method invocations in these bodies now bind.

A local function is its own declaration and parameter scope, not an
intervening nested scope when resolving its body. Stop at that exact
local-function node before applying the nested-function blocker, allowing
its typed receivers and scalar arguments to bind ordinary members and
overloads. Unknown outer captures remain conservative.

Qualified source types now use lexical namespace imports, including accessible
nested types. A static source scalar accessed through such a type qualifier
can prove an extension receiver or scalar argument. Require no local,
parameter, anonymous/outer capture or source member shadow of the root, a
resolved accessible qualifier and the existing static readable member proof;
do not guess instance-member chains as type qualifiers.


An optional Python-only structural candidate database now complements the
Roslyn-verified missing-position sidecar. New Python indexes record evaluated
DefineConstants; `candidate-build` requires a fresh V2 Python index with this
evidence, verifies source hashes, parses each source once, and writes SQLite
indexed candidates. Candidate names are bounded by the source declaration
catalog (ordinary/extension invocation names, field/property names and
indexers). The same five syntax facets are retained. Bound target IDs remain
snapshot-local Python-inferred references; an unbound syntax candidate is
explicitly not a confirmed missing semantic reference, and local shadow
evidence is separately flagged. Exact-name/shape queries read only the DB,
not source or Roslyn. No default build cost. In a synthetic 100,000-row
database with 100 exact-name candidates, exact rows matched a loaded flat
scan and SQLite used candidate_name index; 30-query median open+query
4.744 ms vs flat loaded scan 185.282 ms. This speed is a synthetic lookup
benchmark, not full real-project candidate database build performance.
Per-file candidate row reuse is described below; semantic binding invalidation remains future work.


An opt-in SQLite per-file syntax declaration model cache is now available via
`index --engine python --model-cache PATH` / `syntax-index --model-cache PATH`.
Project ownership, exact source/projection hashes, syntax parser/module
fingerprint and payload digest gate reuse. Changed file or active branch
projection invalidates only that model; unchanged files skip declaration
analysis. Corrupt payloads miss and rebuild, unrelated DBs are rejected.
Cache entries store syntax declaration spans, not ASTs or semantic references;
the existing bounded in-memory tree cache attaches a fresh AST when needed.
Every build still binds the whole project and publishes a new index. Tests
verify cold 2 misses, warm 2 hits, one changed file 1 hit / 1 miss, changed
defines only invalidate the affected projection, and exact shard parity
with cache-disabled builds. The small 1,296-source-call / 4,536-external-call
synthetic warm comparison was 0.959s no-cache vs 1.032s cached (5 alternating
builds; identical shards, 1 hit), so no speedup or default activation is
claimed. This is a foundation for later dependency-aware invalidation.

Candidate database format 2 compresses the detail payload for each row
(zlib level 1). Indexed filter columns remain normal SQLite values; only
the selected page is decompressed. Format 1 text rows remain readable.
Synthetic 100,000-row text vs compressed DB comparison: exact 100 query
rows equal, 96,096,256 → 72,634,368 bytes (-24.41%), 30-query median
1.709 → 1.606 ms. This is an optional database size benchmark; measure
actual STAR size separately.

In method/accessor bodies, collection and array initializer elements and
object initializer assignment right-hand sides are lexical expressions.
Bare member reads and member receivers in these expressions use ordinary
scope, type, visibility and static checks. The constructed object's
assignment left-hand side remains separate, including nested member
initializers; it never falls back to an implicit enclosing member.
Explicit anonymous-object member labels are indexed separately when the
complete ordered shape is proved from exact scalar, nested anonymous,
homogeneous implicit-array or explicitly constructed/cast named value types. Equal shapes share a synthesized
property and its declaration/write locations. Projected simple names and
direct member-access names use the same exact type proof for declarations,
not write references; unknown shapes
and with-expression labels remain outside this pass.

For a direct explicit object initializer, `Member = { ... }` reads the
existing source member with an accessible getter rather than assigning it.
Only the explicit constructed type supplies that lookup; deeper nested
constructed members still need independent proof.

A simple `nameof(identifier)` is a string-valued operator only when the
context proves that the spelling is not shadowed by a source/inherited
member, local/delegate, static import, or unresolved base. Its operand may
reference an ordinary unshadowed source field/property even from static
code. The existing access and visibility checks apply. Qualified and
otherwise complex nameof operands need separate proof.

Optional `candidate-build ... --previous OLD.sqlite --output NEW.sqlite`
reuses complete per-file candidate rows from a read-only SQLite snapshot.
Global discovery names, defines, project identity and parser/module version
must match. Each per-file key includes the exact raw source hash and complete
ordered inferred target evidence from the fresh Python index; unchanged
source whose references changed due to a different declaration is not reused.
Exact row count/checksum protects against corruption. Legacy DBs, incompatible
context or corrupt individual rows are rebuilt. New file order and row IDs
match a clean build; the old DB is never modified. Final source/index status
is checked before marking the new snapshot complete. Candidate rows and
target IDs are still Python inferred, not a proof of full semantic coverage.

A simple source enum constant in a direct property, constructor or method
attribute argument now uses the declared member as context and the existing
unshadowed enum type/member proof. Constant expression operands (such as
bitwise OR) keep their exact token coordinates. Explicit attribute targets,
type/parameter attributes and unproved ambiguous qualifiers remain outside
this first proof.

An explicit source-type cast of a proven typed identifier (object or other
known reference type), including parenthesized and alias-qualified casts,
can root an ordinary source instance member chain or method invocation.
The existing receiver inheritance/visibility and overload resolution checks
apply. Unsupported operands and unresolved cast types remain unbound;
parenthesized expressions are not generally treated as casts.

A syntactically valid `typeof(T)` or `typeof(SomeType)` has the exact
nominal System.Type argument when external CLI metadata proves that type.
The existing overload/indexer selection differentiates Type from object,
string and numeric candidates. A var local initialized by a proved readable
source indexer now reuses that selected result type, rather than requiring
an external indexer expression. Unsupported or ambiguous indexers remain
unbound.

An explicit `: base(...)` initializer now uses the exact direct source base
type (including constructed generic base types), source constructor overload
signatures and visibility. Optional parameters and generic receiver
substitution use ordinary overload selection, so an explicit zero-argument
constructor wins over an omitted optional argument. Unknown or unsupported
possibly applicable overloads block emission; an inaccessible winner is not
replaced by another overload. The existing narrower this-initializer rule is
unchanged. Named/ref/null initializer arguments and implicit/base metadata
without source declarations remain outside this proof.

For a var local initialized by an unqualified source method call or explicit
this-call, a unique source method group can now supply its exact return type
through a complete inheritance chain. The proof requires visibility from the
derived class, valid static/instance context and arity, no competing method
group/field/type, and no unknown external base that could hide the name.
Unsubstituted inherited type parameters remain unsupported. This enables
ordinary property reads, calls and extensions on the resulting local; it
does not claim that an independently unsupported overload invocation has
been semantically bound.

Primitive extension receivers now include a source indexer's declared key
parameters and implicit setter value, plus a local function's own typed
parameters or ordinary local declarations. The exact local-function
boundary is accepted; captured outer names are not reinterpreted as
implicit instance members. Existing overload and extension scope checks
remain in force.

Nullable reference annotations do not change the nominal static receiver
type. A source class/interface/record, known external reference type, array,
or built-in string/object now retains its underlying reference for nullable
annotations; nullable value types retain their separate existing handling.
Unresolved generic parameters and unproved source structs are not stripped.
This fixes member chains through nullable reference-typed source properties,
typed parameters and string/object extension receiver declarations.

A nested namespace's simple same-name alias (for example outer
`using System.Text.RegularExpressions;`, then `namespace N { using Match =
Match; }`) resolves the right-hand-side name through enclosing namespace
declarations and outer imports, not the alias itself or sibling usings.
Require a unique known source/external type or namespace, and reject
competing or unknown outer import evidence. The actual evaluated Regex
metadata preserves Match.Groups, GroupCollection[int/string], and
Capture.Value, allowing exact source extension selection through those
chains when the alias is resolved.

Known built-in string result chains such as Regex group
`match.Groups[5].Value.Replace(".", "").ToDecimal()` inside a foreach now
use the existing bounded contextual scalar argument proof when the ordinary
scalar walker declines that lexical scope. Positional literals, primitive
casts and proved captures still require a precisely supported string method
parameter shape. Unknown/named/mismatched contextual arguments remain
unbound.

Generic array Action overload selection now recognizes an exact direct
external getter on the implicit array lambda element that is absent from
System.Object, such as PropertyInfo.Name. The same proof disqualifies the
competing non-generic Action<object> candidate and supplies a primitive
getter receiver for nested source extension calls. A source field/property's
declared one-dimensional array type is accepted from the declaration prepass
only after lexical shadow checks; an inferred List encoding is not evidence.
Action expression lambdas are limited to valid statement-expression forms
and no nested/async scope. Exact supported outer overload proof still gates
contextual extensions.

Ordinary positional non-generic overloads with exact closed external nominal
argument types now use identity conversions before requiring evidence about
unrelated external user conversions. The proof needs an exact match for
every supplied argument and a unique exact candidate (or explicit arity
winner over omitted optional parameters), with all other signatures known
and no generic, params, ref, named, null or target-typed expression
complications. This recovers source overload families such as
SetInfo(DataRow, bool=false), SetInfo(DataTable, bool=false),
SetInfo(UltraGridRow), SetInfo(object) without assuming external conversion
operators are absent.

An exact declared source indexer on a derived type can now bind even if it
has a known direct source or external class base (STAR DataEngine derives
from DynamicObject). The target must declare the unique exact indexer itself;
visibility/getter/setter checks still apply. This does not resolve inherited
indexers or choose a conversion-based candidate. A missing/unproved base
and unsupported generic target remain conservative.

An indexer's exact source instance receiver may now be a readable implicit
or explicit-this field/property or a proved member chain on a typed local.
The declaration prepass and lexical receiver proof supply the nominal target
without guessing from the indexer key. The same proof is used for selected
source indexer result types in var locals/member chains. Local shadows,
inaccessible/unknown types and unsupported indexer overloads stay unbound.

For source nominal array elements, a proved readable direct getter also
rules out the competing Action<object> lambda. Once the exact outer array
Action overload is selected from the complete declaration catalog, the
lambda's implicit parameter is recorded in that file's syntax scope before
its body is visited. Ordinary source member reads and calls, and nested
primitive extensions, use this precise parameter reference; no parameter
model is registered for an unproved outer overload. Context is cleared
between files.

Direct conditional access `receiver?.Member` and `receiver?.Method(...)`
now uses the exact known nullable-reference/local/instance-member receiver
with ordinary source visibility/overload rules, and bare member conditions
are recorded as reads and structural candidates. No chained or nested
conditional receiver, conditional write, generic call, or unknown dynamic
receiver is reconstructed.

A nested or generic source caller uses the lexical namespace of its
top-level containing type for extension imports. This scope proof is
independent of the known receiver type and local shadows; extension
declarations remain restricted to supported top-level non-generic static
classes. Unproved nested namespace imports/static using and file-local
owners remain conservative. This removes the explicit nested-owner gate
that had kept actual MultiBankImport Regex extension calls unbound even
after its alias was resolved.

A declared dynamic identifier explicitly cast to a known source nominal type
also has that static result receiver type (for example
`((DataEngine)parent).ChildRecords`). Require the contextual dynamic
spelling, no known source/external type shadow, and the exact cast target;
bare dynamic receivers remain unbound.

When the ordinary scalar argument walk encounters a for/foreach/using/catch
scope, an independent positional literal proof still supplies exact scalar
argument types (including zero arguments). Unknown names, ref/named/generic
arguments, and unproved anonymous/local-function boundaries remain outside
this fallback. A separately proved nominal receiver therefore retains
correct external extension overload selection for literal keys inside loops.

After proving a complete non-generic external class-base chain, external
extension overload selection excludes unrelated known source nominal
receivers, unrelated constructed/external class receivers and external
value-type receivers. Receiver conversions for extension invocation are
identity/reference/boxing, not user-defined conversions. An external
interface candidate remains conservative without an exact interface proof;
duplicate source/metadata type identity also blocks exclusion.

A direct typed declaration pattern `if (value is DataRow row)` supplies
its exact receiver/argument type only on a proven positive path: the true
branch and the right operand of a short-circuit && whose left condition
proves the declaration. This enables source member/extension calls and
overload selection without guessing var/dynamic types. Negated, OR,
recursive, false/outside paths and unproved captured scopes remain
conservative. The existing cached lexical declaration inventory gates the
pattern lookup to avoid rescanning ordinary identifiers.

A declared source property of external `ConcurrentBag<T>` retains its
nominal generic slot; for a closed source receiver through its inherited
generic base, that slot is substituted using the proven source hierarchy.
A var foreach over this exact closed bag uses the CLI GetEnumerator
returning IEnumerator<T> and Current VAR slot evidence to infer the
source element. The collection may be accessed on a local initialized
from a verified unique method result. No unknown/generic element or
unverified enumerator pattern is inferred.

For an implicit/explicit-this instance call, the first proved inherited source
method group can provide an exact positional accessible winner even when
a deeper source class declares a same-name overload. Only known ordinary
non-generic signatures with exact argument identity qualify; a hidden
non-method, unknown nearer base, unsupported or ambiguous candidate,
nonidentity-only nearer group or static context is not bypassed. This
addresses inherited generic-class setter notification calls with nameof
without assuming all overloads across the entire hierarchy form one group.

An explicit typed out local such as `TryGet(..., out xColumn col)` retains
its exact type in the direct block scope after declaration, in the if
statement's branches and on a proved right-hand &&/|| path after the out
call. Per-block declaration evidence is cached and gated by the lexical
inventory. An inferred out var, prior or outside-block use, duplicate
declaration, local shadow and captured anonymous scope remain conservative.
This supports ordinary receiver/member typing and scalar argument typing
without assuming a particular return value of TryGet.

Indexed named preview remains read-only and may prove unqualified ordinary own-source required primitive calls after exact declaration and local shadowing checks. Compiler validation remains mandatory before any application.

Read-only designer scan now distinguishes harmless region directives, including labeled endregion, from conditional compilation. It still requires a fresh Roslyn semantic index for constructor/ancestry evidence; do not treat this as pure Python designer move or apply parity.

New opt-in `designer-scan --python-ancestry` uses independently evaluated Compile/ReferencePath input with exact source/CLR class ancestry to inventory explicit new control creations, without reading or publishing a Roslyn index. It is read-only, bounded to explicit verified types and complete ancestry; do not equate it with designer apply/move validation. The caller supplies the evaluated compiler inputs; actual source/reference hashes are rechecked.

Designer ancestry includes all evaluated metadata bytes; embedded interop identities are blockers, never accepted as a Control ancestor. `safe-cast-preview --external-usage ... --sidecar-sha256 ...` may prove a bounded direct reference cast after exact RuntimeHelpers.GetObjectValue(object) invocation and lexical object argument evidence. Preview-only; existing Roslyn application validation remains mandatory.

Read-only named preview may now prove a local, a source string getter, or a string concatenation using exact lexical declaration and source member identities; changes remain subject to compilation and Roslyn validation.

B49 extends opt-in external exact proof for static getters, ordinary static-field scalar calls, bounded scalar index keys, and exact declared own-source closed List returns. Indexed named argument preview accepts exact scalar source getters and ordinary own fields; Roslyn remains required for apply validation. Default engine unchanged. Full external coverage remains incomplete.

B50 candidate extends strict framework facade resolution using a unique versioned definition and independent exact netstandard witness, explicit source-value chains, nonshadowed loop receivers, and uniquely proved small integral widening. Actual STAR comparison required before merging or stating new coverage. Default Roslyn and validation unchanged.

B51 candidate adds the exact explicit CLR interface-cast receiver shape and non-public indexer competitor identity evidence. Actual STAR gate still required; no default engine or edit validation change.

B52 candidate adds opt-in independent automatic request planning from broad syntax candidate names and evaluated physical CLR metadata, preserving explicitly required groups. The plan does not infer symbol bindings; the existing exact catalog/usage pipeline and Roslyn comparison remain independent. It also adds opt-in constructor arity partition and exact String.Trim group handling, retaining full competitor evidence. Actual verification required; default Roslyn and source edit validation unchanged.

B53 candidate proves direct auto-property static getter initializers and explicit by-value extension receiver parameters. No inferred or arbitrary conversion proof; existing exact oracle gates required.

B54 candidate adds exact resource/using receiver scopes, static delegate field-lambda parameter slots, selected getter/indexer-chain var aliases and guarded scalar keys, and explicit nominal same-context named preview arguments. The opt-in request planner weighs direct lexical receiver spelling hints to target ambiguous names more effectively, not as semantic proof. All previous groups remain required; compiler validation and default Roslyn unchanged.

B55 candidate extends guarded lexical receiver proof in ordinary foreach collection headers and exact nested nongeneric source DTO generic slots. Current exact catalog/binder comparison remains required.

B56 candidate improves planner relevance by discounting only witnessed qualified type prefix occurrences (advisory, no candidate/edge removal), adds exact scalar method/property/indexer expression chains and intrinsic int arithmetic, and optimizes CLR metadata read widths plus opt-in trusted content-addressed source/external model cache. Source and external semantic passes remain independent; cache reuse requires matching exact input bytes and selected metadata names. No default or apply change; actual STAR parity and speed must be verified.

- Opt-in attribute constructor proof adds exact Read anchors only on explicit ordinary attribute syntax with verified name/suffix, shadow rules, CLR System.Attribute ancestry, and unique scalar constructor selection; unsupported child Unknown and named/opaque arguments remain separate.

B57 candidate adds optional exact receiver owner/name hints emitted during the existing source-index pass, verified source/evaluated/reference identity, and advisory planner priority for independently discovered declarations. Prior request names may be retained explicitly across evaluated evidence changes without treating prior evidence as current or scanning again. Exact forwarded hierarchy proof permits only all-observed converged concrete CLR identity; unknown, aliases and ambiguity abstain. Source V2 default unchanged; exact actual gates required.

B58 candidate adds a bounded exact static Convert.ToString common String-return proof for fixed one-formal calls; no inner Convert reference emitted. Complete metadata group, qualifier and identity argument proof required.

B59 candidate adds exact CLR arrays (not legacy generic-list encoding), explicit selected scalar keys and scoped source property roots, guarded unqualified inherited property reads, opt-in exact enum constructor arguments, inherited-owner advisory hints, and immutable compact FindUsage lookup with both trusted sidecar and lookup hashes and validation-engine pin. The exact full sidecar is validated at build and selected query results remain independently checked. Actual STAR gate and lookup equivalence required; no default engine or apply change.

B60 candidate adds exact ordinary declaration-pattern receivers, explicit local-function own receivers, strict direct getter/indexer coanchor evidence, and a separately opt-in static evaluated-input seal for literal non-SDK projects. The seal is not a general MSBuild evaluator, does not support STAR's actual conditional/import graph, and makes no fresh compiler or safe-apply claim. Genuine NET48/NET9 exact fixture proof only; preserve all earlier actual gates and default Roslyn.

B61 candidate admits only the proven zero-argument explicit closed List constructor with complete arity blockers, direct exact enum attribute constructor arguments including guarded suffix lookup, and complete ResourceManager.GetObject signatures with exact lexical CultureInfo argument and inherited receiver. No arbitrary conversion or Unknown duplication. The compact lookup engine pin includes the new resource group validator. Actual STAR gate required.
