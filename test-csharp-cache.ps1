param([string]$Report = "analysis-out/benchmark-csharp-invalidation.json")
$ErrorActionPreference = "Stop"
$Report = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Report)
$temp = Join-Path ([IO.Path]::GetTempPath()) ("staranalyzer-cache-test-" + [guid]::NewGuid().ToString("N"))
$previous = $env:STARANALYZER_CSHARP_CACHE
$cases = [Collections.Generic.List[object]]::new()
$passed = $false
$failure = $null
function Native([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed: $LASTEXITCODE" }
}
function Commit-Source([string]$Message) {
    Native git @("add","Fixture.csproj","A.cs","B.cs",".gitignore")
    Native git @("commit","-m",$Message)
}
function Index([bool]$Cache) {
    $env:STARANALYZER_CSHARP_CACHE = if ($Cache) { "1" } else { "0" }
    $ErrorActionPreference = "Continue"
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $log = @(staranalyzer index Fixture.csproj 2>&1 | ForEach-Object {
        $line = $_.ToString()
        Write-Host $line
        $line
    })
    $code = $LASTEXITCODE
    $timer.Stop()
    $ErrorActionPreference = "Stop"
    if ($code -ne 0) { throw "Index failed: $code" }
    $manifest = Get-Content analysis-out/index.json -Raw | ConvertFrom-Json
    if (@($manifest.CompilerErrors).Count -ne 0 -or @($manifest.WorkspaceDiagnostics).Count -ne 0) {
        throw "Fixture diagnostics are not empty"
    }
    $hashes = @(Get-ChildItem analysis-out/types -Filter *.json -File | Sort-Object Name |
        ForEach-Object { "$($_.Name)|$((Get-FileHash $_.FullName).Hash)" })
    [pscustomobject]@{
        Hit = [bool]($log -match "whole index cache hit")
        Seconds = $timer.Elapsed.TotalSeconds
        Hashes = $hashes
        Manifest = $manifest
        Log = $log
    }
}
function Check([string]$Name, [bool]$Expected) {
    $actual = Index $true
    $baseline = Index $false
    $diff = @(Compare-Object $actual.Hashes $baseline.Hashes)
    # SourceCommit can differ after an index-only commit; compare all other manifest fields.
    $actual.Manifest.PSObject.Properties.Remove("SourceCommit")
    $baseline.Manifest.PSObject.Properties.Remove("SourceCommit")
    $same = $diff.Count -eq 0 -and
        ($actual.Manifest | ConvertTo-Json -Depth 100 -Compress) -ceq
        ($baseline.Manifest | ConvertTo-Json -Depth 100 -Compress)
    $ok = $actual.Hit -eq $Expected -and $same
    $cases.Add([pscustomobject]@{
        Name = $Name; ExpectedHit = $Expected; ActualHit = $actual.Hit
        Equivalent = $same; ShardDifferences = $diff.Count
        Seconds = $actual.Seconds; Passed = $ok; Log = $actual.Log
        ActualFingerprint = $actual.Manifest.CompilationFingerprint
        BaselineFingerprint = $baseline.Manifest.CompilationFingerprint
        ActualSourceFingerprint = $actual.Manifest.SourceFingerprint
        BaselineSourceFingerprint = $baseline.Manifest.SourceFingerprint
        BaselineLog = $baseline.Log
    })
    if (!$ok) { throw "Failed: $Name" }
    # Full baseline may change provenance. Re-seed a cache record if necessary.
    if ($Name -eq "index-only commit") {
        $null = Index $true
    }
}
New-Item -ItemType Directory -Path $temp | Out-Null
Push-Location $temp
try {
    Native git @("init","-q")
    Native git @("config","user.name","StarAnalyzer Test")
    Native git @("config","user.email","test@example.invalid")
    Native git @("config","commit.gpgsign","false")
    @("bin/","obj/","deps/") | Set-Content .gitignore -Encoding ASCII
    @'
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net9.0</TargetFramework>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
    <IncludeSourceRevisionInInformationalVersion>false</IncludeSourceRevisionInInformationalVersion>
    <EnableSourceControlManagerQueries>false</EnableSourceControlManagerQueries>
    <DefineConstants>FIRST</DefineConstants>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include="A.cs;B.cs" />
    <Reference Include="FixtureDependency"><HintPath>deps/FixtureDependency.dll</HintPath></Reference>
  </ItemGroup>
</Project>
'@ | Set-Content Fixture.csproj -Encoding ASCII
    'public class A { public static int Value(int x) => x + 1; }' | Set-Content A.cs -Encoding ASCII
    @'
public class B {
#if FIRST
    public int Get() => A.Value(1) + FixtureDependency.D.Value();
#else
    public int Get() => A.Value(2) + FixtureDependency.D.Value();
#endif
}
'@ | Set-Content B.cs -Encoding ASCII
    New-Item -ItemType Directory deps | Out-Null
    @'
<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>
'@ | Set-Content deps/FixtureDependency.csproj -Encoding ASCII
    'namespace FixtureDependency; public static class D { public static int Value() => 1; }' | Set-Content deps/D.cs -Encoding ASCII
    Native dotnet @("build","deps/FixtureDependency.csproj","-c","Release","-o","deps/out")
    Copy-Item deps/out/FixtureDependency.dll deps/FixtureDependency.dll
    Native dotnet @("restore","Fixture.csproj")
    Commit-Source "Initial fixture"
    Check "cold" $false
    Check "unchanged" $true
    'public class A { public static int Value(int x) => x + 2; }' | Set-Content A.cs -Encoding ASCII
    Check "dirty source" $false
    Commit-Source "Edit method body"
    Check "committed source edit" $false
    Check "unchanged after source edit" $true
    'public class A { public static int Value(long x) => (int)x + 2; }' | Set-Content A.cs -Encoding ASCII
    Commit-Source "Change signature"
    Check "cross-file signature change" $false
    'namespace FixtureDependency; public static class D { public static int Value() => 2; }' | Set-Content deps/D.cs -Encoding ASCII
    Native dotnet @("build","deps/FixtureDependency.csproj","-c","Release","-o","deps/out")
    Copy-Item deps/out/FixtureDependency.dll deps/FixtureDependency.dll -Force
    Check "untracked dependency DLL content change" $false
    Check "unchanged after DLL change" $true
    (Get-Content Fixture.csproj -Raw).Replace("<DefineConstants>FIRST</DefineConstants>","<DefineConstants>SECOND</DefineConstants>") |
        Set-Content Fixture.csproj -Encoding ASCII
    Commit-Source "Change preprocessor symbols"
    Check "preprocessor change" $false
    (Get-Content Fixture.csproj -Raw).Replace("<TargetFramework>net9.0</TargetFramework>","<TargetFramework>net9.0</TargetFramework><Optimize>true</Optimize>") |
        Set-Content Fixture.csproj -Encoding ASCII
    Commit-Source "Change compiler options"
    Check "compiler option change" $false
    Remove-Item (Get-ChildItem analysis-out/types -Filter *.json | Select-Object -First 1).FullName
    Check "missing shard" $false
    Add-Content (Get-ChildItem analysis-out/types -Filter *.json | Select-Object -First 1).FullName "corrupted"
    Check "corrupt shard" $false
    Add-Content analysis-out/index.json "corrupted"
    Check "corrupt manifest" $false
    Native git @("add","analysis-out/index.json","analysis-out/types")
    Native git @("commit","-m","Index only")
    Check "index-only commit" $true
    $passed = $true
}
catch {
    $failure = $_.ToString()
    throw
}
finally {
    Pop-Location
    $env:STARANALYZER_CSHARP_CACHE = $previous
    New-Item -ItemType Directory -Force -Path (Split-Path $Report -Parent) | Out-Null
    [ordered]@{ Passed = $passed; Failure = $failure; Count = $cases.Count; Cases = $cases.ToArray() } |
        ConvertTo-Json -Depth 20 | Set-Content $Report -Encoding UTF8
    Remove-Item $temp -Recurse -Force
    Write-Host "Report: $Report"
}
