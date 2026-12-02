[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$ReleaseRoot = "",
    [string]$PythonPath = "",
    [string]$DshRuntimeRoot = "",
    [switch]$SkipBuild,
    [switch]$Release
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

if ($Release -and [string]::IsNullOrWhiteSpace($DshRuntimeRoot)) {
    throw "Release builds require the locked Windows DSH payload via -DshRuntimeRoot."
}

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message"
}

function Assert-PathExists {
    param(
        [string]$Path,
        [string]$Message
    )

    if (-not (Test-Path -LiteralPath $Path)) {
        throw $Message
    }
}

function Get-GitOutput {
    param([string[]]$Arguments)

    $output = & git -C $repoRoot @Arguments 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "git $($Arguments -join ' ') failed: $($output -join [Environment]::NewLine)"
    }
    return @($output | ForEach-Object { $_.ToString() })
}

function Get-RequiredGitOutput {
    param(
        [string[]]$Arguments,
        [string]$Description
    )

    $output = @(Get-GitOutput -Arguments $Arguments)
    if ($output.Count -ne 1 -or [string]::IsNullOrWhiteSpace($output[0])) {
        throw "$Description returned unexpected output: $($output -join [Environment]::NewLine)"
    }
    return $output[0].Trim()
}

function Assert-GitDiffEmpty {
    param(
        [string[]]$Arguments,
        [string]$Message
    )

    $originalErrorActionPreference = $ErrorActionPreference
    try {
        # Windows PowerShell 5.1 promotes native stderr to NativeCommandError
        # under Stop. Git can emit harmless EOL warnings on stderr with exit 0,
        # so capture the complete native result before applying fail-closed logic.
        $ErrorActionPreference = "Continue"
        $output = & git -C $repoRoot @Arguments 2>&1
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $originalErrorActionPreference
    }
    $lines = @($output | ForEach-Object { $_.ToString() })
    if ($exitCode -eq 0) {
        return
    }

    $details = $lines -join [Environment]::NewLine
    if ([string]::IsNullOrWhiteSpace($details)) {
        $details = "git returned no diff output."
    }
    if ($exitCode -eq 1) {
        throw "$Message`n$details"
    }
    throw "$Message could not be determined (git exit $exitCode).`n$details"
}

function Resolve-RustHostTarget {
    $rustcOutput = & rustc -vV 2>&1
    $rustcExitCode = $LASTEXITCODE
    $rustcLines = @($rustcOutput | ForEach-Object { $_.ToString() })
    if ($rustcExitCode -ne 0) {
        throw "rustc -vV failed (exit $rustcExitCode): $($rustcLines -join [Environment]::NewLine)"
    }

    $hostLines = @($rustcLines | Where-Object { $_ -match '^\s*host\s*:' })
    if ($hostLines.Count -ne 1) {
        throw "rustc -vV must contain exactly one host line; found $($hostLines.Count)."
    }

    $hostMatch = [regex]::Match($hostLines[0], '^\s*host\s*:\s*(?<target>\S+)\s*$')
    if (-not $hostMatch.Success) {
        throw "rustc -vV host line is malformed: $($hostLines[0])"
    }
    $targetTriple = $hostMatch.Groups["target"].Value
    $allowedTargets = @(
        "x86_64-pc-windows-msvc",
        "x86_64-pc-windows-gnu"
    )
    if ($allowedTargets -cnotcontains $targetTriple) {
        throw "Unsupported Rust host target '$targetTriple'. Expected exactly x86_64-pc-windows-msvc or x86_64-pc-windows-gnu."
    }
    return $targetTriple
}

