# StarAnalyzer external source research

Date: 2026-12-13
Scope: source-only review of all 12 repositories under `R:\CodeIntelligence`. No external repository was built, installed, or modified. MCP and presentation layers were excluded from recommendations.

## Baseline: StarAnalyzer

Source: `tools/StarAnalyzer/Program.cs`, `IndexV2.cs`, `IndexMetadata.cs`, `query_index.py`, `analyze_ios.py`, `README.md`.

`Program.Run` loads one project through an MSBuild subprocess, creates a Roslyn `AdhocWorkspace`, obtains one `Compilation`, and either exports a V2 shard index or runs bounded live queries. `ExportIndex` writes deterministic per-type JSON shards. `IndexV2.GetStateSource` fingerprints tracked Git tree entries; `query_index.py:index_status` checks fingerprint, dirty state, diagnostics, and shard hashes. `query_v2` uses type-to-shard routing and local/foreign IDs. C# references use `SymbolFinder.FindReferencesAsync`; operation classification is in `GetKind`. The project loader currently selects the first target framework. iOS uses `analyze_ios.py:analyze` with Tree-sitter syntax declarations and conservative unresolved candidates; it emits no semantic call graph.

Strengths: compiler-bound C# symbols, source diagnostics, deterministic shards, bounded JSON queries, freshness validation, syntax-only fallback for iOS, no runtime service dependency.

Gaps confirmed by source: one-project indexing; no persistent relational graph; no incremental changed-file reanalysis; no stable cross-index symbol identity; incomplete dispatch/call graph; no data-flow or control-flow model; no semantic rename; no dead-code analysis; no SCIP import/export; no LSP adapter; no C++/Go/Rust/TypeScript engine; `typed` is name matching rather than assignability; output remains JSON-table oriented.

## Repository findings

### 1. agent-lsp

Status: researched. License: `R:\CodeIntelligence\agent-lsp\blackwell-systems-agent-lsp-ad73bd4\LICENSE`; verify license before redistribution.

Architecture: Go LSP process wrapper with language-specific server registry, normalized tool layer, and GCF graph encoding. Relevant code: `internal/tools/indexed.go`, `index_coverage.go`, `change_impact.go`, `callhierarchy.go`, `detect_changes.go`, `rename_validation.go`, `rename_coverage.go`, `cross_repo.go`, `cache_artifact.go`, `internal/encoding/gcf/encode.go`, `internal/encoding/gcf/graph.go`.

Implementation: delegates symbol/reference/definition/call hierarchy to real language servers; validates rename coverage; detects changed symbols and computes affected symbols/tests; emits compact graph/context artifacts; supports multiple repositories and cache artifacts. This is an orchestration layer, not an independent parser.

Comparison: StarAnalyzer has stronger native C# compiler ownership but lacks LSP-backed language breadth, rename coverage checks, and changed-symbol impact traversal.

Reuse: reimplement the changed-file -> symbol -> reverse-reference closure and rename coverage report in C#. Keep LSP as optional executable integration, never as the core index. Avoid copying Go transport code.

Benefit: high for multi-language and impact queries. Complexity: medium. Task: add `impact` query over reverse references; later add an external LSP adapter with explicit freshness/confidence metadata.

### 2. axiomcodegraph

Status: researched. License: inspect repository root license files before code reuse; no assumption made from README.

Architecture: multi-language graph engine with parser/engine selection, SQLite persistence, Souffle/Datalog resolution, language adapters, and SQL query scripts. Relevant code: `graph/`, `graph/web/engine/`, `graph/web/souffle/`, `plugins/axiomcode/skills/axiomcode/scripts/graph_sql.py`, `ax_fresh.py`, `ax_edges.py`, `ax_impact.py` (if present), `tests/fastpath.py`, `tests/indexed_tree.py`, `tests/export_singleflight.py`.

Implementation: layered resolution rules model ownership, selectors, loads, inheritance, dynamic dispatch, path reachability, and impact. SQLite stores symbols/edges. Freshness compares the indexed tree, not only current files. Single-flight export prevents concurrent duplicate index work. Fast paths choose cheaper resolution tiers before expensive analysis.

