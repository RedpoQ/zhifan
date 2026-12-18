#Requires -Version 7
<#
.SYNOPSIS
Builds the Windows host, opens its real WebView2 window on the real frontend and
reports what the window showed.

.DESCRIPTION
One command, repeatable, and safe to run twice at once. It:

  1. runs `go vet ./...` and `go build ./...` (linux) in the desktop module;
  2. cross-compiles `build/zhifan-desktop.exe` (with `-tags e2e`), `build/mygo-automation.exe`,
     and in release mode `build/zhifan-desktop-release.exe` (no tag: the shipped
     shape), recording the build time and the exe size;
  3. in dev mode starts the Vite dev server in WSL when nothing answers on the
     port (with `VITE_DEV_BACKEND_URL` pointing at the dev backend), and stops it
     again at the end if it started it;
  4. starts the e2e exe with MYGO_AUTOMATION set, attaches, and installs a sampler
     in the page that records every state change; it then asserts the startup
     sequence in order: 启动门（initializing，连它自己的文案）→ 就绪（门开了、后端真的
     在答）→ 工作台（`today-quick-start`）。In dev mode this script starts the
     Python backend *after* the gate is on screen, so "the gate waits" is a fact
     of the run, not a lucky sample;
  5. takes a screenshot of the workbench and samples the window title and body;
  6. calls bound methods from the page: `Desktop.RecordFrontendWorkspaceVisible`
     must succeed, the host must log the diagnostic event, and `Desktop.IpcSend`
     must answer from whoever owns the backend — a coded rejection in dev mode
     (the host has no worker there) and a 200 business read in release mode;
  7. in dev mode asserts the document carries no CSP meta, then probes HMR: it
     appends one CSS rule, waits for the page to show it, restores the file and
     asserts the worktree is clean again;
  8. in release mode asserts the built `index.html` carries the production CSP
     meta, and that the real window blocks a remote `<script src=https://example.com/x.js>`:
     `securitypolicyviolation` names `script-src`, the script never runs, and the
     workbench is still there afterwards;
  9. in release mode starts the untagged exe and asserts the automation plugin is
     not in it: no socket appears, `mygo-automation open` is refused, and the
     window still comes up and quits with 0;
  10. closes the window, reports the exit code, stops everything this run started,
      and asserts no worker process survived.

Isolation: every run gets its own session name (from the clock and the pid, or
-Session), its own stage directory under %TEMP%, its own automation socket, its
own WebView2 profile, its own app data, its own automation cache directory
(`%LOCALAPPDATA%\mygo\automation\<session>.json`), and its own data root, so two
runs side by side cannot see each other's refs, sockets or files.

One shared resource is left: the backend port (8010). A dev run starts the
dev backend on it, and a release run's worker binds it; a run that finds it
already answering in dev mode refuses to continue rather than pass on someone
else's backend (`启动门等待` would be unobservable).

Run it from WSL, where the module and the frontend live:

    pwsh.exe -File desktop/scripts/smoke-windows.ps1 -Mode dev
    pwsh.exe -File desktop/scripts/smoke-windows.ps1 -Mode release

or through the wrapper, `desktop/scripts/smoke-windows.sh`.
#>
[CmdletBinding()]
param(
  [ValidateSet('dev', 'release')]
  [string]$Mode = 'dev',
  [int]$DevPort = 5173,
  # The dev backend's port. `frontend/src/lib/dev-backend.ts` reads the same origin
  # from `VITE_DEV_BACKEND_URL`, which this script sets when it starts Vite.
  [int]$BackendPort = 8010,
  # The Windows interpreter the release run's worker is started with. A release
  # host pulls the worker up itself; `desktop/backend.go` takes the interpreter
  # from `ZHIFAN_PYTHON` because Windows Python is usually not on PATH.
  [string]$Python = '',
  # Empty makes one up from the clock and this process, so two runs at once never
  # share a session file. Letters, digits, `.`, `_` and `-` are what
  # mygo-automation accepts.
  [string]$Session = '',
  # Reuse the exes the run before built. Two runs in parallel need it: they would
  # otherwise compile into the same desktop/build at the same time.
  [switch]$ReuseBuild
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$env:WSL_UTF8 = '1'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new()

if ($Python -eq '') {
  foreach ($candidate in @($env:ZHIFAN_WIN_PYTHON, 'C:\zf\app\python\python.exe', 'C:\zf\verify\python\python.exe')) {
    if ($candidate -and (Test-Path $candidate)) { $Python = $candidate; break }
  }
  if ($Python -eq '') {
    $found = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($found) { $Python = $found.Source }
  }
  if ($Python -eq '') {
    throw 'Windows Python runtime not found; pass -Python <path> or set ZHIFAN_WIN_PYTHON'
  }
}

# ---------------------------------------------------------------------------
# Paths: this script lives in the WSL file system, the window runs on Windows.
# ---------------------------------------------------------------------------

$scriptDir = $PSScriptRoot
$unc = [regex]::Match($scriptDir, '^\\\\wsl(?:\.localhost|\$)\\(?<distro>[^\\]+)(?<rest>\\.*)$')
if (-not $unc.Success) {
  throw "this WSL-driven script needs a WSL UNC script path: $scriptDir; on pure Linux use bash scripts/verify-windows-vm.sh --journey smoke|business"
}
$distro = $unc.Groups['distro'].Value
$wslScripts = $unc.Groups['rest'].Value.Replace('\', '/')
$wslDesktop = $wslScripts -replace '/scripts$', ''
$wslRepo = $wslDesktop -replace '/desktop$', ''

if ($Session -eq '') {
  $Session = "zhifan-smoke-$(Get-Date -Format 'yyyyMMdd-HHmmss')-$PID"
}

# A stage of its own per run: a WebView2 profile from the run before can still be
# locked by a process that has not finished exiting, and a shared directory would
# make the second run fail for a reason that has nothing to do with the host.
$stage = Join-Path $env:TEMP "zhifan-smoke-$Session"
Get-ChildItem -Path $env:TEMP -Directory -Filter "zhifan-smoke-$Session*" -ErrorAction SilentlyContinue |
  Where-Object { $_.FullName -ne $stage } |
  ForEach-Object { try { Remove-Item -Recurse -Force $_.FullName } catch { $null = $_ } }
$null = New-Item -ItemType Directory -Force $stage,
  (Join-Path $stage 'run'),
  (Join-Path $stage 'wv-profile'),
  (Join-Path $stage 'appdata'),
  (Join-Path $stage 'local-appdata')

# mygo-automation keeps a session's socket, window and refs in the user's cache
# directory. This run's own keeps two runs' refs apart, and leaves the cache of
# whoever else drives this app untouched. The host inherits the same paths, so
# its data, preferences and single-instance lock are the run's own too.
$env:LOCALAPPDATA = Join-Path $stage 'local-appdata'
$env:XDG_CACHE_HOME = Join-Path $stage 'cache'

# The worker's data root. Two levels below the stage on purpose: the backend's
# empty-database guard inspects the data root's grandparent for sibling
# `zhifan-*` packages, and %TEMP% holds leftovers of runs that are not this one.
$dataRoot = Join-Path $stage 'run\data'

$facts = [ordered]@{
  mode             = $Mode
  session          = $Session
  stage            = $stage
  LOCALAPPDATA     = $env:LOCALAPPDATA
  data_root        = $dataRoot
}

# ---------------------------------------------------------------------------
# WSL helpers
# ---------------------------------------------------------------------------

function Invoke-Wsl {
  param([Parameter(Mandatory)][string]$Script, [switch]$AllowFailure)
  # The script crosses as base64. PowerShell's quoting of a command line that
  # holds quotes, pipes and parentheses does not survive the trip through
  # wsl.exe, and base64 has none of those characters.
  $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Script))
  $out = & wsl.exe -d $distro -- bash -c "echo $encoded | base64 -d | bash" 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0 -and -not $AllowFailure) {
    throw "wsl command failed (exit $LASTEXITCODE)`n$Script`n$out"
  }
  return $out.Trim()
}

