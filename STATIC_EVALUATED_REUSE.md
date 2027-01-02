# Experimental source-only reuse of an explicit evaluated input graph

**This is not a fresh build or compiler proof.** The normal Python index
already accepts a prior `--evaluated` JSON export, but that export alone
does not establish whether the current MSBuild graph has changed. In the
strictly bounded literal graph below, a local seal lets the Python source
V2 index be rebuilt after edits to existing tracked C# files without running
.NET or MSBuild again. Apply/refactor validation and the Roslyn default
remain unchanged.

```console
python xanylizer.py evaluated-seal capture --project Fixture.csproj --evaluated analysis-out/evaluated.json --seal analysis-out/input-seal.json
python xanylizer.py evaluated-seal verify --project Fixture.csproj --evaluated analysis-out/evaluated.json --seal analysis-out/input-seal.json
python xanylizer.py index Fixture.csproj --engine python --evaluated analysis-out/evaluated.json --evaluated-seal analysis-out/input-seal.json --replace
```

The evaluated JSON must be from the original trusted MSBuild evaluation of
that same literal graph. The seal is a new local file, outside the source V2
directory; it holds project/import and exact CLR-reference hashes, compile
paths and filesystem C# name inventory, but not source text. Existing source
bytes may change. The compile membership must remain identical, all explicit
sources must already be tracked, and the original export bytes, project and
literal imports, defines/options and resolved CLR reference bytes must agree.
The index independently rechecks the actual input hashes and seal just
before publication; a failed guard preserves the preceding V2 directory.
An opt-in index records `EvaluatedGraphReuse` and `FreshCompilerClaim: false`;
the ordinary source V2 default and compiler-verification flags are unchanged.

## Intentionally narrow supported project profile

A non-SDK MSBuild `Project` with literal property values, recursively literal
project-local `Import` declarations, explicit unique `Compile Include` and
already-resolved literal `ReferencePath Include` items. There are no targets,
conditions, globs, custom item metadata, package/project references,
analyzers, source generators, dynamically evaluated expressions, implicit
SDK imports or linked source paths. The project must be at its Git root.
The explicit properties include TargetFramework, DefineConstants,
ImplicitUsings=disable/false and UsingMicrosoftNETSdk=false; actual exported
property values must agree. Example:

```xml
<Project>
  <PropertyGroup>
    <TargetFramework>net9.0</TargetFramework>
    <DefineConstants>FEATURE</DefineConstants>
    <ImplicitUsings>disable</ImplicitUsings>
    <UsingMicrosoftNETSdk>false</UsingMicrosoftNETSdk>
  </PropertyGroup>
  <Import Project="CompileInputs.props" />
</Project>
```

```xml
<Project>
  <ItemGroup>
    <Compile Include="Case.cs" />
    <ReferencePath Include="C:\absolute\path\System.Runtime.dll" />
  </ItemGroup>
</Project>
```

This project describes already resolved static inputs, not a general
buildable SDK project. The test fixture uses actual MSBuild item/property
evaluation and independent C# compilation against genuine NET48/NET9
reference assemblies before and after a source edit.

## Why STAR and general SDK/legacy projects currently abstain

MSBuild permits imported targets, evaluated conditions, file globs, SDK and
package resolvers and arbitrary tasks whose results can depend on source
bytes, environment, generated files, missing paths, or other external state.
A matching hash of the saved export and existing C# paths alone cannot prove
a new MSBuild graph. Supporting a broader restricted profile would require
capturing the complete actual evaluated import graph (including resolver and
missing-file dependencies), sealing relevant SDK/import/asset and environment
inputs, proving default-glob membership and generated/analyzer inputs, and
rejecting any source-dependent build logic outside the proved profile.
A normal SDK/STAR checkout does not satisfy the literal seal and must still
re-evaluate for a fresh compiler-input claim. The prior `--evaluated` mode
remains an explicitly historical snapshot, not compiler freshness.