function Restore-CargoTomlWorktreeIfSafe {
    param(
        [string]$RelativePath,
        [string]$ExpectedHeadBlob,
        [string]$ExpectedIndexBlob
    )

    $currentHeadBlob = Get-RequiredGitOutput `
        -Arguments @("rev-parse", "--verify", "HEAD:$RelativePath") `
        -Description "HEAD blob for $RelativePath"
    if ($currentHeadBlob -cne $ExpectedHeadBlob) {
        throw "$RelativePath HEAD changed during the Tauri build; leaving the worktree copy untouched."
    }

    $currentIndexBlob = Get-RequiredGitOutput `
        -Arguments @("rev-parse", "--verify", ":$RelativePath") `
        -Description "index blob for $RelativePath"
    if ($currentIndexBlob -cne $ExpectedIndexBlob) {
        throw "$RelativePath index changed during the Tauri build; leaving the worktree copy untouched."
    }
    if ($currentIndexBlob -cne $ExpectedHeadBlob) {
        throw "$RelativePath has a staged/index change; leaving the worktree copy untouched."
    }
    Assert-GitDiffEmpty `
        -Arguments @("diff", "--cached", "--quiet", "--", $RelativePath) `
        -Message "$RelativePath staged/index diff is not empty; leaving the worktree copy untouched."

    $filteredWorktreeBlob = Get-RequiredGitOutput `
        -Arguments @("hash-object", "--path=$RelativePath", "--", $RelativePath) `
        -Description "Git-filtered worktree blob for $RelativePath"
    if ($filteredWorktreeBlob -cne $ExpectedHeadBlob) {
        throw "$RelativePath has a true content change after the Tauri build; leaving the worktree copy untouched."
    }
    Assert-GitDiffEmpty `
        -Arguments @("diff", "--no-ext-diff", "--ignore-space-at-eol", "--exit-code", "--", $RelativePath) `
        -Message "$RelativePath semantic diff is not empty; leaving the worktree copy untouched."

    $restoreOutput = & git -C $repoRoot restore --worktree --source=HEAD -- $RelativePath 2>&1
    $restoreExitCode = $LASTEXITCODE
    if ($restoreExitCode -ne 0) {
        $restoreDetails = @($restoreOutput | ForEach-Object { $_.ToString() }) -join [Environment]::NewLine
        throw "Failed to restore only the $RelativePath worktree copy (git exit $restoreExitCode): $restoreDetails"
    }

    $restoredFilteredBlob = Get-RequiredGitOutput `
        -Arguments @("hash-object", "--path=$RelativePath", "--", $RelativePath) `
        -Description "restored Git-filtered worktree blob for $RelativePath"
    if ($restoredFilteredBlob -cne $ExpectedHeadBlob) {
        throw "$RelativePath worktree restore did not reproduce the HEAD blob."
    }
    Assert-GitDiffEmpty `
        -Arguments @("diff", "--no-ext-diff", "--ignore-space-at-eol", "--exit-code", "--", $RelativePath) `
        -Message "$RelativePath still has a semantic diff after the worktree-only restore."
}

function Get-RequiredManifestString {
    param(
        [object]$Manifest,
        [string]$Field
    )

    $property = $Manifest.PSObject.Properties[$Field]
    if ($null -eq $property -or $property.Value -isnot [string] -or [string]::IsNullOrWhiteSpace($property.Value)) {
        throw "VERSION.json field '$Field' must be a non-empty string."
    }
    return $property.Value
}

function Remove-IfExists {
    param([string]$Path)

    if (Test-Path -LiteralPath $Path) {
        Remove-Item -LiteralPath $Path -Recurse -Force
    }
}

function Ensure-Directory {
    param([string]$Path)

    New-Item -ItemType Directory -Force -Path $Path | Out-Null
}

function Assert-NoProcessesUnderPath {
    param([string]$Path)

    $normalized = [System.IO.Path]::GetFullPath($Path)
    $matches = Get-CimInstance Win32_Process | Where-Object {
        ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($normalized, [System.StringComparison]::OrdinalIgnoreCase)) -or
        ($_.CommandLine -and $_.CommandLine.IndexOf($normalized, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)
    }

    if ($matches) {
        $summary = $matches |
            Select-Object ProcessId, Name, ExecutablePath |
            ForEach-Object { "{0}:{1}:{2}" -f $_.ProcessId, $_.Name, $_.ExecutablePath }
        throw "portable staging is running from $normalized. Stop these processes before packaging: $($summary -join '; ')"
    }
}

