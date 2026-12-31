param([string]$Python = 'python')

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$pythonPath = (Get-Command $Python -CommandType Application | Select-Object -First 1).Source
$previousDll = $env:XANYLIZER_TEST_DLL
$previousPython = $env:XANYLIZER_PYTHON
$export = [System.IO.Path]::GetTempFileName()

function Invoke-CheckedNative {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Executable failed with exit code $LASTEXITCODE."
    }
}

Push-Location $root
try {
    $revision = Invoke-CheckedNative 'git' @('rev-parse', 'HEAD')
    Write-Host "Testing commit $revision"
    Invoke-CheckedNative $pythonPath @('-c', 'import tree_sitter, tree_sitter_c_sharp')
    Invoke-CheckedNative 'dotnet' @('build', 'Xanylizer.csproj', '-c', 'Release')
    $dll = Join-Path $root 'bin/Release/net9.0/Xanylizer.dll'
    if (-not (Test-Path $dll -PathType Leaf)) { throw "Missing DLL: $dll" }
    $env:XANYLIZER_TEST_DLL = $dll
    $env:XANYLIZER_PYTHON = $pythonPath
    Invoke-CheckedNative $pythonPath @('-m', 'unittest', 'discover', '-p', 'test_*.py')
    Invoke-CheckedNative 'dotnet' @($dll, 'project-info', 'Xanylizer.csproj') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'files', '.', '--suffix', '.cs', '--limit', '1') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'syntax', 'Program.cs', '--limit', '1') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'project-evidence', 'Xanylizer.csproj') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'findusage', '--help') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'structural-query', '--help') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'candidate-build', '--help') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'candidate-query', '--help') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'type-uses', '--help') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'method-candidates', '--help') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'parameter-refs', '--help') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'named-preview', '--help') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'safe-cast-preview', '--help') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'designer-scan', '--help') | Out-Null
    Invoke-CheckedNative 'dotnet' @($dll, 'designer-move-python', '--help') | Out-Null
    $project = Join-Path $root 'Xanylizer.csproj'
    Invoke-CheckedNative 'dotnet' @('msbuild', $project, '-nologo',
        '-getProperty:MSBuildProjectFullPath,MSBuildVersion,Configuration,TargetFramework',
        '-getItem:Compile,Reference,ProjectReference,PackageReference') | Set-Content -Encoding utf8 $export
    Invoke-CheckedNative 'dotnet' @($dll, 'project-evidence', $project, '--evaluated', $export) | Out-Null
    Write-Host "PASS: Windows build, tests and CLI smoke checks at $revision"
}
finally {
    $env:XANYLIZER_TEST_DLL = $previousDll
    $env:XANYLIZER_PYTHON = $previousPython
    Remove-Item $export -ErrorAction SilentlyContinue
    Pop-Location
}
