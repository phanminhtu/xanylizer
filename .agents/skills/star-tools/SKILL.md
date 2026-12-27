---
name: star-tools
description: Bounded StarAnalyzer semantic navigation and Designer analysis. Load for tool or semantic work.
---

# STAR tools

From repo root, use targeted queries and read only needed source ranges. Never load whole indexes or generated reports.

- Check `staranalyzer query status` for freshness and diagnostics.
- Use `staranalyzer query lookup NAME --kind Method` for exact counts. Add `--detail` for files or `--extension` for extensions. Prefer qualified targets and bounded output.
- Use `query search`, `symbol`, `members`, `refs`, `calls`, `inheritance`, `typed` as needed. Check unresolved candidates and compiler diagnostics before claiming completeness.
- For context, read `staranalyzer capabilities` once when needed. Interpret the request with the agent model and send a structured JSON plan via stdin or `context --plan FILE`. Use explicit rule_terms and include_source only for needed source. Resolve ambiguous scope before edits.
- Markdown routing uses front matter applies, required, keywords and scope. Do not read unrelated rules.
- Use targeted rg for strings, SQL, reflection, dynamic bindings and unresolved names. Verify changed files against current source.
- Generate index or designer output only when needed. Extract relevant Designer records only. See phanminhtu/xanylizer: README.md for maintenance and publishing.

## GitHub-only access

Pin the commit and fetch only the manifest and relevant shards. For a simple name, lookup page is the first SHA-256 byte of its casefolded UTF-8 name modulo 64, formatted as two hex digits. Decode integer values using the page strings table. Report snapshot freshness. Never claim local commands ran remotely.

## Gaps

Verify unexpected results against freshness and targeted source. Record distinct issues in phanminhtu/xanylizer: ISSUES.md with query, expected/actual, version, evidence, workaround and status. Close only after a reproducing test passes. For other repos use StarAnalyzer.ISSUES.md if the shared backlog is unavailable. Never include secrets or raw dumps.

Semantic coverage excludes some implicit, dynamic and external behavior. Check source before conclusions about dispatch or unused code.