function Invoke-Robocopy {
    param(
        [string]$Source,
        [string]$Destination,
        [string[]]$ExtraArgs = @(),
        [switch]$IncludeBuiltFiles
    )

    Ensure-Directory -Path $Destination
    $excludedDirectories = @("__pycache__", ".pytest_cache", ".git", ".mypy_cache", ".ruff_cache")
    if (!$IncludeBuiltFiles) {
        $excludedDirectories += @("node_modules", "target", "dist")
    }
    $argList = @(
        $Source,
        $Destination,
        "/E",
        "/R:2",
        "/W:1",
        "/NFL",
        "/NDL",
        "/NJH",
        "/NJS",
        "/NP",
        "/XD"
    ) + $excludedDirectories + @(
        "/XF",
        "*.pyc",
        "*.pyo",
        ".env",
        ".env.*",
        "*.log",
        "*.sqlite3",
        "*.sqlite3-*"
    ) + $ExtraArgs

    & robocopy @argList | Out-Host
    $exitCode = $LASTEXITCODE
    if ($exitCode -ge 8) {
        throw "robocopy failed for $Source -> $Destination (exit $exitCode)"
    }
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$versionManifestPath = Join-Path $repoRoot "VERSION.json"
Assert-PathExists -Path $versionManifestPath -Message "VERSION.json not found: $versionManifestPath"
try {
    $versionManifest = Get-Content $versionManifestPath -Raw | ConvertFrom-Json
}
catch {
    throw "VERSION.json is invalid: $($_.Exception.Message)"
}
$schemaVersionProperty = $versionManifest.PSObject.Properties["schemaVersion"]
if ($null -eq $schemaVersionProperty -or $schemaVersionProperty.Value -ne 1) {
    throw "VERSION.json schemaVersion must be 1."
}
$machineVersion = Get-RequiredManifestString -Manifest $versionManifest -Field "version"
$channel = Get-RequiredManifestString -Manifest $versionManifest -Field "channel"
$displayVersion = Get-RequiredManifestString -Manifest $versionManifest -Field "displayVersion"

if ($PSBoundParameters.ContainsKey("Version") -and $Version -cne $displayVersion) {
    throw "Version argument mismatch.`nExpected: $displayVersion`nReceived: $Version"
}
$Version = $displayVersion

$headCommit = @(Get-GitOutput -Arguments @("rev-parse", "--verify", "HEAD^{commit}"))[0].Trim()
$shortCommit = @(Get-GitOutput -Arguments @("rev-parse", "--short=7", "HEAD"))[0].Trim()
$worktreeStatus = @(Get-GitOutput -Arguments @("status", "--porcelain"))
if ($worktreeStatus.Count -gt 0) {
    throw "Portable build refused: working tree is not clean."
}

if ($Release) {
    $branchOutput = & git -C $repoRoot symbolic-ref --quiet --short HEAD 2>&1
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace(($branchOutput -join ""))) {
        throw "Release build refused:`nHEAD is detached or the current branch cannot be resolved."
    }

    $tagsAtHead = @(Get-GitOutput -Arguments @("tag", "--points-at", "HEAD"))
    if ($tagsAtHead.Count -ne 1 -or $tagsAtHead[0].Trim() -cne $displayVersion) {
        $existingTagCommit = & git -C $repoRoot rev-parse --verify "$displayVersion^{commit}" 2>$null
        if ($LASTEXITCODE -eq 0) {
            $existingTagCommit = $existingTagCommit.Trim()
            $existingTagShort = $existingTagCommit.Substring(0, [Math]::Min(7, $existingTagCommit.Length))
            throw "Release build refused:`nHEAD is not tagged with $displayVersion.`nExisting tag $displayVersion points to $existingTagShort.`nCurrent HEAD is $shortCommit."
        }
        throw "Release build refused:`nHEAD is not tagged with $displayVersion.`nCurrent HEAD is $shortCommit."
    }

    $tagCommit = @(Get-GitOutput -Arguments @("rev-parse", "$displayVersion^{commit}"))[0].Trim()
    if ($tagCommit -cne $headCommit) {
        throw "Release build refused:`nTag $displayVersion does not point to current HEAD $shortCommit."
    }
    $buildMode = "release"
    $artifactName = "zhifan-$displayVersion-windows-x64-portable"
}
else {
    $buildMode = "candidate"
    $artifactName = "zhifan-$displayVersion-candidate-$shortCommit-windows-x64-portable"
}

