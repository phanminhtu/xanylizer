param(
    [string]$Project = "Star.csproj",
    [int]$Workers = 10
)

$ErrorActionPreference = "Stop"
if ($Workers -lt 2) { throw "Workers must be at least 2" }

$root = Split-Path -Parent (Resolve-Path $Project).Path
$Project = (Resolve-Path $Project).Path
$folder = Join-Path $root "analysis-out"
$previousWorkers = $env:STARANALYZER_WORKERS
$previousCache = $env:STARANALYZER_CSHARP_CACHE

function Invoke-IndexBenchmark([int]$Count) {
    $env:STARANALYZER_WORKERS = "$Count"
    $log = [System.Collections.Generic.List[string]]::new()
    $timer = [Diagnostics.Stopwatch]::StartNew()
    # Native stderr is diagnostic output, not a PowerShell terminating error.
    $ErrorActionPreference = "Continue"
    staranalyzer index $Project 2>&1 | ForEach-Object {
        $line = $_.ToString()
        $log.Add($line)
        Write-Host $line
    }
    $code = $LASTEXITCODE
    $timer.Stop()
    $ErrorActionPreference = "Stop"
    if ($code -ne 0) { throw "Index failed: $code" }

    $manifest = Get-Content (Join-Path $folder "index.json") -Raw | ConvertFrom-Json
    $hashes = @(
        Get-ChildItem (Join-Path $folder "types") -Filter *.json -File |
            Sort-Object Name | ForEach-Object {
                "$($_.Name)|$((Get-FileHash $_.FullName -Algorithm SHA256).Hash)"
            }
    )
    $manifestHash = (Get-FileHash (Join-Path $folder "index.json") -Algorithm SHA256).Hash
    [pscustomobject]@{
        Workers = $Count
        Seconds = $timer.Elapsed.TotalSeconds
        ManifestHash = $manifestHash
        Hashes = $hashes
        SourceCommit = $manifest.SourceCommit
        SourceFingerprint = $manifest.SourceFingerprint
        CompilationFingerprint = $manifest.CompilationFingerprint
        CompilerErrors = @($manifest.CompilerErrors).Count
        WorkspaceDiagnostics = @($manifest.WorkspaceDiagnostics).Count
        UnresolvedCandidates = $manifest.UnresolvedCandidates
        SymbolCount = $manifest.SymbolCount
        ReferenceCount = $manifest.ReferenceCount
        IsDirty = $manifest.IsDirty
        Log = @($log.ToArray())
    }
}

try {
    $env:STARANALYZER_CSHARP_CACHE = "0"
    $serial = Invoke-IndexBenchmark 1
    $parallel = Invoke-IndexBenchmark $Workers
    $diff = @(Compare-Object $serial.Hashes $parallel.Hashes)
    $equivalent = $diff.Count -eq 0 -and $serial.ManifestHash -eq $parallel.ManifestHash
    $clean = !$serial.IsDirty -and !$parallel.IsDirty
    $report = [ordered]@{
        Project = Split-Path $Project -Leaf
        LogicalProcessors = [Environment]::ProcessorCount
        Speedup = $serial.Seconds / $parallel.Seconds
        Equivalent = $equivalent
        CleanSource = $clean
        ShardCount = $parallel.Hashes.Count
        ShardDifferences = $diff.Count
        Differences = $diff
        Serial = $serial | Select-Object * -ExcludeProperty Hashes
        Parallel = $parallel | Select-Object * -ExcludeProperty Hashes
    }
    $report | ConvertTo-Json -Depth 10 | Set-Content (Join-Path $folder "benchmark-csharp.json") -Encoding UTF8
    Write-Host ("Benchmark: serial={0:F3}s parallel={1:F3}s speedup={2:F2}x equivalent={3}" -f $serial.Seconds, $parallel.Seconds, $report.Speedup, $equivalent)
    if (!$equivalent -or !$clean) { throw "Index equivalence or source cleanliness check failed; inspect benchmark-csharp.json" }
}
finally {
    $env:STARANALYZER_WORKERS = $previousWorkers
    $env:STARANALYZER_CSHARP_CACHE = $previousCache
}
