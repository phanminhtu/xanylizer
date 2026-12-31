# Binding gap diagnostics (opt-in / WIP)

This tool groups verified missing member positions by the last meaningful binding gate, receiver/type evidence, and expected invocation family. It instruments only the in-memory Python index build and does not modify the analyzer runtime or application source. It runs **one** full build for all report positions.

## Run

Use the same evaluated compiler export and exact source commit as a verified missing-members report. The candidate analyzer may differ from the report analyzer, but both SHA pins are checked explicitly.

```text
python tools/diagnose_binding_gap_groups.py --analyzer-root . --project <project.csproj> --evaluated <msbuild.json> --missing-report <missing-members.json> --expected-report-analyzer <baseline SHA> --expected-analyzer <candidate SHA> --output <gap-groups.json> --expected-manifest-sha256 <normal candidate manifest SHA256>
```

Omit `--expected-manifest-sha256` if the independent normal candidate build has not finished; the report then records the actual manifest hash with `manifest_equal: null`. Compare hashes before relying on groups. Use `--replace` only to replace an existing Python index through the normal validated replacement path. `--include-events` adds at most 24 recent normalized events per target position. By default the artifact contains only terminal evidence, group counts, and up to four examples per group.

- `unseen`: no matching instrumented position was reached; inspect the structural candidate anchor.
- `emitted-at-missing-anchor`: Python emitted an edge at a baseline missing position; the expected target may now be recovered or a different edge may have been emitted.
- Deferred selection/extension or access gate labels map to original analyzer source lines. They are diagnostic evidence, not an automatic correctness conclusion.
- Filter the baseline positions against the independently verified candidate missing report before prioritizing remaining fixes. Never count recovery solely from a diagnostic event.

The artifact includes exact report/analyzer/source/manifest hashes and bounded semantic summaries. No source text or entire candidate inventories are emitted.

## Synthetic checks

From an analyzer checkout with the existing Python dependencies installed:

```text
python tools/test_diagnose_invocation_gap_groups.py
python tools/test_diagnose_access_gap_groups.py
python tools/test_diagnose_binding_gap_groups.py
```

These optional tests compare normal and instrumented index shards (including exact manifest bytes in the combined/access checks), validate exact-position routing, and include both unbound and unseen anchors. The ordinary index path has no dependency on these diagnostic modules.
