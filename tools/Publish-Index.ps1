param(
    [Parameter(Mandatory = $true)]
    [string]$Project,
    [switch]$NoPush
)
$ErrorActionPreference = 'Stop'
$Project = (Resolve-Path -LiteralPath $Project).Path
$Root = Split-Path -Parent $Project
Push-Location $Root
try {
    git diff --cached --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Commit staged changes before publishing.' }

    $SourcePaths = @((Split-Path -Leaf $Project), 'src', 'Properties', 'Dependencies', 'Directory.Build.props', 'Directory.Build.targets', 'NuGet.Config', 'nuget.config', 'packages.config', 'global.json')
    $Dirty = git status '--porcelain' '--untracked-files=normal' '--' @SourcePaths
    if ($LASTEXITCODE -ne 0 -or $Dirty) { throw 'Commit source changes before publishing.' }

    xanylizer query status
    if ($LASTEXITCODE -ne 0) {
        xanylizer index $Project
        if ($LASTEXITCODE -ne 0) { throw 'Xanylizer index failed.' }
        xanylizer query status
        if ($LASTEXITCODE -ne 0) {
            xanylizer query diagnostics
            throw 'Generated index is not fresh. Resolve the reported diagnostics before publishing.'
        }
    }
    xanylizer query build-lookup
    if ($LASTEXITCODE -ne 0) { throw 'Lookup generation failed.' }

    git add '-A' '--' 'analysis-out/index.json' 'analysis-out/types' 'analysis-out/lookup'
    if ($LASTEXITCODE -ne 0) { throw 'git add failed.' }
    git diff --cached --quiet
    if ($LASTEXITCODE -eq 1) {
        git commit -m 'Update semantic index'
        if ($LASTEXITCODE -ne 0) { throw 'git commit failed.' }
    } elseif ($LASTEXITCODE -ne 0) { throw 'git diff failed.' }

    if (-not $NoPush) {
        git push
        if ($LASTEXITCODE -ne 0) { throw 'git push failed.' }
    }
} finally {
    Pop-Location
}
