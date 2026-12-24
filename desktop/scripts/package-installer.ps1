<#
.SYNOPSIS
Build the Windows installer with everything the app needs to serve data.

.DESCRIPTION
`mygo build` ships the app and its icon; it does not know that this app is a shell
over a Python backend and a DSH runtime. Those payloads are staged into
`desktop/resources/`, which `mygo build` copies into the installed directory:

    <install>\backend\            the FastAPI app and its worker entry
    <install>\backend\portable-python\   an interpreter the machine need not have
    <install>\runtime\dsh\        DSH: node.exe and the CLI it runs
    <install>\VERSION.json        read by backend/app/version.py

Two facts this script exists to keep true, both found on a real machine:

1. The interpreter directory must not start with a dot. `mygo build` leaves hidden
   directories out, so `.portable-python` arrived as nothing and the installed app
   reported `backend.autostart.finished ok=false` with no interpreter at all.
2. `VERSION.json` must sit next to `backend/`. Without it `app.main` raises
   `RuntimeError: VERSION.json not found` before the worker can answer a single
   frame, and the window shows the startup gate's failure state.

Neither failure is visible to `go test`: both depend on the installed layout. The
checks at the end of this script are the only place they are cheap to catch.

.PARAMETER PortablePython
The interpreter directory a previous `scripts/package_windows_portable.ps1` built
(`<portable>\backend\.portable-python`).

.PARAMETER DshRuntime
The locked DSH payload (`node.exe`, `package-lock.json`, `node_modules\@deepseek-ai\dsh`).

.EXAMPLE
.\desktop\scripts\package-installer.ps1 `
    -PortablePython C:\build\portable\backend\.portable-python `
    -DshRuntime D:\WorkSpace\dsh-runtime
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PortablePython,
    [Parameter(Mandatory = $true)][string]$DshRuntime,
    [string]$RepoRoot = '',
    [string]$GoExe = 'go'
)

$ErrorActionPreference = 'Stop'

if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
    $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
}

function Assert-Path([string]$Path, [string]$What) {
    if (-not (Test-Path -LiteralPath $Path)) { throw "$What is missing: $Path" }
}

$resources = Join-Path $RepoRoot 'desktop\resources'
$backendSource = Join-Path $RepoRoot 'backend'
$versionManifest = Join-Path $RepoRoot 'VERSION.json'
$frontendDist = Join-Path $RepoRoot 'frontend\dist'

Assert-Path $PortablePython 'portable interpreter directory'
Assert-Path (Join-Path $PortablePython 'python.exe') 'portable python.exe'
Assert-Path $DshRuntime 'DSH runtime directory'
Assert-Path (Join-Path $DshRuntime 'node.exe') 'DSH node.exe'
Assert-Path (Join-Path $DshRuntime 'node_modules\@deepseek-ai\dsh\lib\bin.js') 'DSH CLI entry'
Assert-Path (Join-Path $backendSource 'app\ipc_worker.py') 'backend worker entry'
Assert-Path $versionManifest 'VERSION.json'
Assert-Path (Join-Path $frontendDist 'index.html') 'frontend dist (run `npm run build` in frontend first)'
$vcRuntimeChecker = Join-Path $RepoRoot 'scripts\portable_python_runtime.py'
Assert-Path $vcRuntimeChecker 'portable VC runtime layout checker'
$dshManifest = Join-Path $RepoRoot 'runtime\dsh\manifest.json'
Assert-Path $dshManifest 'DSH release manifest'
$dshChecker = Join-Path $RepoRoot 'scripts\dsh_packaging_runtime.py'
Assert-Path $dshChecker 'DSH packaging runtime checker'
$portablePythonExe = Join-Path $PortablePython 'python.exe'
& $portablePythonExe $vcRuntimeChecker --check-vc-runtime $PortablePython
if ($LASTEXITCODE -ne 0) { throw 'portable interpreter is missing required VC++ runtime DLLs' }
& $portablePythonExe $dshChecker --manifest $dshManifest --root $DshRuntime --platform win32-x64
if ($LASTEXITCODE -ne 0) { throw 'DSH runtime does not match runtime/dsh/manifest.json' }

