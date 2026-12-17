[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$ReleaseRoot = "",
    [string]$PythonPath = "",
    [string]$DshRuntimeRoot = "",
    [string]$VcRuntimeDir = "",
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

function Resolve-WslRepositoryPath {
    <#
    The repository's WSL coordinates, or $null when it is not on the WSL filesystem.

    The Go side of this product is built with the Go in WSL (`desktop/README.md`,
    `desktop/scripts/smoke-windows.ps1`): the Windows host has no Go toolchain, and
    cross-compiling from WSL is the measured path. A checkout on a Windows drive
    is reachable from WSL too, but only through a second mapping; refusing it is
    better than guessing a path that silently builds the wrong tree.
    #>
    $match = [regex]::Match($repoRoot, '^\\\\wsl(?:\.localhost|\$)\\(?<distro>[^\\]+)(?<rest>\\.*)$')
    if (-not $match.Success) {
        return $null
    }
    return @{
        Distro = $match.Groups['distro'].Value
        Rest = $match.Groups['rest'].Value
    }
}

function Invoke-DesktopBuild {
    <#
    Build desktop/build/zhifan-desktop-release.exe and put it at $Destination.

    Two toolchain paths, in this order:

      1. a native `go` on this host, which is what a release engineer with Go
         installed uses;
      2. otherwise the Go in WSL, from a repository that lives on the WSL
         filesystem, which is how this machine builds it (same command as
         `desktop/scripts/smoke-windows.ps1`: GOOS=windows GOARCH=amd64
         CGO_ENABLED=0, `-trimpath` so the binary carries no local paths).

    No `e2e` tag: the automation plugin must not be in a package a user receives.
    #>
    param(
        [string]$DesktopDir,
        [string]$Destination
    )

    $nativeGo = Get-Command go -ErrorAction SilentlyContinue
    if ($null -ne $nativeGo) {
        Write-Host "Go toolchain: $($nativeGo.Source)"
        $saved = @{
            GOOS = $env:GOOS
            GOARCH = $env:GOARCH
            CGO_ENABLED = $env:CGO_ENABLED
        }
        Push-Location $DesktopDir
        try {
            $env:GOOS = 'windows'
            $env:GOARCH = 'amd64'
            $env:CGO_ENABLED = '0'
            & go build -trimpath -o $Destination .
            if ($LASTEXITCODE -ne 0) {
                throw "go build failed (exit $LASTEXITCODE)"
            }
        }
        finally {
            Pop-Location
            foreach ($name in $saved.Keys) {
                if ($null -eq $saved[$name]) {
                    Remove-Item "Env:$name" -ErrorAction SilentlyContinue
                }
                else {
                    Set-Item "Env:$name" $saved[$name]
                }
            }
        }
        return
    }

    $wsl = Resolve-WslRepositoryPath
    if ($null -eq $wsl) {
        throw "No Go toolchain: install Go on Windows, or run this script from the checkout's WSL path (\\\\wsl.localhost\\<distro>\\...) so the build can use the Go in WSL."
    }
    $wslDesktop = $wsl.Rest.Replace('\', '/') + '/desktop'
    $wslScript = "set -euo pipefail`ncd '$wslDesktop'`nmkdir -p build`ngo version`nGOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -o build/zhifan-desktop-release.exe .`n"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($wslScript))
    $savedPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & wsl.exe -d $wsl.Distro -- bash -lc "echo $encoded | base64 -d | bash" 2>&1 | Out-String
        $wslExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $savedPreference
    }
    if ($wslExitCode -ne 0) {
        throw "the WSL Go build failed (exit $wslExitCode)`n$output"
    }
    $goVersion = ($output -split "`n" | Select-Object -First 1).Trim()
    Write-Host "Go toolchain: $goVersion (WSL distro $($wsl.Distro))"

    $built = Join-Path $repoRoot "desktop\build\zhifan-desktop-release.exe"
    Assert-PathExists -Path $built -Message "the WSL build produced no executable at $built"
    $builtFullPath = [System.IO.Path]::GetFullPath($built)
    $destinationFullPath = [System.IO.Path]::GetFullPath($Destination)
    if (-not [string]::Equals($builtFullPath, $destinationFullPath, [System.StringComparison]::OrdinalIgnoreCase)) {
        Copy-Item -LiteralPath $built -Destination $Destination -Force
    }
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

$repoRoot = (Get-Item -LiteralPath (Join-Path $PSScriptRoot "..")).FullName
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
$desktopDir = Join-Path $repoRoot "desktop"
$releaseDir = $ReleaseRoot
$stagingDir = Join-Path $releaseDir $artifactName
$zipPath = Join-Path $releaseDir "$artifactName.zip"
$shaPath = Join-Path $releaseDir "$artifactName.zip.sha256"
# One path, built by `Invoke-DesktopBuild` and checked for freshness after the build.
# It sits in the Go module's own `build/` (gitignored) so a rebuild replaces it and
# nothing packages whatever a previous run left behind.
$releaseExe = Join-Path $desktopDir "build\zhifan-desktop-release.exe"
$frontendDist = Join-Path $frontendDir "dist"
$stagingBackend = Join-Path $stagingDir "backend"
$stagingPortablePython = Join-Path $stagingBackend ".portable-python"
$stagingData = Join-Path $stagingDir "data"
# The Go host serves the built frontend from disk in release mode, so the staged
# package carries it next to the executable (`desktop/config.go`: `dist` beside
# the binary is one of the locations it accepts).
$stagingDist = Join-Path $stagingDir "dist"
$builderScript = Join-Path $repoRoot "scripts\portable_python_runtime.py"

Assert-PathExists -Path $frontendDir -Message "frontend directory not found: $frontendDir"
Assert-PathExists -Path $backendDir -Message "backend directory not found: $backendDir"
Assert-PathExists -Path $desktopDir -Message "desktop module not found: $desktopDir"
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
    Remove-IfExists -Path (Join-Path $frontendDir "dist")
    $wslBuild = Resolve-WslRepositoryPath
    if ($null -ne $wslBuild) {
        $wslFrontend = $wslBuild.Rest.Replace('\', '/') + '/frontend'
        $savedPreference = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $output = & wsl.exe -d $wslBuild.Distro -- bash -lc "cd '$wslFrontend' && npm run build" 2>&1 | Out-String
            $wslExitCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $savedPreference
        }
        if ($wslExitCode -ne 0) {
            throw "the WSL frontend build failed (exit $wslExitCode)`n$output"
        }
        Write-Host "Frontend build: WSL distro $($wslBuild.Distro)"
    }
    else {
        Push-Location $frontendDir
        try {
            npm run build
            if ($LASTEXITCODE -ne 0) {
                throw "npm run build failed (exit $LASTEXITCODE)"
            }
        }
        finally {
            Pop-Location
        }
    }

    Write-Step "Building the desktop executable (Go)"
    Invoke-DesktopBuild -DesktopDir $desktopDir -Destination $releaseExe
}

