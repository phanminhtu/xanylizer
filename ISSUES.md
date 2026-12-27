# StarAnalyzer improvement backlog

Record reproducible tool gaps here when discovered during repository work. Do not load this file during ordinary tasks; read it only to report, investigate, or resolve a StarAnalyzer issue.

## Reporting contract

- Report unsupported operations, exceptions, incorrect results, unexpected empty/null results confirmed against source, missing metadata, or incomplete coverage that prevents a task.
- An empty result alone is not a bug. Check the query, index freshness, diagnostics and a targeted source lookup first. Record unverified cases as suspected, not confirmed.
- Use one entry per distinct issue. Search existing headings before adding; append new evidence to the matching entry. Preserve concurrent changes.
- Include date (ISO 8601), tool version, repository, operation/query (sanitized), expected vs actual result, evidence, workaround and status.
- Never record credentials, secrets, personal data or entire source/index dumps.
- Keep entries open until the fix is verified by a reproducing test. Record the fix commit and test result when closing. Do not delete historical entries.

## Issues

<!-- Append entries under this heading using the format below.

### SA-YYYYMMDD-short-slug — concise title
- Status: suspected | confirmed | resolved
- Version / repository:
- Query / operation:
- Expected:
- Actual:
- Evidence / freshness / diagnostics:
- Workaround:
- Fix / verification: pending

-->


### SA-20261215-file-context-source-flag — File context ignores source exclusion
- Status: resolved
- Version / repository: WLEDMM; index benchmark recorded 4.10.14, executing CLI version not independently captured; protocol 1, revision 2.
- Query / operation: context plan with operation=file, target=wled00/wled.cpp, include_source=false.
- Expected: bounded metadata-only file context when source inclusion is false, or an explicit capability declaration that file always returns source.
- Actual: files entries contain full source (wled.cpp lines 1–1641); core results array is empty. Six module contexts total 1,972,843 bytes. Empty results alone is not a separate defect because file output is stored under files.
- Evidence / freshness / diagnostics: WLEDMM analysis-out/project-context/01-core.json, blob 7abba99691649c72d70bb7941a954245ba51c8c1; query status fresh=true, compiler errors=0, workspace diagnostics=5.
- Workaround: use bounded symbol/members/calls/refs queries; extract selected source ranges only.
- Fix / verification: `context` file queries honor `include_source`; false returns metadata only, true honors offset/limit and reports omitted lines. Regression tests cover both modes. Same README query measured 42,866 UTF-8 bytes before and 421 after (99.02% reduction).

### SA-20261215-cpp-partial-coverage — C/C++ compiler coverage gaps
- Status: confirmed limitations, not five independent production bugs.
- Version / repository: WLEDMM; benchmark 4.10.14, current CLI version not independently captured; LibClang, revision 2.
- Query / operation: query status; query diagnostics; selected ESP32-S3 compilation database.
- Expected: clearly distinguish project TU coverage, external exclusions and unsupported language constructs; preserve accurate diagnostic evidence.
- Actual: fresh=true, complete=false, PartialCompilerIndex, zero compiler errors, five workspace diagnostics. Benchmark reports 67/411 TUs; this ratio is not a project-source coverage metric.
- Evidence / freshness / diagnostics: source commit b26c8fbbe1dcd65fabd1879ae1d053188d20204c; WLEDMM analysis-out/benchmark.txt and local query diagnostics dated 2026-12-15. Five limitations:
  1. Experimental cache may miss implicit search paths, symlink topology and untracked compiler inputs.
  2. GCC fast16 typedef compatibility active for 67 TUs; cross-compiler equivalence not guaranteed.
  3. lib/NeoESP32RmtHI/src/NeoESP32RmtHI.S excluded from semantic AST; only syntax-level calls/exports/labels available.
  4. wled00/p4_mul16x16.S excluded from semantic AST; no extracted calls/exports/labels in selected configuration.
  5. Generated wled00/wled00.ino.cpp missing; original sketch parsed with Arduino.h without reconstructing automatic prototypes.
- Workaround: targeted source verification, full cache refresh when compiler inputs change, regenerate Arduino build artifacts if needed; distinguish syntax evidence from resolved references.
- Assessment: cache invalidation and GCC typedef compatibility are designed/toolchain-dependent limits; assembly and generated Arduino source require external build artifacts; no independent safe fix is evidenced in this repository.
- Fix / verification: pending. Report TU exclusion reasons and project/external counts; test cache invalidation, typedef compatibility, assembly evidence and generated sketch fallback separately. Do not claim complete semantic coverage of assembly or inactive branches.

### SA-20261221-align-project-scope — Uncompiled legacy sources stop preview
- Status: resolved
- Version / repository: 4.11.1, phanminhtu/Star at 8440285
- Query / operation: align --preview
- Expected: process tracked Compile items from Star.csproj.
- Actual: all tracked C# files were scanned, including FrmNewOrder.cs outside the project.
- Evidence: invalid _Lambda$__100 and _Lambda$__101 identifiers at lines 759 and 765.
- Workaround: pass --file for each intended source.
- Fix / verification: 4.11.2 shares legacy project selection across align and replace. Tested 294 Compile files plus the excluded legacy file, 198 files changed on a disposable copy and zero on the second run. Explicit file selection still reports invalid syntax.