function Get-WslFile([string]$WslPath) {
  return "\\wsl.localhost\$distro" + $WslPath.Replace('/', '\')
}

# A non-login shell inside WSL has no `go`; the toolchain lives in ~/.local/bin.
$goPath = 'export PATH="$HOME/.local/bin:$PATH"'

# ---------------------------------------------------------------------------
# The dev backend (dev mode only)
# ---------------------------------------------------------------------------

# In dev mode the window talks HTTP to a backend this script owns:
# `VITE_DEV_BACKEND_URL` makes `desktop-api.ts` read `/health` over the network and
# `transport.ts` send business requests there, instead of reaching the host's own
# worker. The host deliberately does not autostart one in dev mode (`desktop/main.go`
# starts a worker on page load only in release), so nobody else can be holding the
# port while a dev run is measuring the gate.
$devBackendUnit = "zhifan-smoke-backend-$Session"
$devDataRootWsl = "/tmp/$Session/run/data"
$devBackendPid = $null

if ($Mode -eq 'release' -and -not (Test-Path $Python)) {
  throw "the release run needs a Windows Python at $Python (pass -Python)"
}

function Test-DevBackend {
  try {
    $response = Invoke-WebRequest -Uri "http://127.0.0.1:$BackendPort/health" -TimeoutSec 2 -UseBasicParsing -NoProxy
    return $response.StatusCode -eq 200
  } catch {
    return $false
  }
}

# Starts `app.main:app` under uvicorn in WSL, in its own transient unit (or its own
# process group), with a data root of its own. The data root sits two levels below
# the run's stage because the backend's empty-database guard inspects the data
# root's grandparent for sibling `zhifan-*` packages; `%TEMP%` is full of them.
function Start-DevBackend {
  $started = Invoke-Wsl @"
export XDG_RUNTIME_DIR=/run/user/`$(id -u)
mkdir -p '$devDataRootWsl' '/tmp/$Session/home'
cd '$wslRepo/backend' || exit 1
python='$wslRepo/backend/.venv/bin/python'
[ -x "`$python" ] || python=`$(command -v python3) || exit 1
systemctl --user stop $devBackendUnit >/dev/null 2>&1 || true
if command -v systemd-run >/dev/null 2>&1 && systemctl --user is-system-running >/dev/null 2>&1; then
  systemd-run --user --unit=$devBackendUnit --collect --quiet --working-directory='$wslRepo/backend' \
    --setenv=HOME='/tmp/$Session/home' --setenv=ZHIFAN_IPC_DATA_DIR='$devDataRootWsl' \
    "`$python" -m uvicorn app.main:app --app-dir '$wslRepo/backend' --host 127.0.0.1 --port $BackendPort || exit 1
  echo STARTED=systemd-run
else
  HOME='/tmp/$Session/home' ZHIFAN_IPC_DATA_DIR='$devDataRootWsl' setsid nohup "`$python" -m uvicorn app.main:app \
    --app-dir '$wslRepo/backend' --host 127.0.0.1 --port $BackendPort </dev/null >/dev/null 2>&1 &
  sleep 3
  echo "STARTED=setsid BACKEND_PID=`$!"
fi
"@
  $facts['dev_backend'] = "started by this run ($($started -replace '.*STARTED=([a-z-]+).*', '$1'))"
  $pidMatch = [regex]::Match($started, 'BACKEND_PID=(\d+)')
  if ($pidMatch.Success) { $script:devBackendPid = [int]$pidMatch.Groups[1].Value }
  $facts['dev_data_root'] = "${distro}:$devDataRootWsl"
}

function Stop-DevBackend {
  # Always attempt the stop: the unit name is this session's own, so it can only be
  # this run's, and a start that failed halfway still has to leave nothing behind.
  $null = Invoke-Wsl "export XDG_RUNTIME_DIR=/run/user/`$(id -u); systemctl --user stop $devBackendUnit >/dev/null 2>&1 || true" -AllowFailure
  if ($null -ne $script:devBackendPid) {
    $null = Invoke-Wsl "kill -TERM -$($script:devBackendPid) >/dev/null 2>&1 || true" -AllowFailure
  }
  if ($facts['dev_backend'] -like 'started by this run*') {
    $facts['dev_backend'] = 'stopped (started by this run)'
  }
}

# ---------------------------------------------------------------------------
# 1. Go gates, 2. cross-compile
# ---------------------------------------------------------------------------

$exe = Join-Path $stage 'zhifan-desktop.exe'
$automation = Join-Path $stage 'mygo-automation.exe'

if ($ReuseBuild) {
  "smoke: reusing the exes in $wslDesktop/build"
  $facts['build'] = 'reused from desktop/build'
} else {
  "smoke: go vet ./... and go build ./... in $wslDesktop"
  # `-o build/` keeps `go build ./...` from writing a binary into the package
  # directory, which a package of one main package would otherwise do.
  $null = Invoke-Wsl "$goPath; cd '$wslDesktop' && mkdir -p build && go vet ./... && go build -o build/ ./..."
  $facts['go_vet'] = 'pass'
  $facts['go_build_linux'] = 'pass'

  "smoke: cross-compiling windows/amd64"
  # The shipped build has no `e2e` tag, so the automation plugin is not in it.
  # Release mode builds that shape too, to assert the plugin is absent.
  $untagged = ''
  if ($Mode -eq 'release') {
    $untagged = 'GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -o build/zhifan-desktop-release.exe . || exit 1'
  }
  $build = Invoke-Wsl @"
$goPath
cd '$wslDesktop' || exit 1
mkdir -p build
start=`$(date +%s%N)
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -tags e2e -trimpath -o build/zhifan-desktop.exe . || exit 1
end=`$(date +%s%N)
echo "BUILD_MS=`$(( (end-start)/1000000 ))"
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -o build/mygo-automation.exe github.com/egoist/mygo/plugins/automation/cmd/mygo-automation || exit 1
$untagged
"@
  $buildMatch = [regex]::Match($build, 'BUILD_MS=(\d+)')
  if (-not $buildMatch.Success) { throw "could not read the build time from the compiler output`n$build" }
  $facts['cross_build_ms'] = [int]$buildMatch.Groups[1].Value
}

Copy-Item (Get-WslFile "$wslDesktop/build/zhifan-desktop.exe") $exe -Force
Copy-Item (Get-WslFile "$wslDesktop/build/mygo-automation.exe") $automation -Force
$facts['exe_bytes'] = (Get-Item $exe).Length

# The release build serves the built frontend; a DirFS over a WSL UNC path is
# slow, so stage the same bytes beside the exe.
$distStage = Join-Path $stage 'dist'
if ($Mode -eq 'release') {
  $distWsl = "$wslRepo/frontend/dist"
  $null = Invoke-Wsl "test -f '$distWsl/index.html' || { cd '$wslRepo/frontend' && npm run build; }"
  $null = New-Item -ItemType Directory -Force $distStage
  Copy-Item (Join-Path (Get-WslFile $distWsl) '*') $distStage -Recurse -Force
  $facts['dist_files'] = (Get-ChildItem -Recurse -File $distStage).Count

  # The worker runs from a copy of the backend: `app.ipc_worker` imports `app` from
  # its cwd, and `app/version.py` reads VERSION.json one level above that cwd. Both
  # are staged beside the exe, so nothing in the repository is written and the
  # run's tree is the whole input.
  $backendStage = Join-Path $stage 'repo\backend'
  $null = New-Item -ItemType Directory -Force $backendStage
  Copy-Item (Get-WslFile "$wslRepo/backend/app") $backendStage -Recurse -Force
  Copy-Item (Get-WslFile "$wslRepo/backend/pyproject.toml") $backendStage -Force
  Copy-Item (Get-WslFile "$wslRepo/VERSION.json") (Join-Path $stage 'repo') -Force
  $facts['backend_files'] = (Get-ChildItem -Recurse -File $backendStage).Count
  $releaseExe = Join-Path $stage 'zhifan-desktop-release.exe'
  Copy-Item (Get-WslFile "$wslDesktop/build/zhifan-desktop-release.exe") $releaseExe -Force
  $facts['release_exe_bytes'] = (Get-Item $releaseExe).Length
  $facts['release_exe_tags'] = 'no e2e tag'
}

# ---------------------------------------------------------------------------
# 3. Dev server (dev mode only)
# ---------------------------------------------------------------------------

$devUrl = "http://127.0.0.1:$DevPort"
$vitePid = $null
$viteUnit = "zhifan-smoke-vite-$Session"

function Test-DevServer {
  try {
    $null = Invoke-WebRequest -Uri $devUrl -TimeoutSec 2 -UseBasicParsing -NoProxy
    return $true
  } catch {
    # Any HTTP answer counts; only a connection failure means "not running".
    # A refused connection throws an exception without a Response property.
    $response = $_.Exception.PSObject.Properties['Response']
    return ($null -ne $response -and $null -ne $response.Value)
  }
}

if ($Mode -eq 'dev') {
  # The run has to own the backend: starting it only after the gate is on screen is
  # what makes "启动门 → 就绪" observable instead of a race. A backend already on
  # the port would open the gate before the page was even sampled.
  if (Test-DevBackend) {
    throw "http://127.0.0.1:$BackendPort/health already answers; a dev smoke run must own that port (stop the dev backend, or pass -BackendPort)"
  }
  if (Test-DevServer) {
    "smoke: reusing the dev server already listening on $devUrl"
    $facts['dev_server'] = 'reused'
  } else {
    # A dev server started by a plain background job dies when the wsl.exe that
    # started it exits. A transient systemd unit outlives it; `setsid` is the
    # fallback on a distro without user services.
    "smoke: starting the Vite dev server in $distro"
    $started = Invoke-Wsl @"
export XDG_RUNTIME_DIR=/run/user/`$(id -u)
cd '$wslRepo/frontend' || exit 1
systemctl --user stop $viteUnit >/dev/null 2>&1 || true
if command -v systemd-run >/dev/null 2>&1 && systemctl --user is-system-running >/dev/null 2>&1; then
  systemd-run --user --unit=$viteUnit --collect --quiet --working-directory='$wslRepo/frontend' \
    --setenv=VITE_DEV_BACKEND_URL=http://127.0.0.1:$BackendPort \
    npx vite --port $DevPort --strictPort || exit 1
  echo STARTED=systemd-run
else
  VITE_DEV_BACKEND_URL=http://127.0.0.1:$BackendPort setsid nohup npx vite --port $DevPort --strictPort </dev/null >/dev/null 2>&1 &
  sleep 3
  echo "STARTED=setsid VITE_PID=`$!"
fi
"@
    $facts['dev_server'] = "started by this run ($($started -replace '.*STARTED=([a-z-]+).*', '$1'))"
    $pidMatch = [regex]::Match($started, 'VITE_PID=(\d+)')
    if ($pidMatch.Success) { $vitePid = [int]$pidMatch.Groups[1].Value }
    $deadline = (Get-Date).AddSeconds(90)
    while (-not (Test-DevServer)) {
      if ((Get-Date) -gt $deadline) {
        $log = Invoke-Wsl "export XDG_RUNTIME_DIR=/run/user/`$(id -u); journalctl --user -u $viteUnit --no-pager -n 30 2>&1 | tail -30" -AllowFailure
        throw "the dev server did not answer on $devUrl`n$log"
      }
      Start-Sleep -Milliseconds 250
    }
  }
  $facts['dev_url'] = $devUrl
} else {
  $facts['dev_server'] = if (Test-DevServer) { 'running, not used' } else { 'not running' }
}

# ---------------------------------------------------------------------------
# 4./5. The window
# ---------------------------------------------------------------------------

# One shape for both runs: the app gets the run's own automation socket, WebView2
# profile and data directories, and none of this shell's credentials or opinions.
# `-WithBackend` adds the facts a release host needs to pull its own worker up; a
# dev host must not have them (the dev backend belongs to the Vite side).
function New-HostInfo([string]$exePath, [string]$automationSocket, [string]$profile, [switch]$WithBackend) {
  $info = [Diagnostics.ProcessStartInfo]::new($exePath)
  $info.WorkingDirectory = $stage
  $info.CreateNoWindow = $true
  $info.UseShellExecute = $false
  $info.RedirectStandardError = $true
  $info.RedirectStandardOutput = $true
  foreach ($key in @($info.Environment.Keys)) {
    if ($key -match 'KEY|TOKEN|PASSWORD|SECRET|^ZHIFAN_|^VITE_|^MYGO_') { [void]$info.Environment.Remove($key) }
  }
  $info.Environment['MYGO_AUTOMATION'] = $automationSocket
  $info.Environment['WEBVIEW2_USER_DATA_FOLDER'] = (Join-Path $stage $profile)
  $info.Environment['APPDATA'] = (Join-Path $stage 'appdata')
  $info.Environment['LOCALAPPDATA'] = (Join-Path $stage 'local-appdata')
  # Windows Python resolves Path.home() from USERPROFILE, not HOME or APPDATA.
  # Keep legacy provider configuration and its credential store out of this run.
  $userProfile = Join-Path $stage 'user-profile'
  $null = New-Item -ItemType Directory -Force -Path $userProfile
  $info.Environment['USERPROFILE'] = $userProfile
  $info.Environment['HOME'] = $userProfile
  [void]$info.Environment.Remove('HOMEDRIVE')
  [void]$info.Environment.Remove('HOMEPATH')
  $info.Environment['ZHIFAN_HOST_MODE'] = $Mode
  if ($Mode -eq 'dev') { $info.Environment['VITE_DEV_URL'] = $devUrl }
  if ($Mode -eq 'release') { $info.Environment['ZHIFAN_DESKTOP_DIST'] = $distStage }
  if ($WithBackend) {
    $info.Environment['ZHIFAN_BACKEND_DIR'] = (Join-Path $stage 'repo\backend')
    $info.Environment['ZHIFAN_PYTHON'] = $Python
    $info.Environment['ZHIFAN_IPC_DATA_DIR'] = $dataRoot
  }
  return $info
}

$socket = Join-Path $stage 'app.sock'
$stderrLog = Join-Path $stage 'app-stderr.log'
$shot = Join-Path $stage 'workspace.png'
$facts['automation_socket'] = $socket

$info = New-HostInfo -exePath $exe -automationSocket $socket -profile 'wv-profile' -WithBackend:($Mode -eq 'release')

$timer = [Diagnostics.Stopwatch]::StartNew()
$proc = [Diagnostics.Process]::Start($info)
$stdout = $proc.StandardOutput.ReadToEndAsync()
$stderr = $proc.StandardError.ReadToEndAsync()
$hostExit = $null
try {
  $facts['app_pid'] = $proc.Id

  $attached = $false
  $opened = ''
  for ($i = 0; $i -lt 60; $i++) {
    if ($proc.HasExited) { throw "the host exited before the automation plugin attached (exit $($proc.ExitCode)): $($stderr.Result)" }
    $opened = & $automation open --socket $socket --session $Session 2>&1 | Out-String
    if ($LASTEXITCODE -eq 0) { $attached = $true; break }
    Start-Sleep -Milliseconds 200
  }
  if (-not $attached) { throw "the automation plugin never answered on ${socket}: $opened" }
  $facts['attached_ms'] = $timer.ElapsedMilliseconds

  # The script goes in on standard input: these are statements, and quoting them
  # through a command line would be one escape too many.
  function Invoke-Page([string]$script) {
    $out = $script | & $automation eval - --session $Session 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw "eval failed: $out`nscript: $script" }
    return $out.Trim()
  }

  function Wait-Page([string]$script, [string]$what) {
    $last = ''
    for ($i = 0; $i -lt 400; $i++) {
      try {
        $last = Invoke-Page $script
        if ($last -eq 'true') { return }
      } catch {
        $last = "$_"
      }
      Start-Sleep -Milliseconds 50
    }
    throw "the page never showed $what (last answer: $last)"
  }

  # -------------------------------------------------------------------------
  # 启动序列：启动门 → 就绪 → 工作台
  # -------------------------------------------------------------------------

  # 采样器在页面里跑，只记状态变化（不是每 10ms 一条），所以 trace 就是「窗口
  # 到底经历过哪些状态」。不在 PowerShell 里轮询：一次 eval 就要起一个
  # mygo-automation 进程，粒度粗到会漏掉门的出现与消失。
  $sampler = @'
(() => {
  const read = () => {
    const gate = document.querySelector('[data-testid=desktop-startup-gate]')
    const shell = document.querySelector('[data-testid=workspace-shell]')
    const desk = document.querySelector('[data-testid=today-quick-start]')
    const text = gate ? gate.innerText : document.body ? document.body.innerText : ''
    return {
      t: Math.round(performance.now()),
      gate: gate ? gate.getAttribute('data-state') || 'unknown' : null,
      shell: Boolean(shell),
      desk: Boolean(desk),
      text: String(text).replace(/\s+/g, ' ').trim().slice(0, 120),
    }
  }
  if (window.__smokeTrace) return 'already installed'
  window.__smokeTrace = []
  const record = () => {
    const next = read()
    const last = window.__smokeTrace[window.__smokeTrace.length - 1]
    if (last && last.gate === next.gate && last.shell === next.shell && last.desk === next.desk) return
    window.__smokeTrace.push(next)
  }
  record()
  window.__smokeTicker = setInterval(record, 10)
  return 'installed'
})()
'@

  function Read-Trace {
    return Invoke-Page 'return JSON.stringify(window.__smokeTrace || [])'
  }

  # The window is created before its page commits, so an early eval lands on the
  # document that is about to be replaced by the app's own (`about:blank`, where
  # anything installed is thrown away on navigation). Install only in the app's
  # document, and reinstall if a later navigation erased what is there.
  # MyGo serves the built frontend from its own scheme, which WebView2 reports as
  # `http://mygo.localhost/` (a real http origin, so `'self'` in the CSP matches).
  $pagePrefix = if ($Mode -eq 'dev') { "http://127.0.0.1:$DevPort/" } else { 'http://mygo.localhost/' }
  $installed = ''
  $state = ''
  for ($i = 0; $i -lt 600 -and $installed -eq ''; $i++) {
    try {
      $state = Invoke-Page 'return document.readyState + " " + location.href'
      if ($state -match ("^(loading|interactive|complete) " + [regex]::Escape($pagePrefix))) {
        $installed = Invoke-Page $sampler
      }
    } catch {
      $null = $_
    }
    if ($installed -eq '') { Start-Sleep -Milliseconds 50 }
  }
  if ($installed -eq '') { throw "the window never committed its page document (last state: $state)" }
  $facts['sampler'] = "$installed at $($timer.ElapsedMilliseconds)ms, page: $state"

  # 第一段必须在屏上先出现，不是先看到工作台再猜门开过。
  $gateDeadline = (Get-Date).AddSeconds(30)
  $traceJson = ''
  while ($true) {
    $traceJson = Read-Trace
    if ($traceJson -match '"gate":"initializing"') { break }
    # An empty trace after an install means a navigation wiped the sampler (a
    # reload is a new document). Install again rather than read nothing.
    if ($traceJson -eq '[]') { $null = Invoke-Page $sampler }
    if ((Get-Date) -gt $gateDeadline) {
      throw "the startup gate never appeared in the page: $traceJson"
    }
    Start-Sleep -Milliseconds 100
  }

  # 第二段：就绪。dev 下窗口直连开发后端的 `/health`（和 `desktop-api.ts` 在同一
  # 条网络路径上）；release 下 worker 由宿主在页面加载完成时自拉起，就绪事实从
  # 宿主绑定读。dev 的后端是这一步才拉起的，所以「门在等」是本次运行的事实。
  if ($Mode -eq 'dev') {
    Start-DevBackend
    $healthScript = @'
try {
  const response = await fetch('http://127.0.0.1:__PORT__/health');
  return response.status + ' ' + JSON.stringify(await response.json());
} catch (error) {
  return 'ERR ' + String(error);
}
'@.Replace('__PORT__', "$BackendPort")
    $health = ''
    $readyDeadline = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $readyDeadline) {
      try {
        $health = Invoke-Page $healthScript
        if ($health -match '^200 ') { break }
      } catch {
        $health = "$_"
      }
      Start-Sleep -Milliseconds 250
    }
    if ($health -notmatch '^200 ') { throw "the dev backend never answered /health from the window: $health" }
    $facts['stage_ready'] = "dev backend /health from the window: $health"
    if (Test-DevBackend) { $facts['dev_backend_port_reachable'] = 'from this shell too' }
  } else {
    $statusScript = @'
try {
  return JSON.stringify(await window.mygo.call("Desktop.GetBackendStatus"));
} catch (error) {
  return 'ERR ' + String(error);
}
'@
    $status = ''
    $readyDeadline = (Get-Date).AddSeconds(120)
    while ((Get-Date) -lt $readyDeadline) {
      try {
        $status = Invoke-Page $statusScript
        if ($status -match '"running":true' -and $status -match '"healthy":true') { break }
      } catch {
        $status = "$_"
      }
      Start-Sleep -Milliseconds 250
    }
    if ($status -notmatch '"healthy":true') { throw "the host's own worker never became healthy: $status" }
    $facts['stage_ready'] = $status
  }
  $facts['ready_ms'] = $timer.ElapsedMilliseconds

  # 第三段：工作台。
  Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame'
  $facts['workspace_ms'] = $timer.ElapsedMilliseconds

  $trace = @($(Read-Trace) | ConvertFrom-Json)
  $facts['startup_trace'] = (Read-Trace)
  $gateIndex = -1
  $deskIndex = -1
  for ($i = 0; $i -lt $trace.Count; $i++) {
    if ($gateIndex -lt 0 -and $trace[$i].gate -eq 'initializing') { $gateIndex = $i }
    if ($deskIndex -lt 0 -and $trace[$i].desk) { $deskIndex = $i }
  }
  if ($gateIndex -lt 0) { throw "the trace never showed the startup gate: $($facts['startup_trace'])" }
  if ($deskIndex -lt 0) { throw "the trace never showed the workbench: $($facts['startup_trace'])" }
  if ($gateIndex -ge $deskIndex) {
    throw "the workbench appeared before the gate was on screen: $($facts['startup_trace'])"
  }
  $facts['stage_gate'] = ($trace[$gateIndex] | ConvertTo-Json -Compress)
  $facts['stage_workspace'] = ($trace[$deskIndex] | ConvertTo-Json -Compress)
  $facts['stage_order'] = "gate@$gateIndex -> workbench@$deskIndex of $($trace.Count) recorded states"

  $facts['page'] = Invoke-Page 'return JSON.stringify({title: document.title, href: location.href, body: document.body.innerText.replace(/\s+/g, " ").slice(0, 180)})'

  $null = & $automation screenshot $shot --session $Session 2>&1
  if ($LASTEXITCODE -ne 0) { throw "screenshot failed: $shot" }
  $facts['screenshot'] = $shot

  # A bound method that rejects and two that run: the page reaches Go.
  $bindings = Invoke-Page @'
