[CmdletBinding()]
param(
    [string]$Version = "v0.1-alpha",
    [string]$ReleaseRoot = "",
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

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
        [string[]]$ExtraArgs = @()
    )

    Ensure-Directory -Path $Destination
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
        "/XD",
        "__pycache__",
        ".pytest_cache",
        "node_modules",
        "target",
        "dist",
        ".git",
        ".mypy_cache",
        ".ruff_cache",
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
$defaultReleaseRoot = Join-Path (Split-Path $repoRoot -Parent) "zhifan-release"
if ([string]::IsNullOrWhiteSpace($ReleaseRoot)) {
    $ReleaseRoot = $defaultReleaseRoot
}
$frontendDir = Join-Path $repoRoot "frontend"
$backendDir = Join-Path $repoRoot "backend"
$releaseDir = Join-Path $ReleaseRoot $Version
$stagingDir = Join-Path $releaseDir "portable-clean"
$zipPath = Join-Path $releaseDir "zhifan-$Version-windows-x64-portable.zip"
$shaPath = Join-Path $releaseDir "zhifan-$Version-windows-x64-portable.sha256.txt"
$releaseExe = Join-Path $frontendDir "src-tauri\target\release\zhifan-desktop.exe"
$webViewDll = Join-Path $frontendDir "src-tauri\target\release\WebView2Loader.dll"
$stagingBackend = Join-Path $stagingDir "backend"
$stagingPortablePython = Join-Path $stagingBackend ".portable-python"
$stagingData = Join-Path $stagingDir "data"
$builderScript = Join-Path $repoRoot "scripts\portable_python_runtime.py"

Assert-PathExists -Path $frontendDir -Message "frontend directory not found: $frontendDir"
Assert-PathExists -Path $backendDir -Message "backend directory not found: $backendDir"
Assert-PathExists -Path (Join-Path $backendDir ".venv\Scripts\python.exe") -Message "backend virtualenv missing: $backendDir\.venv\Scripts\python.exe"
Assert-PathExists -Path $builderScript -Message "portable python runtime builder missing: $builderScript"

Write-Step "Preparing release directory"
Ensure-Directory -Path $releaseDir
Assert-NoProcessesUnderPath -Path $stagingDir
Remove-IfExists -Path $stagingDir
Remove-IfExists -Path $zipPath
Remove-IfExists -Path $shaPath
Ensure-Directory -Path $stagingDir

if (-not $SkipBuild) {
    Write-Step "Building frontend assets"
    Push-Location $frontendDir
    try {
        Remove-IfExists -Path (Join-Path $frontendDir "dist")
        npm run build
        if ($LASTEXITCODE -ne 0) {
            throw "npm run build failed"
        }

        Write-Step "Building Tauri desktop executable"
        npx tauri build --no-bundle
        if ($LASTEXITCODE -ne 0) {
            throw "npx tauri build --no-bundle failed"
        }
    }
    finally {
        Pop-Location
    }
}

Assert-PathExists -Path $releaseExe -Message "desktop executable not found: $releaseExe"
Assert-PathExists -Path $webViewDll -Message "WebView2Loader.dll not found: $webViewDll"

Write-Step "Copying runtime files"
Copy-Item -LiteralPath $releaseExe -Destination (Join-Path $stagingDir "zhifan-desktop.exe")
Copy-Item -LiteralPath $webViewDll -Destination (Join-Path $stagingDir "WebView2Loader.dll")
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

Write-Step "Building portable Python runtime"
$basePythonDir = & (Join-Path $backendDir ".venv\Scripts\python.exe") -c "import sys; print(sys.base_prefix)"
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($basePythonDir)) {
    throw "failed to resolve base Python runtime from $backendDir\.venv"
}
$basePythonDir = $basePythonDir.Trim()
$sourceSitePackagesDir = Join-Path $backendDir ".venv\Lib\site-packages"
Assert-PathExists -Path $sourceSitePackagesDir -Message "site-packages directory not found: $sourceSitePackagesDir"

& (Join-Path $backendDir ".venv\Scripts\python.exe") $builderScript `
    --base-python-dir $basePythonDir `
    --source-site-packages-dir $sourceSitePackagesDir `
    --destination-dir $stagingPortablePython
if ($LASTEXITCODE -ne 0) {
    throw "portable python runtime build failed"
}

Write-Step "Creating clean data directories"
Ensure-Directory -Path $stagingData
Ensure-Directory -Path (Join-Path $stagingData "documents")
Ensure-Directory -Path (Join-Path $stagingData "index")
Ensure-Directory -Path (Join-Path $stagingData "wrong_questions")

Write-Step "Validating staged portable layout"
Assert-PathExists -Path (Join-Path $stagingBackend "app\main.py") -Message "portable backend app is missing"
Assert-PathExists -Path (Join-Path $stagingPortablePython "python.exe") -Message "portable python runtime is missing"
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