Write-Host "Build mode: $buildMode"
if (-not $Release) {
    Write-Host "This artifact is not a public release."
}

Write-Step "Resolving Rust host target"
$targetTriple = Resolve-RustHostTarget
$requiresStandaloneWebViewLoader = $targetTriple -ceq "x86_64-pc-windows-gnu"
Write-Host "Rust host target: $targetTriple"
if ($requiresStandaloneWebViewLoader) {
    Write-Host "GNU target requires the target-output WebView2Loader.dll."
}
else {
    Write-Host "MSVC target uses the statically linked WebView2Loader; no standalone loader DLL is required."
}

if ([string]::IsNullOrWhiteSpace($PythonPath)) {
    $PythonPath = Join-Path $repoRoot "backend\.venv\Scripts\python.exe"
}
Assert-PathExists -Path $PythonPath -Message "backend build Python missing: $PythonPath"
Write-Step "Checking version consistency"
& $PythonPath (Join-Path $repoRoot "scripts\check_version_consistency.py")
if ($LASTEXITCODE -ne 0) {
    throw "Version consistency check failed."
}

$defaultReleaseRoot = Join-Path (Split-Path $repoRoot -Parent) "zhifan-release"
if ([string]::IsNullOrWhiteSpace($ReleaseRoot)) {
    $ReleaseRoot = $defaultReleaseRoot
}
$frontendDir = Join-Path $repoRoot "frontend"
$backendDir = Join-Path $repoRoot "backend"
$releaseDir = $ReleaseRoot
$stagingDir = Join-Path $releaseDir $artifactName
$zipPath = Join-Path $releaseDir "$artifactName.zip"
$shaPath = Join-Path $releaseDir "$artifactName.zip.sha256"
# ``cargo`` decides where artifacts go: an explicit ``CARGO_TARGET_DIR``
# (a user environment variable) or ``[build] target-dir`` relocates everything,
# so a hard-coded ``src-tauri\target`` silently packages whatever the *previous*
# build left there. Ask cargo for the real path; the check after the build
# refuses a stale executable.
Write-Step "Resolving cargo target directory"
$cargoMetadataText = (& cargo metadata --no-deps --format-version 1 --manifest-path (Join-Path $frontendDir "src-tauri\Cargo.toml") | Out-String)
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($cargoMetadataText)) {
    throw "cargo metadata failed; cannot resolve the cargo target directory"
}
# Read the one field with a regex instead of ``ConvertFrom-Json``: cargo writes
# UTF-8, Windows PowerShell 7 decodes native output with the console code page,
# and a crate description in Chinese (this one has one) then corrupts the JSON.
# ``target_directory`` is a path, so the match is lossless even when other
# strings in the same document arrive mangled.
if ($cargoMetadataText -notmatch '"target_directory"\s*:\s*"((?:[^"\\]|\\.)*)"') {
    throw "cargo metadata returned no target_directory"
}
$cargoTargetDirectory = $Matches[1].Replace('\\', '\')
if ([string]::IsNullOrWhiteSpace($cargoTargetDirectory)) {
    throw "cargo metadata returned an empty target_directory"
}
Write-Host "cargo target directory: $cargoTargetDirectory"
$targetReleaseDir = Join-Path $cargoTargetDirectory "$targetTriple\release"
$releaseExe = Join-Path $targetReleaseDir "zhifan-desktop.exe"
$webViewDll = Join-Path $targetReleaseDir "WebView2Loader.dll"
$stagingBackend = Join-Path $stagingDir "backend"
$stagingPortablePython = Join-Path $stagingBackend ".portable-python"
$stagingData = Join-Path $stagingDir "data"
$builderScript = Join-Path $repoRoot "scripts\portable_python_runtime.py"
$cargoTomlRelativePath = "frontend/src-tauri/Cargo.toml"
$cargoTomlHeadBlob = Get-RequiredGitOutput `
    -Arguments @("rev-parse", "--verify", "HEAD:$cargoTomlRelativePath") `
    -Description "HEAD blob for $cargoTomlRelativePath before the Tauri build"
$cargoTomlIndexBlobBeforeBuild = Get-RequiredGitOutput `
    -Arguments @("rev-parse", "--verify", ":$cargoTomlRelativePath") `
    -Description "index blob for $cargoTomlRelativePath before the Tauri build"
if ($cargoTomlIndexBlobBeforeBuild -cne $cargoTomlHeadBlob) {
    throw "$cargoTomlRelativePath index does not match HEAD before the Tauri build."
}
Assert-GitDiffEmpty `
    -Arguments @("diff", "--cached", "--quiet", "--", $cargoTomlRelativePath) `
    -Message "$cargoTomlRelativePath has a staged/index diff before the Tauri build."

Assert-PathExists -Path $frontendDir -Message "frontend directory not found: $frontendDir"
Assert-PathExists -Path $backendDir -Message "backend directory not found: $backendDir"
Assert-PathExists -Path $builderScript -Message "portable python runtime builder missing: $builderScript"

Write-Step "Preparing release directory"
Ensure-Directory -Path $releaseDir
Assert-NoProcessesUnderPath -Path $stagingDir
Remove-IfExists -Path $stagingDir
Remove-IfExists -Path $zipPath
Remove-IfExists -Path $shaPath
Ensure-Directory -Path $stagingDir

$buildStartedAt = $null
if (-not $SkipBuild) {
    $buildStartedAt = Get-Date
    Write-Step "Building frontend assets"
    Push-Location $frontendDir
    try {
        Remove-IfExists -Path (Join-Path $frontendDir "dist")
        npm run build
        if ($LASTEXITCODE -ne 0) {
            throw "npm run build failed"
        }

        Write-Step "Building Tauri desktop executable"
        $cargoHome = if ([string]::IsNullOrWhiteSpace($env:CARGO_HOME)) {
            Join-Path $HOME ".cargo"
        }
        else {
            $env:CARGO_HOME
        }
        $originalRustFlags = $env:RUSTFLAGS
        $pathRemapFlags = "--remap-path-prefix=$repoRoot=/source --remap-path-prefix=$cargoHome=/cargo"
        $env:RUSTFLAGS = "$originalRustFlags $pathRemapFlags".Trim()
        try {
            try {
                npx tauri build --no-bundle --target $targetTriple
                if ($LASTEXITCODE -ne 0) {
                    throw "npx tauri build --no-bundle --target $targetTriple failed"
                }
            }
            finally {
                Restore-CargoTomlWorktreeIfSafe `
                    -RelativePath $cargoTomlRelativePath `
                    -ExpectedHeadBlob $cargoTomlHeadBlob `
                    -ExpectedIndexBlob $cargoTomlIndexBlobBeforeBuild
            }
        }
        finally {
            if ($null -eq $originalRustFlags) {
                Remove-Item Env:RUSTFLAGS -ErrorAction SilentlyContinue
            }
            else {
                $env:RUSTFLAGS = $originalRustFlags
            }
        }
    }
    finally {
        Pop-Location
    }
}

if (-not $SkipBuild) {
    # A stale executable here means the build wrote somewhere else (a relocated
    # cargo target dir, a skipped step) and the package would ship old code.
    $builtExe = Get-Item -LiteralPath $releaseExe -ErrorAction SilentlyContinue
    if ($null -eq $builtExe) {
        throw "the build produced no executable at $releaseExe"
    }
    if ($builtExe.LastWriteTime -lt $buildStartedAt.AddSeconds(-5)) {
        throw "the executable is older than this build: $releaseExe was last written $($builtExe.LastWriteTime), build started $buildStartedAt"
    }
}

Assert-PathExists -Path $releaseExe -Message "desktop executable not found: $releaseExe"
if ($requiresStandaloneWebViewLoader) {
    Assert-PathExists -Path $webViewDll -Message "WebView2Loader.dll not found: $webViewDll"
}

Write-Step "Copying runtime files"
Copy-Item -LiteralPath $releaseExe -Destination (Join-Path $stagingDir "zhifan-desktop.exe")
if ($requiresStandaloneWebViewLoader) {
    Copy-Item -LiteralPath $webViewDll -Destination (Join-Path $stagingDir "WebView2Loader.dll")
}
Copy-Item -LiteralPath $versionManifestPath -Destination (Join-Path $stagingDir "VERSION.json")
Invoke-Robocopy -Source $backendDir -Destination $stagingBackend -ExtraArgs @(
    "/XD",
    ".venv",
    ".portable-python",
    "tests",
    "scripts",
    "/XF",
    "README.md",
    "pyproject.toml"
)

if (![string]::IsNullOrWhiteSpace($DshRuntimeRoot)) {
    Write-Step "Copying locked Windows DSH runtime"
    $dshSource = (Resolve-Path -LiteralPath $DshRuntimeRoot).Path
    $nodeExe = Join-Path $dshSource "node.exe"
    Assert-PathExists -Path $nodeExe -Message "packaged Node executable is missing"
    Assert-PathExists -Path (Join-Path $dshSource "NODE-LICENSE.txt") -Message "packaged Node license is missing"
    Assert-PathExists -Path (Join-Path $dshSource "package-lock.json") -Message "DSH runtime package lock is missing"
    $nodeHash = (Get-FileHash -LiteralPath $nodeExe -Algorithm SHA256).Hash
    if ($nodeHash -ne "58e74bf02fc5bbacc41dcb8bef089961cd5bddd37830b87784e4fc624d145d1f") {
        throw "Windows DSH runtime requires the locked Node v24.14.1 x64 executable."
    }
    $dshPackage = Join-Path $dshSource "node_modules\@deepseek-ai\dsh"
    Assert-PathExists -Path (Join-Path $dshPackage "lib\bin.js") -Message "packaged DSH CLI entry is missing"
    $dshVersion = (Get-Content -LiteralPath (Join-Path $dshPackage "package.json") -Raw | ConvertFrom-Json).version
    if ($dshVersion -cne "0.2.1-rc.5") {
        throw "Windows DSH runtime must use DSH 0.2.1-rc.5."
    }
    $stagingDsh = Join-Path $stagingDir "runtime\dsh"
    Invoke-Robocopy -Source $dshSource -Destination $stagingDsh -IncludeBuiltFiles -ExtraArgs @(
        "/XJ", "/XD", ".bin", ".logs", "/XF", ".npmrc"
    )
    Assert-PathExists -Path (Join-Path $stagingDsh "node_modules\@deepseek-ai\dsh\lib\bin.js") `
        -Message "portable package is missing the staged DSH CLI"
}

Write-Step "Building portable Python runtime"
$basePythonDir = & $PythonPath -c "import sys; print(sys.base_prefix)"
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($basePythonDir)) {
    throw "failed to resolve base Python runtime from $PythonPath"
}
$basePythonDir = $basePythonDir.Trim()
$pythonPrefix = & $PythonPath -c "import sys; print(sys.prefix)"
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($pythonPrefix)) {
    throw "failed to resolve Python prefix from $PythonPath"
}
$sourceSitePackagesDir = Join-Path $pythonPrefix.Trim() "Lib\site-packages"
Assert-PathExists -Path $sourceSitePackagesDir -Message "site-packages directory not found: $sourceSitePackagesDir"

& $PythonPath $builderScript `
    --base-python-dir $basePythonDir `
    --source-site-packages-dir $sourceSitePackagesDir `
    --destination-dir $stagingPortablePython
if ($LASTEXITCODE -ne 0) {
    throw "portable python runtime build failed"
}

Write-Step "Precompiling backend bytecode"
$stagedApp = Join-Path $stagingBackend "app"
$stagedPython = Join-Path $stagingPortablePython "python.exe"
Assert-PathExists -Path $stagedApp -Message "portable backend app is missing before precompilation"
Assert-PathExists -Path $stagedPython -Message "portable python runtime is missing before precompilation"
# ``__pycache__`` copied out of the build tree was written by another interpreter
# (a developer venv, often another OS), so the packaged interpreter rejects it and
# recompiles on the first import either way. Drop it and compile with the
# interpreter that ships: the package then starts without writing bytecode.
Get-ChildItem -LiteralPath $stagedApp -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force
$pycBefore = @(Get-ChildItem -LiteralPath $stagedApp -Recurse -File -Filter "*.pyc" -ErrorAction SilentlyContinue).Count
$compileStarted = Get-Date
Push-Location $stagingBackend
try {
    & $stagedPython -m compileall -q (Join-Path $stagingBackend "app")
    if ($LASTEXITCODE -ne 0) {
        throw "portable bytecode precompilation failed (python -m compileall -q app)"
    }
}
finally {
    Pop-Location
}
$compileMilliseconds = ((Get-Date) - $compileStarted).TotalMilliseconds
$pycAfter = @(Get-ChildItem -LiteralPath $stagedApp -Recurse -File -Filter "*.pyc" -ErrorAction SilentlyContinue).Count
$stagedPyFiles = @(Get-ChildItem -LiteralPath $stagedApp -Recurse -File -Filter "*.py").Count
if ($pycAfter -le $pycBefore) {
    throw "portable bytecode precompilation produced no new bytecode (before=$pycBefore after=$pycAfter)"
}
if ($pycAfter -lt $stagedPyFiles) {
    throw "portable bytecode precompilation is incomplete (py=$stagedPyFiles pyc=$pycAfter)"
}
Write-Host ("precompiled {0} .pyc for {1} .py in {2:N0} ms" -f $pycAfter, $stagedPyFiles, $compileMilliseconds)

Write-Step "Creating clean data directories"
Ensure-Directory -Path $stagingData
Ensure-Directory -Path (Join-Path $stagingData "documents")
Ensure-Directory -Path (Join-Path $stagingData "index")
Ensure-Directory -Path (Join-Path $stagingData "wrong_questions")

Write-Step "Validating staged portable layout"
Assert-PathExists -Path (Join-Path $stagingBackend "app\main.py") -Message "portable backend app is missing"
Assert-PathExists -Path (Join-Path $stagingPortablePython "python.exe") -Message "portable python runtime is missing"
Assert-PathExists -Path (Join-Path $stagingDir "VERSION.json") -Message "portable VERSION.json is missing"
if (Test-Path -LiteralPath (Join-Path $stagingDir "backend\backend")) {
    throw "portable staging is polluted with nested backend\backend"
}
if (Test-Path -LiteralPath (Join-Path $stagingBackend ".venv")) {
    throw "portable staging must not include backend\\.venv"
}

$unexpectedDbFiles = Get-ChildItem -LiteralPath $stagingData -Recurse -File -Filter "*.sqlite3" -ErrorAction SilentlyContinue
if ($unexpectedDbFiles) {
    $paths = $unexpectedDbFiles.FullName -join ", "
    throw "portable staging must not include prebuilt sqlite databases: $paths"
}

$unexpectedUploadFiles = Get-ChildItem -LiteralPath (Join-Path $stagingData "documents") -Recurse -File -ErrorAction SilentlyContinue
if ($unexpectedUploadFiles) {
    $paths = $unexpectedUploadFiles.FullName -join ", "
    throw "portable staging must not include document payloads: $paths"
}

$unexpectedRuntimeLeaks = Get-ChildItem -LiteralPath $stagingDir -Recurse -Force -ErrorAction SilentlyContinue |
    Where-Object {
        $_.Name -match "^direct_url\.json$|^__editable__.*|^desktop-startup\.log$|\.sqlite3($|-)|^source\.(pdf|docx|pptx|md)$"
    }
if ($unexpectedRuntimeLeaks) {
    $paths = $unexpectedRuntimeLeaks.FullName -join ", "
    throw "portable staging still includes forbidden release files: $paths"
}

Write-Step "Creating portable zip"
Compress-Archive -LiteralPath $stagingDir -DestinationPath $zipPath -CompressionLevel Optimal

Write-Step "Writing SHA256"
$hash = Get-FileHash -LiteralPath $zipPath -Algorithm SHA256
"$($hash.Hash) *$(Split-Path -Leaf $zipPath)" | Set-Content -LiteralPath $shaPath -Encoding ascii

Write-Step "Portable package summary"
Get-Item -LiteralPath $releaseExe | Select-Object FullName, Length, LastWriteTime | Format-List
Get-Item -LiteralPath $zipPath | Select-Object FullName, Length, LastWriteTime | Format-List
Get-ChildItem -LiteralPath $stagingDir -Force | Select-Object Name, Mode, Length, LastWriteTime | Format-Table -AutoSize
Write-Host "SHA256: $($hash.Hash)"