Write-Host '==> Staging desktop\resources'
if (Test-Path -LiteralPath $resources) { Remove-Item -Recurse -Force $resources }
New-Item -ItemType Directory -Force -Path $resources | Out-Null

# backend, without the things that belong to a checkout rather than an install.
$backendTarget = Join-Path $resources 'backend'
$backendArgs = @($backendSource, $backendTarget, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP',
    '/XD', '.venv', '__pycache__', 'tests', 'data', '.pytest_cache', '.ruff_cache', '.logs',
    '/XF', '*.pyc')
& robocopy @backendArgs | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy backend failed (exit $LASTEXITCODE)" }

# The interpreter, under the visible name the host also accepts (see the header).
$pythonTarget = Join-Path $backendTarget 'portable-python'
& robocopy $PortablePython $pythonTarget /E /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy python runtime failed (exit $LASTEXITCODE)" }

# DSH: node.exe, the CLI and its dependency tree.
$dshTarget = Join-Path $resources 'runtime\dsh'
& robocopy $DshRuntime $dshTarget /E /NFL /NDL /NJH /NJS /NP /XJ /XD '.bin' '.logs' /XF '.npmrc' | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy DSH runtime failed (exit $LASTEXITCODE)" }
& $portablePythonExe $dshChecker --manifest $dshManifest --root $dshTarget --platform win32-x64
if ($LASTEXITCODE -ne 0) { throw 'staged DSH runtime does not match runtime/dsh/manifest.json' }

# The backend reads this beside itself (`app/version.py`).
Copy-Item -LiteralPath $versionManifest -Destination (Join-Path $resources 'VERSION.json')

Write-Host '==> Checking the staged layout against the failures seen on a real machine'
Assert-Path (Join-Path $backendTarget 'app\main.py') 'staged backend app'
Assert-Path (Join-Path $pythonTarget 'python.exe') 'staged interpreter under its visible name'
& $portablePythonExe $vcRuntimeChecker --check-vc-runtime $pythonTarget
if ($LASTEXITCODE -ne 0) { throw 'staged interpreter is missing required VC++ runtime DLLs' }
if (Test-Path -LiteralPath (Join-Path $backendTarget '.portable-python')) {
    throw 'staged backend holds a hidden .portable-python: mygo build would drop it'
}
Assert-Path (Join-Path $dshTarget 'node_modules\@deepseek-ai\dsh\lib\bin.js') 'staged DSH CLI'
Assert-Path (Join-Path $resources 'VERSION.json') 'staged VERSION.json'

$stagedMb = [math]::Round(((Get-ChildItem $resources -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host "    staged $stagedMb MB"

Write-Host '==> Running mygo build'
Push-Location (Join-Path $RepoRoot 'desktop')
try {
    & $GoExe tool mygo build -platform windows/amd64 -skip-build-command
    if ($LASTEXITCODE -ne 0) { throw "mygo build failed (exit $LASTEXITCODE)" }
}
finally {
    Pop-Location
}

$dist = Join-Path $RepoRoot 'desktop\dist\windows-amd64'
Write-Host '==> Artifacts'
Get-ChildItem $dist -File | ForEach-Object { "    {0}  {1:N1} MB" -f $_.Name, ($_.Length / 1MB) }

# The installed directory mirrors `resources`, so a payload file that is missing
# here is missing after an install too.
foreach ($required in @(
        'backend\app\ipc_worker.py',
        'backend\portable-python\python.exe',
        'runtime\dsh\node.exe',
        'runtime\dsh\node_modules\@deepseek-ai\dsh\lib\bin.js',
        'VERSION.json')) {
    Assert-Path (Join-Path $dist $required) "built artifact is missing $required"
}
& $portablePythonExe $vcRuntimeChecker --check-vc-runtime (Join-Path $dist 'backend\portable-python')
if ($LASTEXITCODE -ne 0) { throw 'built artifact is missing required VC++ runtime DLLs' }
& $portablePythonExe $dshChecker --manifest $dshManifest --root (Join-Path $dist 'runtime\dsh') --platform win32-x64
if ($LASTEXITCODE -ne 0) { throw 'built artifact DSH runtime does not match runtime/dsh/manifest.json' }

Write-Host 'OK: the installer carries the backend, its interpreter, the DSH runtime and VERSION.json.'
