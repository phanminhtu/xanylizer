# Xanylizer working instructions

Read [WORK_SESSION_GUIDE.md](WORK_SESSION_GUIDE.md) for commands and handoff steps.
Read the relevant sections of [PYTHON_MIGRATION.md](PYTHON_MIGRATION.md) for
migration work. Use [XANY-013](https://github.com/phanminhtu/Task/blob/main/Xanylizer/XANY-013.md)
for the current task status. GitHub main is the source of truth.

- Start with the project index. Check its status and coverage before using results.
  Query the relevant symbol and read only the source spans needed for the task.
- If the index is missing or insufficient, report the gap. Generate an index when
  authorized and the toolchain is available. Ask before broad source reads.
- Keep changes within the requested scope. Follow existing naming and formatting.
  Prefer small reusable functions and preserve public CLI and index contracts.
- Treat Python syntax results as inferred. Keep Roslyn as the default and for
  unverified semantic operations. Compare against Roslyn before enabling edits.
- Run relevant tests, then the full Python suite. For .NET integration use the
  Windows and Ubuntu Verify workflow when a local SDK is unavailable.
- Commit authorized changes to main, check CI results, and update the relevant
  task on Task main after verification. Report failures and remaining work.
- Change the default engine only after verifying equivalence. Removing Roslyn
  requires user approval. Do not overwrite unrelated user changes.