Comparison: StarAnalyzer has compiler precision for C# and simpler deployment, but lacks persistent graph joins, transitive path/impact queries, indexed-tree identity, and concurrency control.

Reuse: reimplement indexed-tree metadata and single-flight lock in C#; add only targeted relational tables if JSON shards become query bottlenecks. Do not import Souffle initially. Use Datalog only if dispatch/impact rules outgrow ordinary C# graph traversal.

Benefit: high for freshness and graph queries. Complexity: medium-high. Task: add immutable snapshot ID, atomic publish, and reverse-edge impact traversal.

### 3. ckb

Status: researched. Licenses: `LICENSE`, `THIRD-PARTY-LICENSES`; source is Go and includes SCIP/tree-sitter dependencies.

Architecture: SCIP-centered multi-language index service with backend adapters, persistent storage, cursors, federation, graph queries, incremental updates, and cache layers. Relevant code: `internal/backends/scip/adapter.go`, `symbols.go`, `references.go`, `callgraph.go`, `streaming.go`, `rebase.go`, `internal/symbols/treesitter.go`, `internal/envelope/index_freshness.go`, `internal/update/cache.go`, `internal/graph/builder.go`, `internal/graph/ppr.go`, `cmd/ckb/callgraph.go`, `affected_tests.go`, `index.go`.

Implementation: normalizes SCIP symbols and occurrences, supports streaming ingestion, symbol-ID remapping/rebasing, freshness envelopes, incremental index updates, caller/callee queries, architecture graphs, affected tests, and personalized PageRank-style graph ranking.

Comparison: StarAnalyzer V2 has local shard efficiency and Roslyn metadata, but not a standard interchange format, stable symbol identity, cross-repository federation, cursors, or graph ranking.

Reuse: implement a minimal SCIP exporter/importer boundary, stable symbol keys based on Roslyn documentation IDs, and index freshness envelopes. Reimplement graph traversal in C#; do not adopt the service or MCP API.

Benefit: very high for interoperability and cross-project identity. Complexity: high. Tasks: SCIP export first; stable IDs and cross-project merge second; affected-tests query third.

### 4. code-graph-mcp

Status: researched. License: `R:\CodeIntelligence\code-graph-mcp\sdsrss-code-graph-mcp-531e0e9\LICENSE`; vendored `sqlite-vec` has separate licensing obligations.

Architecture: Rust indexing pipeline with SQLite graph storage, tree-sitter ingestion, call/dependency graph queries, optional vector storage, and benchmarks. Relevant code: `src/indexer/`, `src/graph/query.rs`, `src/graph/`, `src/storage/`, `src/database/`, `benches/indexing.rs`, `vendor/sqlite-vec/`.

Implementation: transactional SQLite graph writes, depth-limited call graph traversal, dependency edges, file/symbol nodes, and benchmarked cold/warm indexing. Vector search is auxiliary and excluded from this review.

Comparison: StarAnalyzer avoids native/runtime dependency risk, but JSON shard scans are weaker for multi-hop graph queries and large cross-file datasets.

Reuse: copy no Rust code. Reimplement the bounded BFS/DFS query contract and atomic SQLite publication only if measured JSON query cost justifies it. Prefer current shards plus reverse indexes first.

Benefit: medium-high for large graph queries. Complexity: high if SQLite is introduced. Task: benchmark current `query_v2` before storage migration.

### 5. codegraph

Status: researched. License: inspect root license/packaging metadata before reuse.

Architecture: Python retrieval and code-graph system with benchmarked recall, citation-grounded results, repository ingestion, and graph/context ranking. Relevant code: `src/codegraph/`, `src/codegraph/indexing/`, `src/codegraph/retrieval/`, `tools/benchmark/retrieval_recall/`, `tools/benchmark/citation_validity/`.

Implementation: combines lexical/structural retrieval with graph context and evaluates recall and citation validity. It is retrieval infrastructure, not a compiler semantic engine.

Comparison: StarAnalyzer has precise locations and symbol semantics but no ranking layer beyond bounded query ordering.

Reuse: reimplement deterministic token-budgeted result ranking and source citation fields in Python query code. Keep semantic correctness from Roslyn; do not add embeddings by default.

Benefit: medium for agent output quality. Complexity: low-medium. Task: add score, reason, and source-span fields while preserving existing JSON contracts.

