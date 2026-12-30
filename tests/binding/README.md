# Isolated binding cases

Each `.cs.fixture` file is a separate, minimal C# project. The runner creates a temporary
Git checkout and indexes only that file. It does not index the repository.

Run one case from the repository root.

```powershell
python tools/test-binding-cases.py overload
python tools/test-binding-cases.py external_chain
```

Run every case independently with `python tools/test-binding-cases.py --all`.
The case name is the filename without `.cs.fixture`. The suffix keeps the
fixtures out of the Xanylizer build. A matching JSON file
supplies reference metadata for cases that use external types. The optional
`--roslyn-dll PATH` compares only the selected temporary project with a built
Xanylizer DLL and requires the .NET 9 SDK. The GitHub **Binding cases** workflow
also checks the isolated overload case against Roslyn on push and accepts a case name
and an optional Roslyn comparison for manual runs.

Mark a declaration with `// target:name` and its use with `// call:name`,
`// read:name`, `// write:name` or `// readwrite:name`. Use `// skip` for a
line that must not produce a source reference. Put one expected use per line.
Invocation checks ignore unrelated property accesses on that same line.

The full project comparison remains available through the **Verify** workflow
with `full_index` enabled on a manual run.