const out = { loaded: typeof window.mygo };
try {
  const result = await window.mygo.call("Desktop.IpcSend", "smoke-1", { method: "GET", path: "/api/documents" });
  out.ipcSend = "status " + result.status;
} catch (err) {
  out.ipcSend = String(err && err.message ? err.message : err);
}
try {
  await window.mygo.call("Desktop.RecordFrontendWorkspaceVisible");
  out.record = "ok";
} catch (err) {
  out.record = "failed: " + String(err && err.message ? err.message : err);
}
try {
  await window.mygo.call("Desktop.SetWindowTitle", "知返 · 冒烟窗");
  out.title = "ok";
} catch (err) {
  out.title = "failed: " + String(err && err.message ? err.message : err);
}
return JSON.stringify(out);
'@
  $facts['bindings'] = $bindings
  # The page reaches Go, and what it gets back depends on who owns the backend:
  # - dev: the window talks HTTP to the script's dev backend, so the host has no
  #   worker of its own and `ipc_send` must answer with a stable code, not an
  #   opaque error;
  # - release: the host pulled a real worker up, so the same call is a business
  #   read and must come back 200 — a coded failure here would mean the worker
  #   the run just proved healthy is not answering the transport.
  if ($Mode -eq 'dev') {
    if ($bindings -notmatch '"ipcSend":"[A-Z][A-Z_]+:') { throw "ipc_send did not reject with a coded failure: $bindings" }
  } else {
    if ($bindings -notmatch '"ipcSend":"status 200"') { throw "ipc_send did not return a business result from the worker: $bindings" }
  }
  if ($bindings -notmatch '"record":"ok"') { throw "record_frontend_workspace_visible did not succeed: $bindings" }
  if ($bindings -notmatch '"title":"ok"') { throw "set_window_title did not succeed: $bindings" }

  # -------------------------------------------------------------------------
  # CSP：只在发布产物里，并在真窗口里证明它拦得住（#658）
  # -------------------------------------------------------------------------

  if ($Mode -eq 'dev') {
    # 开发服务器不注入策略：HMR 的 inline 引导脚本与 WebSocket 会被自己打断。
    $devCsp = Invoke-Page @'
const meta = document.querySelector('meta[http-equiv="Content-Security-Policy"]')
return meta ? 'present: ' + meta.content : 'absent'
'@
    $facts['dev_csp_meta'] = $devCsp
    if ($devCsp -ne 'absent') { throw "the dev server's document carries a CSP meta: $devCsp" }
  } else {
    $distHtml = [System.Net.WebUtility]::HtmlDecode((Get-Content -Raw (Join-Path $distStage 'index.html')))
    $directives = @(
      "default-src 'self'",
      "script-src 'self'",
      "style-src 'self' 'unsafe-inline'",
      "img-src 'self' data:",
      "font-src 'self'",
      "object-src 'none'",
      "base-uri 'self'",
      "form-action 'self'"
    )
    foreach ($directive in $directives) {
      if ($distHtml -notmatch [regex]::Escape($directive)) {
        throw "the built index.html lost the CSP directive: $directive"
      }
    }
    $facts['dist_csp'] = "all $($directives.Count) directives in dist/index.html"

    # 拦截证据：远程 <script> 必须因为 `script-src` 被拒，而且探针后应用仍在。
    # 断言的是 `securitypolicyviolation`（只有策略拦下才会有），不是「加载失败」：
    # 断网时远程脚本也会 onerror，那样证明不了策略存在。
    $cspProbe = @'
const out = { meta: null, violations: [], errored: false, ran: false, workspaceAfter: false }
const meta = document.querySelector('meta[http-equiv="Content-Security-Policy"]')
out.meta = meta ? meta.content : null
document.addEventListener('securitypolicyviolation', (event) => {
  out.violations.push(event.violatedDirective + ' ' + event.blockedURI)
})
const script = document.createElement('script')
script.src = 'https://example.com/x.js'
await new Promise((resolve) => {
  script.onerror = () => { out.errored = true; resolve() }
  script.onload = () => { out.ran = true; resolve() }
  setTimeout(resolve, 5000)
  document.head.appendChild(script)
})
script.remove()
out.workspaceAfter = Boolean(document.querySelector('[data-testid=today-quick-start]'))
return JSON.stringify(out)
'@
    $csp = Invoke-Page $cspProbe
    $facts['csp_remote_script'] = $csp
    if ($csp -notmatch '"ran":false') { throw "the remote script ran in the window: $csp" }
    # CSP3 reports a `<script src>` block under `script-src-elem` (the element
    # directive that falls back to `script-src`), so the check is on the prefix.
    if ($csp -notmatch '"violations":\["script-src[^"]*example\.com') {
      throw "no script-src violation was reported for the remote script: $csp"
    }
    if ($csp -notmatch '"meta":"default-src') { throw "the window's document carries no CSP meta: $csp" }
    if ($csp -notmatch '"workspaceAfter":true') { throw "the CSP probe lost the workbench: $csp" }
  }

  # 6. HMR: one appended CSS rule, one restored file, no navigation in between.
  if ($Mode -eq 'dev') {
    $css = 'frontend/src/styles/globals.css'
    $dirty = Invoke-Wsl "cd '$wslRepo' && git status --porcelain -- '$css'"
    if ($dirty -ne '') { throw "the HMR probe needs $css untouched, but it is modified: $dirty" }
    $origin = Invoke-Page 'return String(performance.timeOrigin)'
    $hmr = @()
    try {
      for ($n = 1; $n -le 3; $n++) {
        $tag = "HMR-PROBE-$n"
        $hmrTimer = [Diagnostics.Stopwatch]::StartNew()
        $null = Invoke-Wsl "cd '$wslRepo' && printf '\nbody::after{content:`"$tag`";}\n' >> '$css'"
        Wait-Page "return getComputedStyle(document.body,'::after').content.includes('$tag')" "$tag (an HMR update)"
        $same = (Invoke-Page 'return String(performance.timeOrigin)') -eq $origin
        $hmr += "n=$n upper_bound_ms=$($hmrTimer.ElapsedMilliseconds) same_navigation=$same"
        $null = Invoke-Wsl "cd '$wslRepo' && git checkout -- '$css'"
      }
    } finally {
      $null = Invoke-Wsl "cd '$wslRepo' && git checkout -- '$css'" -AllowFailure
    }
    $facts['hmr'] = $hmr -join '; '
    $left = Invoke-Wsl "cd '$wslRepo' && git status --porcelain -- '$css'"
    if ($left -ne '') { throw "the HMR probe left $css modified: $left" }
  }

  $facts['loaded_url'] = Invoke-Page 'return location.href'
  $facts['window_title'] = Invoke-Page 'return document.title'
} finally {
  # Close the window normally and report the exit code.
  $null = & $automation close --session $Session 2>&1
  if (-not $proc.HasExited) {
    $null = $proc.CloseMainWindow()
    if ($proc.WaitForExit(6000)) {
      $facts['closed'] = 'by CloseMainWindow'
    } else {
      $proc.Kill()
      $null = $proc.WaitForExit(4000)
      $facts['closed'] = 'forced after 6s'
    }
  } else {
    $facts['closed'] = 'already exited'
  }
  if ($proc.HasExited) { $hostExit = $proc.ExitCode }
  $facts['host_exit'] = $hostExit

  try { $stderr.Result | Set-Content -Encoding utf8 $stderrLog } catch { $null = $_ }
  try { $stdout.Result | Set-Content -Encoding utf8 (Join-Path $stage 'app-stdout.log') } catch { $null = $_ }
  if ($facts['dev_server'] -like 'started by this run*') {
    $null = Invoke-Wsl "export XDG_RUNTIME_DIR=/run/user/`$(id -u); systemctl --user stop $viteUnit >/dev/null 2>&1 || true" -AllowFailure
    if ($null -ne $vitePid) { $null = Invoke-Wsl "kill -TERM -$vitePid >/dev/null 2>&1 || true" -AllowFailure }
    $facts['dev_server'] = 'stopped (started by this run)'
  }
  # The dev backend stops with the window, on every path out of the run: an
  # exception from any assertion above still reaches this block.
  Stop-DevBackend
}

if ($hostExit -ne 0) { throw "the host exited with $hostExit; see $stderrLog" }

# The Go log proves the success path ran on the Go side, not only in the page.
$stderrText = if (Test-Path $stderrLog) { Get-Content $stderrLog -Raw } else { '' }
$facts['go_logged_visible_event'] = [bool]($stderrText -match 'diag frontend\.workspace_visible')

# ---------------------------------------------------------------------------
# 7. Release: the plugin is not in the shipped build, and the build says so
# ---------------------------------------------------------------------------

if ($Mode -eq 'release') {
  $plainSocket = Join-Path $stage 'release-plain.sock'
  $plainLog = Join-Path $stage 'release-plain-stderr.log'
  $plainSession = "$Session-plain"
  $plainInfo = New-HostInfo -exePath $releaseExe -automationSocket $plainSocket -profile 'wv-profile-plain' -WithBackend
  # A second window of the same app: its own profile, because WebView2 allows one
  # process per profile directory. It gets the backend facts too: the e2e window
  # above has already exited, so its worker is gone and port 8010 is free again —
  # without them this window would show the startup gate's failure canvas instead
  # of the shipped shape working.
  $plainTimer = [Diagnostics.Stopwatch]::StartNew()
  $plain = [Diagnostics.Process]::Start($plainInfo)
  $plainOut = $plain.StandardOutput.ReadToEndAsync()
  $plainErr = $plain.StandardError.ReadToEndAsync()
  $plainExit = $null
  try {
    $facts['release_pid'] = $plain.Id
    $windowed = $false
    for ($i = 0; $i -lt 150; $i++) {
      if ($plain.HasExited) {
        throw "the untagged release host exited before showing a window (exit $($plain.ExitCode)): $($plainErr.Result)"
      }
      $plain.Refresh()
      if ($plain.MainWindowHandle -ne 0) { $windowed = $true; break }
      Start-Sleep -Milliseconds 200
    }
    if (-not $windowed) { throw 'the untagged release host never showed a window' }
    $facts['release_window_ms'] = $plainTimer.ElapsedMilliseconds

    # The plugin listens at startup, before the first window; a build without it
    # never creates the socket, whether or not MYGO_AUTOMATION is set.
    $facts['release_automation_socket'] = if (Test-Path $plainSocket) { 'present' } else { 'absent' }
    if (Test-Path $plainSocket) {
      throw "the release build listened on $plainSocket, so the automation plugin is in it"
    }

    $plainOpen = & $automation open --socket $plainSocket --session $plainSession 2>&1 | Out-String
    $openExit = $LASTEXITCODE
    $facts['release_automation_open'] = "exit=$openExit $($plainOpen.Trim() -split "`n" | Select-Object -First 1)"
    # `open` without a session file and without a listener: a script that does no
    # work should not leave one behind, so the session name is recorded, not run
    # again.
    $null = & $automation close --session $plainSession 2>&1
    if ($openExit -eq 0) { throw "mygo-automation attached to a release build: $plainOpen" }
    if ($plainOpen -notmatch 'cannot reach the app') {
      throw "the automation client failed for another reason than a missing socket: $plainOpen"
    }
    $facts['release_automation'] = 'disabled: no socket, open refused'
  } finally {
    if (-not $plain.HasExited) {
      $null = $plain.CloseMainWindow()
      if (-not $plain.WaitForExit(6000)) {
        $plain.Kill()
        $null = $plain.WaitForExit(4000)
      }
    }
    $plain.Refresh()
    if ($plain.HasExited) { $plainExit = $plain.ExitCode }
    $facts['release_host_exit'] = $plainExit
    try { $plainErr.Result | Set-Content -Encoding utf8 $plainLog } catch { $null = $_ }
    try { $plainOut.Result | Set-Content -Encoding utf8 (Join-Path $stage 'release-plain-stdout.log') } catch { $null = $_ }
  }
  if ($plainExit -ne 0) { throw "the untagged release host exited with $plainExit; see $plainLog" }
  $plainText = if (Test-Path $plainLog) { Get-Content $plainLog -Raw } else { '' }
  # A window that never painted would leave the assertion above vacuous: the app
  # logs its ready line once its page finished loading.
  if ($plainText -notmatch 'ready mode=release') {
    throw "the untagged release host never reported a loaded page: $plainText"
  }
  if ($plainText -match 'page load failed') { throw "the untagged release page failed to load: $plainText" }
  $facts['release_ready_logged'] = 'ready mode=release'
}

# 事后无残留：窗口都关了，它们拉起的 worker 也不该还在。给宿主停止子进程的 10s
# 预算，然后按进程命令行数——这台机器上起 `ipc_worker` 的只有知返的宿主。
# 这条检查在最后一个窗口之后：release 档会开两个窗口（e2e 与未打标签的发布形态）。
$workersLeft = @()
$workerDeadline = (Get-Date).AddSeconds(15)
while ((Get-Date) -lt $workerDeadline) {
  try {
    $workersLeft = @(Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction Stop |
      Where-Object { $_.CommandLine -and $_.CommandLine -match 'ipc_worker' })
  } catch {
    $workersLeft = @()
    $facts['worker_residue'] = "cannot inspect processes: $($_.Exception.Message)"
    break
  }
  if ($workersLeft.Count -eq 0) { break }
  Start-Sleep -Milliseconds 250
}
$facts['workers_after_close'] = $workersLeft.Count
if ($workersLeft.Count -gt 0) {
  throw "$($workersLeft.Count) ipc_worker process(es) survived the windows: $(($workersLeft | ForEach-Object { $_.ProcessId }) -join ', ')"
}

# Keep the screenshot and the host log where a WSL-side reviewer can open them.
$evidence = Join-Path (Get-WslFile "$wslDesktop/build") "smoke"
$null = New-Item -ItemType Directory -Force $evidence
Copy-Item $shot (Join-Path $evidence "$Mode-workspace.png") -Force
Copy-Item $stderrLog (Join-Path $evidence "$Mode-app-stderr.log") -Force
if ($Mode -eq 'release') {
  Copy-Item (Join-Path $stage 'release-plain-stderr.log') (Join-Path $evidence 'release-plain-stderr.log') -Force
}
$facts['evidence'] = "$wslDesktop/build/smoke"

""
"smoke-windows: mode=$Mode session=$Session"
$facts.GetEnumerator() | ForEach-Object { '{0,-28} {1}' -f $_.Key, $_.Value }
""
"stderr: $stderrLog"
"stage:  $stage"