### 6. karellen-lsp-mcp

Status: researched. License: inspect `R:\CodeIntelligence\karellen-lsp-mcp\karellen-karellen-lsp-mcp-4512993\LICENSE` and dependency notices.

Architecture: Python LSP process/session adapter. Relevant source: `src/`, especially server lifecycle, request routing, workspace initialization, document symbols, definitions, references, and diagnostics.

Implementation: normalizes LSP requests across servers and handles process/session state. No independent semantic index was found.

Comparison: StarAnalyzer is persistent and compiler-bound for C#, but cannot consume LSP capabilities for other languages.

Reuse: optional process adapter only. Reimplement a narrow command-line bridge, with timeout and stale-result reporting.

Benefit: medium. Complexity: medium. Task: defer until multi-language demand is explicit.

### 7. OpenLore

Status: researched. License: inspect repository root and `package.json` dependency licenses before reuse.

Architecture: TypeScript local analysis/index pipeline with partial indexing, symbol-change sets, phantom references, call-graph anchored memory, SCIP export, generation-based runtime state, and query-conditioned graph ranking. Relevant code: `src/core/services/one-shot-index-build.ts`, `src/core/runtime/partial-index.ts`, `src/core/services/phantom-references.ts`, `src/core/services/symbol-changed-set.ts`, `src/cli/export/scip.ts`, `src/core/generator/`, ADRs `adr-0009`, `adr-0011`, `adr-0016`.

Implementation: separates generation/index snapshots, supports partial indexes, tracks symbol changes, synthesizes explicit dynamic-dispatch edges with confidence, exports SCIP, and ranks graph context with personalized PageRank.

Comparison: StarAnalyzer has stronger Roslyn binding but lacks snapshot generations, partial reindexing, dynamic edge confidence, and SCIP export.

Reuse: reimplement generation IDs, changed-symbol set, confidence-tagged unresolved/dispatch edges, and SCIP export. Do not copy TypeScript runtime or persisted-memory features.

Benefit: very high for incremental correctness and explainable uncertainty. Complexity: high. Task: confidence-bearing edge schema after stable IDs.

### 8. roslyn-lens

Status: researched. License: `R:\CodeIntelligence\roslyn-lens\jfmeyers-roslyn-lens-493d868\LICENSE`.

Architecture: focused C# Roslyn service with symbol resolver and direct analysis tools. Relevant code: `src/RoslynLens/SymbolResolver.cs`, `Tools/FindReferencesTool.cs`, `FindCallersTool.cs`, `FindSymbolTool.cs`, `GetDependencyGraphTool.cs`, `GetProjectGraphTool.cs`, `GetSymbolDetailTool.cs`, batch counterparts.

Implementation: resolves symbols by semantic model, exposes callers/references/dependency and project graphs, and batches symbol/detail requests.

Comparison: overlaps StarAnalyzer's live Roslyn path. StarAnalyzer already has stronger persisted V2 shards and freshness checks; Roslyn Lens demonstrates missing batch query APIs and project-graph separation.

Reuse: reimplement batch target resolution and project dependency extraction inside existing `Program`/`IndexV2` owners. Do not add a second Roslyn service layer.

Benefit: medium-high. Complexity: low-medium. Tasks: batch query command; project-reference edges; symbol-resolution diagnostics.

### 9. RoslynCSMCP

Status: researched. License: inspect root and project package metadata before reuse.

Architecture: multi-project Roslyn analysis services with cache manager, incremental analyzer, phase 1/2 analysis, source symbol resolver, reference syntax classifier, call hierarchy, dependency graph, batch queries, and quality analyzers. Relevant code: `src/RoslynMcpServer.Core/Services/IncrementalAnalyzer.cs`, `CacheManager.cs`, `FileAnalysisService.cs`, `SourceSymbolResolver.cs`, `CallHierarchyService.cs`, `DependencyGraphService.cs`, `BatchQueryService.cs`, `ReferenceSyntaxClassifier.cs`.

Implementation: separates file/symbol analysis phases, caches semantic work, classifies reference syntax, traverses call hierarchy, batches requests, and computes dependency/quality findings.