if (-not $SkipBuild) {
    # A stale executable here means the build was skipped and the package would
    # ship old code.
    $builtExe = Get-Item -LiteralPath $releaseExe -ErrorAction SilentlyContinue
    if ($null -eq $builtExe) {
        throw "the build produced no executable at $releaseExe"
    }
    if ($builtExe.LastWriteTime -lt $buildStartedAt.AddSeconds(-5)) {
        throw "the executable is older than this build: $releaseExe was last written $($builtExe.LastWriteTime), build started $buildStartedAt"
    }
}

Assert-PathExists -Path $releaseExe -Message "desktop executable not found: $releaseExe"
Assert-PathExists -Path (Join-Path $frontendDist "index.html") -Message "built frontend not found: $frontendDist\index.html (run without -SkipBuild, or `npm run build` in frontend/)"

Write-Step "Copying runtime files"
Copy-Item -LiteralPath $releaseExe -Destination (Join-Path $stagingDir "zhifan-desktop.exe")
Copy-Item -LiteralPath $versionManifestPath -Destination (Join-Path $stagingDir "VERSION.json")
# `-IncludeBuiltFiles` because the source *is* the build output: the default
# exclusion list drops every `dist` directory.
Invoke-Robocopy -Source $frontendDist -Destination $stagingDist -IncludeBuiltFiles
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

$runtimeBuilderArgs = @(
    "--base-python-dir", $basePythonDir,
    "--source-site-packages-dir", $sourceSitePackagesDir,
    "--destination-dir", $stagingPortablePython
)
if (-not [string]::IsNullOrWhiteSpace($VcRuntimeDir)) {
    Assert-PathExists -Path $VcRuntimeDir -Message "VC runtime directory not found: $VcRuntimeDir"
    $runtimeBuilderArgs += @("--vc-runtime-dir", $VcRuntimeDir)
}
& $PythonPath $builderScript @runtimeBuilderArgs
if ($LASTEXITCODE -ne 0) {
    throw "portable python runtime build failed"
}

Write-Step "Precompiling backend bytecode"
$stagedApp = Join-Path $stagingBackend "app"
$stagedPython = Join-Path $stagingPortablePython "python.exe"
Assert-PathExists -Path $stagedApp -Message "portable backend app is missing before precompilation"
Assert-PathExists -Path $stagedPython -Message "portable python runtime is missing before precompilation"
# ZIP timestamps have two-second precision and are interpreted in local time on
# extraction. Checked hashes let the shipped interpreter validate source content.
$pycBefore = @(Get-ChildItem -LiteralPath $stagedApp -Recurse -File -Filter "*.pyc" -ErrorAction SilentlyContinue).Count
$compileStarted = Get-Date
Push-Location $stagingBackend
try {
    & $stagedPython -I -B -m compileall -q --invalidation-mode checked-hash $stagedApp
    if ($LASTEXITCODE -ne 0) {
        throw "portable bytecode precompilation failed (python -m compileall)"
    }
    $precompileStartup = Join-Path $repoRoot "scripts\precompile_portable_startup.py"
    & $stagedPython -I -B $precompileStartup $stagingBackend
    if ($LASTEXITCODE -ne 0) {
        throw "portable Python startup dependency precompilation failed"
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
& $PythonPath $builderScript --check-vc-runtime $stagingPortablePython
if ($LASTEXITCODE -ne 0) {
    throw "portable python runtime is missing required VC++ runtime DLLs"
}
Assert-PathExists -Path (Join-Path $stagingDir "VERSION.json") -Message "portable VERSION.json is missing"
Assert-PathExists -Path (Join-Path $stagingDir "zhifan-desktop.exe") -Message "portable desktop executable is missing"
# The Go host serves its frontend from disk (`dist` beside the binary) instead of
# embedding it in the executable, so a missing `dist` is a window that never paints.
Assert-PathExists -Path (Join-Path $stagingDist "index.html") -Message "portable frontend dist\index.html is missing"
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