Comparison: StarAnalyzer has better deterministic publishing but redoes full project compilation/index export and lacks syntax-kind detail for persisted references.

Reuse: reimplement phase separation, cache keys, and reference syntax classification using current Roslyn operation APIs. Do not import service/MCP classes.

Benefit: high for incremental performance and edge quality. Complexity: medium. Task: cache per-document syntax/semantic extraction keyed by compilation fingerprint.

### 10. RoslynMcp

Status: researched. License: `R:\CodeIntelligence\RoslynMcp\MadQ-RoslynMcp-87d40d8\LICENSE`.

Architecture: Roslyn workspace manager with physical-file index, pagination cache, semantic analysis tools, call graph, unused-symbol detection, symbol rename preview/apply, and backup/local-history stores. Relevant code: `src/RoslynMcp/WorkspaceManager.Instance.PhysicalFileIndex.cs`, `PaginationCache.cs`, `Tools/Analysis/GetCallGraphTool.cs`, `FindReferencesTool.cs`, `FindUnusedTool.cs`, `Tools/Rename/PreviewRenameTool.cs`, `ApplyRenameTool.cs`, `SymbolVisitors.cs`, `ReferenceOrigin.cs`.

Implementation: workspace/project reuse, paginated output, compiler-bound call/reference/implementation queries, unused-symbol heuristics, rename conflict detection, and reversible file backups.

Comparison: StarAnalyzer lacks semantic rename and dead-code heuristics, but should keep its read-only CLI and generated-index contract.

Reuse: reimplement rename as a separate explicit command only after preview/conflict reporting; reimplement unused analysis as conservative candidates with confidence and exclusions. Use documentation-comment IDs for persisted identity.

Benefit: high. Complexity: medium-high. Tasks: `rename --preview`; `unused --candidate`; backup is unnecessary for read-only research index.

### 11. serena

Status: researched. Licenses: `LICENSE`, `LICENSES/MIT.txt`, `LICENSES/GPL-3.0-or-later.txt`; language-server dependencies may impose additional terms.

Architecture: Python multi-language LSP facade (`src/solidlsp`) plus symbol tools (`src/serena/tools/symbol_tools.py`, `src/serena/symbol.py`) and cache/process utilities.

Implementation: language-server lifecycle, document-symbol trees, definition/reference/implementation requests, symbol extraction, project-specific test fixtures for C#, Go, Rust, TypeScript, Swift, and others, plus process/cache persistence.

Comparison: StarAnalyzer's native C# index has better deterministic persistence and no server process, but no broad language coverage or normalized symbol-tool contract.

Reuse: use the normalized symbol schema as an interoperability reference. Reimplement only a bounded external-LSP adapter if required. Do not embed GPL-dependent code without a licensing decision.

Benefit: high for language breadth, low for C# core. Complexity: medium-high. Task: define language-neutral import schema before adapters.

### 12. sharplens-mcp

Status: researched. License: `R:\CodeIntelligence\sharplens-mcp\pzalutski-pixel-sharplens-mcp-35c4196\LICENSE`.

Architecture: Roslyn semantic analysis library with explicit call-edge, dependency, cross-compilation symbol, generated-reference, unused-symbol, and rename-conflict models. Relevant code: `src/CallEdgeCollector.cs`, `CallEdge.cs`, `RoslynService.CallAnalysis.cs`, `RoslynService.ReferenceSites.cs`, `RoslynService.DependencyGraphs.cs`, `CrossCompilationSymbol.cs`, `CrossCompilationSymbolComparer.cs`, `SolutionTypeIndex.cs`, `MetadataTypeIndex.cs`, `RenameConflictResolution.cs`.

Implementation: walks `IOperation` trees; records operators, conversions, accessors, indexers, property reads/writes, dispatch edges, exception/throw sites, generated references, cross-compilation identity, dependency cycles, and rename conflicts.

Comparison: this is the strongest direct algorithm match. StarAnalyzer's `GetKind` classifies references but does not persist complete operation-derived call edges, dispatch, accessor effects, or exception flow.

Reuse: reimplement the operation visitor in `Program.cs`/`IndexV2.cs`, persist edge kind, dispatch flag, receiver type, read/write flags, and throw sites. Reuse concepts only after license review; do not copy source wholesale.

Benefit: very high for call graph, impact, and dead-code quality. Complexity: high. Task: operation-derived call-edge export is first priority.

## Consolidated feature matrix

| Feature | StarAnalyzer | Strongest evidence | Recommendation |
|---|---|---|---|
| C# semantic symbols | Roslyn, persisted shards | RoslynLens, RoslynMcp, SharpLens | Keep current engine; add batch APIs |
| References | Roslyn `FindReferencesAsync` | RoslynCSMCP, SharpLens | Persist operation/reference metadata |
| Call graph | Partial operation kind | SharpLens, CKB, code-graph-mcp | Add operation visitor and bounded traversal |
| Dispatch/inheritance | Base/interfaces, limited edges | SharpLens, OpenLore, Axiom | Add confidence-tagged dispatch edges |
| Incremental index | Fingerprint detects staleness | CKB, OpenLore, RoslynCSMCP | Add changed-file/symbol reindex |
| Persistent storage | JSON shards | CKB, Axiom, code-graph-mcp | Keep shards; benchmark before SQLite |
| Stable identity | Snapshot-local IDs | CKB, OpenLore, RoslynMcp | Add Roslyn documentation-ID identity |
| SCIP | None | CKB, OpenLore | Add exporter/importer boundary |
| LSP/multi-language | iOS syntax only | agent-lsp, Serena, karellen | Optional external adapter |
| Impact analysis | None | agent-lsp, CKB, Axiom, OpenLore | Add reverse-reference closure |
| Rename | None | RoslynMcp, agent-lsp, SharpLens | Preview-only semantic rename |
| Dead code | None | RoslynMcp, SharpLens | Conservative candidate query |
| Data/control flow | None | SharpLens operation/throw model | Add only operation-derived facts first |
| Token-efficient output | bounded limits | codegraph, current query | Add ranked, confidence-tagged summaries |

## Prioritized integration backlog

1. **P0 — operation-derived C# edges.** Add a semantic operation visitor beside `GetKind`; persist calls, accessors, operators, dispatch, reads/writes, and throw sites. Validate against SharpLens-style cases.
2. **P0 — stable symbol identity.** Persist Roslyn documentation-comment IDs plus project/assembly identity. Keep snapshot-local IDs for shard locality.
3. **P0 — reverse impact query.** Build caller/reference reverse indexes and bounded BFS. Return confidence, edge kind, file, line, and truncation metadata.
4. **P1 — incremental indexing.** Reuse current Git fingerprint. Reanalyze changed documents, invalidate dependent documents, and atomically publish a new generation.
5. **P1 — SCIP export.** Map symbols, declarations, definitions, and occurrences to SCIP. Mark unsupported dispatch and syntax-only edges explicitly.
6. **P1 — project/solution graph.** Load project references, preserve target-framework identity, and merge stable symbols across projects.
7. **P1 — rename preview.** Use Roslyn rename APIs, report conflicts/unresolved locations, and write nothing without an explicit future command.
8. **P2 — conservative unused candidates.** Exclude entry points, overrides, interface implementations, reflection-sensitive members, generated code, and public API unless evidence is strong.
9. **P2 — language adapter boundary.** Define import schema for LSP/SCIP providers. Keep C#, iOS, and future Go/Rust/TypeScript providers outside the core compiler path.
10. **P2 — query ranking/output.** Add deterministic score, confidence, source citation, and token-budget truncation without changing existing commands.
11. **P3 — relational storage.** Consider SQLite only after measured shard/query benchmarks show a material bottleneck.
12. **P3 — data/control-flow expansion.** Add CFG/data-flow facts only for concrete requested analyses; avoid speculative framework growth.

## License and integration policy

No source was copied. Each repository has a license or dependency-license surface identified above; exact reuse requires legal review of the repository license, vendored code, and transitive packages. Preferred path is clean-room C# reimplementation of observed algorithms, with source attribution in future implementation notes. Do not add MCP, server code, GPL-derived code, or vendored native libraries to StarAnalyzer as part of this research.

## Research completeness

All 12 downloaded repositories were enumerated and each received a source-focused architecture and comparison entry. No external project was built or installed. Findings are based on implementation files and bounded source inspection; README-only claims were not used as evidence.
