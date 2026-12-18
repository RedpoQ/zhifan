#Requires -Version 7
<#
.SYNOPSIS
Drives the Windows desktop host (MyGo + WebView2) through `mygo-automation` and
reports what the real window and the real Python worker did.

.DESCRIPTION
This is the desktop verification driver for the MyGo host. `mygo-automation` is
the client: the host links MyGo's automation plugin (build tag `e2e`) and
listens on the Unix domain socket `MYGO_AUTOMATION` names; the client speaks
newline-delimited JSON over that socket. Nothing here uses WebDriver,
msedgedriver or a UIA tree: a page window has no native elements to read
(`snapshot` answers `unsupported`), so every read and every assertion is a
script evaluated in the page (`eval`) plus the answer of a bound Go method,
and every screenshot is the plugin's `capture`.

What one run proves, with the checks it records in `checks.json`:

  shell     window kind/geometry as the plugin reports them; an OS-level resize
            (SetWindowPos, what a user does by dragging the edge) written to
            MyGo's `window-state.json`; the same geometry after a restart;
            blur/focus attenuating the shell chrome only; the persisted
            diagnostic log; the settings bindings that read and clear it.
  business  the shell's own backend lifecycle (StartBackend → running+healthy),
            business reads and writes through `Desktop.IpcSend` — a Markdown
            import and a free-learning thread — read back through the same
            transport and from the isolated SQLite file, `provider_calls = 0`,
            and the same facts after a restart.
  release   a build without the `e2e` tag has no listening socket, and this
            driver fails with the reason instead of pretending to attach.
  parallel  two hosts at once, each with its own stage, socket, session name,
            WebView2 profile and data root, that cannot see each other's data.
  acceptance  the eight user paths #660 lists and the four journeys above do
            not cover, one named check each: coach turns and their context, a
            manual question judged by rule, the generated-HTML hand-off (file,
            content address, CSP, bounds), a note's create/edit/read-back, a
            cross-day review produced by a clock proxy on the due instant, a
            cancelled request's `IPC_CANCELLED`, a killed worker's
            `BACKEND_EXITED` and the restart that recovers it, and the entries
            that need a model failing by name while `provider_calls` stays 0.

Isolation is per run: a session name from the clock and the process id, a stage
directory of its own under %TEMP%, its own automation socket and session file,
its own `MYGO_AUTOMATION_DIR`, `APPDATA`/`LOCALAPPDATA`/`WEBVIEW2_USER_DATA_FOLDER`,
its own `ZHIFAN_IPC_DATA_DIR`, a private copy of `backend/` and `frontend/dist`.
Two runs side by side share nothing.

Run it from WSL, where the Go module and the frontend live:

    pwsh.exe -ExecutionPolicy Bypass -File desktop/scripts/verify-windows.ps1

or through the wrapper, `desktop/scripts/verify-windows.sh`. Evidence
(screenshots, `checks.json`, `facts.json`, `actions.jsonl`, the app's stderr and
its diagnostic log) is written to `.logs/verify-desktop/<run-id>/` in the
repository, which git ignores.

The result is the exit code: 0 only when every check that ran passed. A check
that is `FAIL` prints what was measured; nothing is downgraded to "the window
opened", and a lane that cannot run says `BLOCKED` with the missing piece.
#>
[CmdletBinding()]
param(
  [string[]]$Journey = @('all'),
  # The repository as WSL sees it. Empty derives it from this script's location.
  [string]$RepoWsl = '',
  # Letters, digits, `.`, `_` and `-`. Empty makes one up from the clock and this
  # process, so two runs at once never share a session file.
  [string]$Session = '',
  [string]$Python = '',
  # Reuse the executables the run before built. Two runs in parallel need it:
  # they would otherwise compile into the same desktop/build at the same time.
  [switch]$ReuseBuild,
  # Keep the %TEMP% stage after the run (evidence is copied out either way).
  [switch]$KeepStage,
  # The packaged runtime a real installation ships (`repo\runtime`). A stage built
  # from the repository has none, so the assembly probe reports a fresh install
  # that is missing it; linking a real one is what makes the probe run. Omitted
  # keeps the no_runtime shape the acceptance journey asserts.
  [string]$RuntimeFrom = '',
  # The provider row the `provider` journey seeds, copied read-only out of this
  # database. `all` never includes that journey: every other journey asserts
  # provider_calls = 0, so a model is only ever in play when asked for by name.
  [string]$SeedProviderDb = (Join-Path $env:APPDATA 'zhifan\data\index\zhifan.sqlite3'),
  [string]$SeedProviderId = 'magpie-local',
  # The real user directory the provider journey copies its config and credentials
  # from (`config.json`, `secrets.json`, `agent-providers`). A provider row without
  # a credential is the same 503 as no provider at all, and that would make the
  # remove-the-provider check pass for the wrong reason.
  [string]$SeedConfigFrom = (Join-Path $env:USERPROFILE '.zhifan'),
  # A real database snapshotted read-only into the stage before the app starts.
  # A provider row inserted *after* startup is invisible to the app's in-memory
  # provider registry (it then silently keeps using whatever it loaded), so a
  # journey that seeds rows is measuring a state no user can reach. The `coach`
  # journey copies the user's database instead, which is the state a user
  # actually has — all rows present before launch, credentials resolvable.
  [string]$SeedDataFrom = '',
  # Keep every provider the snapshotted database carries. The state a real
  # profile has when one of its providers is dead (a stale MiMo key, say) is the
  # one #695 was filed about, so it must be reachable from a journey.
  [switch]$KeepAllProviders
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

# `-File` hands PowerShell a literal argv, so `-Journey business,acceptance` arrives
# as one string. Splitting it here (instead of `ValidateSet`) is what lets one run
# take several journeys; a typo is still rejected, by name, before anything builds.
$Journey = @(
  $Journey |
    ForEach-Object { $_ -split ',' } |
    ForEach-Object { $_.Trim() } |
    Where-Object { $_ -ne '' }
)
if ($Journey.Count -eq 0) { $Journey = @('all') }
$knownJourneys = @(
  'all', 'shell', 'business', 'release', 'parallel',
  'acceptance', 'resume-note', 'provider', 'explainer', 'practice', 'no-material', 'coach'
)
if (($Journey -contains 'all') -and $Journey.Count -gt 1) {
  throw "'all' already means every journey; do not list it with another name"
}
$unknownJourneys = @($Journey | Where-Object { $knownJourneys -notcontains $_ })
if ($unknownJourneys.Count -gt 0) {
  throw "unknown journey(s): $($unknownJourneys -join ', '); expected one of: $($knownJourneys -join ', ')"
}

# ---------------------------------------------------------------------------
# Paths: the repository is in WSL, the window runs on Windows.
# ---------------------------------------------------------------------------

$scriptDir = $PSScriptRoot
$unc = [regex]::Match($scriptDir, '^\\\\wsl(?:\.localhost|\$)\\(?<distro>[^\\]+)(?<rest>\\.*)$')
if ($unc.Success) {
  $distro = $unc.Groups['distro'].Value
  $wslScripts = $unc.Groups['rest'].Value.Replace('\', '/')
  if ($RepoWsl -eq '') { $RepoWsl = $wslScripts -replace '/desktop/scripts$', '' }
} else {
  throw "this WSL-driven script needs a WSL UNC script path: $scriptDir. On a native Windows checkout pass a staged entry, or on pure Linux use bash scripts/verify-windows-vm.sh --journey smoke|business"
}
$wslDesktop = "$RepoWsl/desktop"
$wslRepo = $RepoWsl

function Get-WslFile([string]$WslPath) {
  return "\\wsl.localhost\$distro" + ($WslPath -replace '/', '\')
}

function Invoke-Wsl {
  param([Parameter(Mandatory)][string]$Script, [switch]$AllowFailure)
  # The script crosses as base64: PowerShell's quoting of a command line that
  # holds quotes, pipes and parentheses does not survive wsl.exe.
  $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Script))
  $out = & wsl.exe -d $distro -- bash -c "echo $encoded | base64 -d | bash" 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0 -and -not $AllowFailure) {
    throw "wsl command failed (exit $LASTEXITCODE)`n$Script`n$out"
  }
  return $out.Trim()
}

$sha = Invoke-Wsl "cd '$wslRepo' && git rev-parse HEAD"
$dirty = Invoke-Wsl "cd '$wslRepo' && git status --short" -AllowFailure
if ($Session -eq '') {
  $Session = "zhifan-verify-$(Get-Date -Format 'yyyyMMdd-HHmmss')-$PID"
}
$runId = $Session -replace '^zhifan-verify-', ''

# The stage is `%TEMP%\zdv-<run-id>`, and the package the host runs from is its
# `pkg` child. The backend's empty-database guard scans the *package's* parent for
# sibling `zhifan-*` directories and refuses to create a fresh database when it
# finds one; a dedicated parent keeps this run's fresh data root unambiguous, and
# the stage name itself never starts with `zhifan-`.
$stage = Join-Path $env:TEMP "zdv-$runId"
$pkg = Join-Path $stage 'pkg'
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
$null = New-Item -ItemType Directory -Force $pkg,
  (Join-Path $pkg 'dist'),
  (Join-Path $pkg 'repo'),
  (Join-Path $pkg 'data'),
  (Join-Path $pkg 'appdata'),
  (Join-Path $pkg 'local-appdata'),
  (Join-Path $pkg 'cache'),
  (Join-Path $pkg 'evidence'),
  (Join-Path $stage 'evidence')

$evidenceRoot = "$wslRepo/.logs/verify-desktop/$runId"
$null = New-Item -ItemType Directory -Force (Get-WslFile "$evidenceRoot/evidence")

$facts = [ordered]@{
  runId            = $runId
  session          = $Session
  candidateSha     = $sha
  candidateDirty   = ($dirty -ne '')
  stage            = $stage
  socket           = (Join-Path $stage 'app.sock')
  automationDir    = (Join-Path $pkg 'automation-state')
  automationCache  = (Join-Path $pkg 'local-appdata')
  dataDir          = (Join-Path $pkg 'data')
  appData          = (Join-Path $pkg 'appdata')
  localAppData     = (Join-Path $pkg 'local-appdata')
  webviewProfile   = (Join-Path $stage 'wv-profile')
  python           = $Python
  evidence         = "$wslRepo/.logs/verify-desktop/$runId"
  startedAt        = (Get-Date).ToString('o')
}
$facts | ConvertTo-Json -Depth 5 | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\facts.json')

# mygo-automation keeps a session's socket, window and refs in the user's cache
# directory (os.UserCacheDir()). Pointing LOCALAPPDATA (Windows) and
# XDG_CACHE_HOME (Linux) at the stage keeps this run's session files apart from
# every other run's; MYGO_AUTOMATION_DIR is set too, for the versions that read
# it.
$env:LOCALAPPDATA = Join-Path $pkg 'local-appdata'
$env:XDG_CACHE_HOME = Join-Path $pkg 'cache'
$env:MYGO_AUTOMATION_DIR = Join-Path $pkg 'automation-state'

$runTimer = [Diagnostics.Stopwatch]::StartNew()
$script:launchCount = 0
$script:activeSession = $null
$checks = [System.Collections.Generic.List[object]]::new()
$actions = [System.Collections.Generic.List[object]]::new()

function Add-Action([string]$Action, [string]$Detail) {
  $actions.Add([ordered]@{ at = (Get-Date).ToString('o'); session = $Session; action = $Action; detail = $Detail })
}

function Add-Check([string]$Name, [bool]$Ok, [string]$Detail) {
  $checks.Add([ordered]@{ name = $Name; status = $(if ($Ok) { 'PASS' } else { 'FAIL' }); detail = $Detail })
  $label = if ($Ok) { 'PASS' } else { 'FAIL' }
  Write-Host ("  [$label] {0}" -f $Name)
  Write-Host ("         {0}" -f $Detail)
}

function Add-Blocked([string]$Name, [string]$Detail) {
  $checks.Add([ordered]@{ name = $Name; status = 'BLOCKED'; detail = $Detail })
  Write-Host ("  [BLOCKED] {0}" -f $Name)
  Write-Host ("         {0}" -f $Detail)
}

# ---------------------------------------------------------------------------
# Build: the host (with and without the automation plugin) and its client.
# ---------------------------------------------------------------------------

$timer = [Diagnostics.Stopwatch]::StartNew()
# Pass argv directly: the Windows stage may contain Unicode, spaces or quotes.
$wslStage = (& wsl.exe -d $distro --exec wslpath -a -u $pkg | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $wslStage) { throw "cannot translate stage path: $pkg" }
$buildArgs = @("$wslDesktop/scripts/verification_build.py", $wslStage)
if ($ReuseBuild) { $buildArgs += '--reuse' }
$proof = & wsl.exe -d $distro --exec python3 @buildArgs
if ($LASTEXITCODE -ne 0) { throw "verification build/staging failed (exit $LASTEXITCODE)" }
$facts['buildProof'] = ($proof | ConvertFrom-Json)
$facts['build'] = if ($ReuseBuild) { 'reused' } else { 'fresh' }
if (-not $ReuseBuild) { $facts['goVet'] = 'pass' }
$facts['buildAndStageMs'] = $timer.ElapsedMilliseconds
$facts['distFiles'] = (Get-ChildItem -Recurse -File (Join-Path $pkg 'dist')).Count
$facts['exeBytes'] = (Get-Item (Join-Path $pkg 'zhifan-desktop.exe')).Length
$facts['releaseExeBytes'] = (Get-Item (Join-Path $pkg 'zhifan-desktop-release.exe')).Length

# The backend isn't part of the build cache: stage the current checkout every time.
$null = New-Item -ItemType Directory -Force (Join-Path $pkg 'repo\backend')
Copy-Item (Get-WslFile "$wslRepo/backend/app") (Join-Path $pkg 'repo\backend') -Recurse -Force
Copy-Item (Get-WslFile "$wslRepo/backend/pyproject.toml") (Join-Path $pkg 'repo\backend') -Force
Copy-Item (Get-WslFile "$wslRepo/VERSION.json") (Join-Path $pkg 'repo') -Force

$exe = Join-Path $pkg 'zhifan-desktop.exe'
$releaseExe = Join-Path $pkg 'zhifan-desktop-release.exe'
$cli = Join-Path $pkg 'mygo-automation.exe'

# --- packaged runtime (provider journey) -----------------------------------
# `mklink /J` needs a local NTFS volume: pointing it at a UNC path fails with
# "requires a local NTFS volume". The stage is under %TEMP%, so this only needs
# $RuntimeFrom to be a local Windows directory, which a real install is.
if ($RuntimeFrom -ne '') {
  $runtimeLink = Join-Path $pkg 'repo\runtime'
  if (Test-Path $runtimeLink) { $null = cmd /c "rmdir `"$runtimeLink`"" 2>&1 }
  if (-not (Test-Path $RuntimeFrom)) { throw "runtime directory does not exist: $RuntimeFrom" }
  $linkOutput = cmd /c "mklink /J `"$runtimeLink`" `"$RuntimeFrom`"" 2>&1
  if (-not (Test-Path (Join-Path $runtimeLink 'dsh\node_modules'))) {
    throw "stage runtime junction did not appear: $linkOutput"
  }
  Add-Action 'stage-runtime' "junction $runtimeLink -> $RuntimeFrom"
}

# ---------------------------------------------------------------------------
# Launch and drive
# ---------------------------------------------------------------------------

# One shape for every host process: the run's own package, socket, profile, app
# data and data root, and none of this shell's credentials or opinions.
#
# Each launch gets its own WebView2 profile (`wv-profile-<n>`). A restart reuses
# the same data root on purpose, but not the browser profile: WebView2's host
# processes outlive the app by a moment, and a profile the previous launch still
# holds makes the next window never load.
function New-HostInfo([string]$exePath, [string]$socketPath, [string]$root, [int]$profile) {
  $info = [Diagnostics.ProcessStartInfo]::new((Join-Path $root (Split-Path $exePath -Leaf)))
  $info.WorkingDirectory = $root
  $info.CreateNoWindow = $true
  $info.UseShellExecute = $false
  $info.RedirectStandardError = $true
  $info.RedirectStandardOutput = $true
  foreach ($key in @($info.Environment.Keys)) {
    if ($key -match 'KEY|TOKEN|PASSWORD|SECRET|^ZHIFAN_|^VITE_|^MYGO_') { [void]$info.Environment.Remove($key) }
  }
  $profileDir = Join-Path $root "wv-profile-$profile"
  $null = New-Item -ItemType Directory -Force $profileDir
  $info.Environment['MYGO_AUTOMATION'] = $socketPath
  $info.Environment['MYGO_AUTOMATION_DIR'] = (Join-Path $root 'automation-state')
  $info.Environment['WEBVIEW2_USER_DATA_FOLDER'] = $profileDir
  $info.Environment['APPDATA'] = (Join-Path $root 'appdata')
  $info.Environment['LOCALAPPDATA'] = (Join-Path $root 'local-appdata')
  # Windows Python resolves Path.home() from USERPROFILE, not HOME or APPDATA.
  # Keep legacy provider configuration and its credential store out of this run.
  $userProfile = Join-Path $root 'user-profile'
  $null = New-Item -ItemType Directory -Force -Path $userProfile
  $info.Environment['USERPROFILE'] = $userProfile
  $info.Environment['HOME'] = $userProfile
  [void]$info.Environment.Remove('HOMEDRIVE')
  [void]$info.Environment.Remove('HOMEPATH')
  $info.Environment['ZHIFAN_HOST_MODE'] = 'release'
  $info.Environment['ZHIFAN_DESKTOP_DIST'] = (Join-Path $root 'dist')
  $info.Environment['ZHIFAN_BACKEND_DIR'] = (Join-Path $root 'repo\backend')
  $info.Environment['ZHIFAN_PYTHON'] = $Python
  $info.Environment['ZHIFAN_IPC_DATA_DIR'] = (Join-Path $root 'data')
  return $info
}

function Start-Host($ctx, [string]$exePath = '', [string]$Root = '') {
  if ($Root -eq '') { $Root = $pkg }
  if ($exePath -eq '') { $exePath = Join-Path $Root 'zhifan-desktop.exe' }
  $script:launchCount += 1
  $info = New-HostInfo -exePath $exePath -socketPath $ctx.Socket -root $Root -profile $script:launchCount
  $timer = [Diagnostics.Stopwatch]::StartNew()
  $proc = [Diagnostics.Process]::Start($info)
  $ctx.Proc = $proc
  $ctx.Stdout = $proc.StandardOutput.ReadToEndAsync()
  $ctx.Stderr = $proc.StandardError.ReadToEndAsync()
  $ctx.Started = $timer
  $ctx.Profile = "$Root\wv-profile-$($script:launchCount)"
  Add-Action 'start-host' "pid=$($proc.Id) exe=$exePath socket=$($ctx.Socket) profile=$($ctx.Profile)"
  Write-Host ("  ... host pid {0} started at {1}ms ({2})" -f $proc.Id, $runTimer.ElapsedMilliseconds, $ctx.Profile)
  return $proc
}

function Stop-Host($ctx, [string]$why = 'journey end') {
  if ($null -ne $ctx.Session) { $null = Invoke-CliQuiet @('close', '--session', $ctx.Session) }
  # The name stays with the context: a restart of the same journey is the same
  # session, with the refs forgotten by `open` and the window chosen again.
  $script:activeSession = $null
  $proc = $ctx.Proc
  if ($null -eq $proc) { return '' }
  $how = 'already exited'
  if (-not $proc.HasExited) {
    $null = $proc.CloseMainWindow()
    if ($proc.WaitForExit(6000)) { $how = 'closed by CloseMainWindow' }
    else { $proc.Kill(); $null = $proc.WaitForExit(4000); $how = 'forced after 6s' }
  }
  Add-Action 'stop-host' "${why}: $how exit=$($proc.ExitCode)"
  $ctx.Proc = $null
  return $how
}

# The host's stderr, but never blocking: an async read of a process that is still
# running would wait for the stream to close (the process to exit), turning an
# assertion into a hang.
function Get-HostStderr($ctx) {
  if ($null -eq $ctx.Stderr) { return '' }
  if (-not $ctx.Stderr.IsCompleted) { return '<host stderr still open: the process is running>' }
  try { return $ctx.Stderr.Result } catch { return "$_" }
}

# Runs the client with a wall-clock bound and without a quoting round trip: the
# arguments go to Start-Process as they are, and a script for `eval -` travels on
# standard input from a file. A client that never returns must fail a check, not
# hang the run, so a timeout is an error with the command in it.
function Invoke-Cli([string[]]$Arguments, [int]$TimeoutMs = 120000, [string]$StdinText = '') {
  $all = @($Arguments)
  if ($script:activeSession -and ($all -notcontains '--session')) { $all += @('--session', $script:activeSession) }
  $stamp = [guid]::NewGuid().ToString('N')
  $outFile = Join-Path $stage "cli-$stamp.out"
  $errFile = Join-Path $stage "cli-$stamp.err"
  $startArgs = @{
    FilePath               = $cli
    ArgumentList           = $all
    NoNewWindow            = $true
    PassThru               = $true
    RedirectStandardOutput = $outFile
    RedirectStandardError  = $errFile
  }
  $inFile = ''
  if ($StdinText -ne '') {
    $inFile = Join-Path $stage "cli-$stamp.in"
    [IO.File]::WriteAllText($inFile, $StdinText, [Text.UTF8Encoding]::new($false))
    $startArgs['RedirectStandardInput'] = $inFile
  }
  $proc = Start-Process @startArgs
  $finished = $proc.WaitForExit($TimeoutMs)
  if (-not $finished) {
    try { $proc.Kill() } catch { $null = $_ }
    throw "mygo-automation $($all -join ' ') did not return within ${TimeoutMs}ms"
  }
  $stdout = ''
  $stderr = ''
  if (Test-Path $outFile) { $stdout = Get-Content $outFile -Raw }
  if (Test-Path $errFile) { $stderr = Get-Content $errFile -Raw }
  Remove-Item $outFile, $errFile -Force -ErrorAction SilentlyContinue
  if ($inFile -ne '') { Remove-Item $inFile -Force -ErrorAction SilentlyContinue }
  if ($proc.ExitCode -ne 0) {
    throw "mygo-automation $($all -join ' ') failed (exit $($proc.ExitCode)): $(($stdout + $stderr).Trim())"
  }
  return (($stdout + $stderr).Trim())
}

# The same client, for calls whose failure is not an error (a session that is
# already gone, a close after the host exited).
function Invoke-CliQuiet([string[]]$Arguments) {
  try { return (Invoke-Cli @Arguments -TimeoutMs 20000) } catch { return "$_" }
}

function Open-Session($ctx, [int]$SocketWaitMs = 20000) {
  $script:activeSession = $ctx.Session
  # Wait for the socket file before dialing: on Windows a connect to a path that
  # does not exist takes about 40 s to fail, so a build without the automation
  # plugin would look like a hang instead of the refusal it is.
  $deadline = (Get-Date).AddMilliseconds($SocketWaitMs)
  while (-not (Test-Path $ctx.Socket)) {
    if ($ctx.Proc.HasExited) {
      throw "the host exited before the automation plugin listened (exit $($ctx.Proc.ExitCode)): $(Get-HostStderr $ctx)"
    }
    if ((Get-Date) -gt $deadline) {
      $stderrText = Get-HostStderr $ctx
      throw "the automation plugin never listened on $($ctx.Socket) within ${SocketWaitMs}ms: the build has no e2e tag (no automation plugin), or MYGO_AUTOMATION did not reach the host. host stderr: $stderrText"
    }
    Start-Sleep -Milliseconds 100
  }
  try {
    $null = Invoke-Cli @('open', '--socket', $ctx.Socket) -TimeoutMs 30000
  } catch {
    $stderrText = Get-HostStderr $ctx
    throw "mygo-automation could not attach to $($ctx.Socket) after $($ctx.Started.ElapsedMilliseconds)ms: $($_.Exception.Message) host stderr: $stderrText"
  }
  Add-Action 'open-session' "socket=$($ctx.Socket) session=$($ctx.Session) after=$($ctx.Started.ElapsedMilliseconds)ms"
  Write-Host ("  ... session {0} attached at {1}ms" -f $ctx.Session, $runTimer.ElapsedMilliseconds)
}

# eval takes the script on standard input: statements with quotes, backticks and
# template literals survive without a second round of quoting.
function Eval-Page([string]$Script) {
  $out = Invoke-Cli @('eval', '-') -StdinText $Script -TimeoutMs 60000
  Add-Action 'eval' $Script
  return $out
}

# The page probes' criteria live in exactly one place: `page-probe-criteria.js`
# (DOM -> state word). It is installed on the page once and every poll reads its
# verdict; `backend/tests/test_verify_windows_page_probe.py` executes the same
# file with node, so a broken absent/pending/ready/failed split goes red there
# instead of being decided by "find this string in the file".
function Install-PageProbes {
  $source = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'page-probe-criteria.js') -Raw -Encoding utf8
  $null = Eval-Page "$source`nwindow.__zfPageProbe = PageProbeCriteria;`nreturn 'installed';"
}

# One probe's verdict, with its settings carried as a JSON literal so a title
# holding a quote, a brace or a newline cannot break the script (the same reason
# Invoke-PageCall sends its arguments that way).
function Read-PageProbe([string]$Probe, $Settings) {
  $literal = ConvertTo-Json -InputObject (ConvertTo-Json -InputObject $Settings -Compress -Depth 8) -Compress
  $raw = Eval-Page "return JSON.stringify(window.__zfPageProbe.$Probe(JSON.parse($literal)))"
  try { return ($raw | ConvertFrom-Json) } catch {
    throw "the page probe $Probe answered something unreadable: $raw"
  }
}

# The only decision left here: a verdict that says ``blocked`` is a lane gap and
# is recorded as BLOCKED, otherwise its own ``pass`` becomes PASS / FAIL. The
# criteria are not in these lines.
function Add-ProbeVerdict($Verdict) {
  if ($Verdict.blocked) {
    Add-Blocked $Verdict.check $Verdict.detail
  } else {
    Add-Check $Verdict.check ([bool]$Verdict.pass) $Verdict.detail
  }
}

function Wait-Page([string]$Script, [string]$What, [int]$TimeoutMs = 60000) {
  $deadline = (Get-Date).AddMilliseconds($TimeoutMs)
  $last = ''
  Write-Host ("  ... waiting for {0} ({1}ms budget)" -f $What, $TimeoutMs)
  while ((Get-Date) -lt $deadline) {
    try {
      $last = Eval-Page $Script
      if ($last -eq 'true') { return }
    } catch { $last = "$_" }
    Start-Sleep -Milliseconds 100
  }
  throw "the page never showed $What (last answer: $last)"
}

function Get-WindowInfo {
  $json = Invoke-Cli @('windows', '--json')
  $parsed = $json | ConvertFrom-Json
  return $parsed.windows[0]
}

# One page-level call to a bound Go method, with the arguments carried as data.
#
# The arguments travel as a JSON literal the page parses, so a title holding a
# quote, a brace or a newline cannot break the script, and the script itself
# stays one fixed string. The promise's rejection is an answer (`ok=false` with
# the message), not a driver error: a check about a refused call has to read it.
function Invoke-PageCall([string]$Method, $Arguments = $null) {
  $spec = [ordered]@{ method = $Method }
  if ($null -ne $Arguments) { $spec['arguments'] = @($Arguments) }
  $literal = ConvertTo-Json -InputObject (ConvertTo-Json -InputObject $spec -Compress -Depth 12) -Compress
  $script = @(
    "const _call = JSON.parse($literal);",
    'return await (async () => {',
    '  try {',
    '    const _args = _call.arguments || [];',
    '    const _value = _args.length === 0',
    '      ? await window.mygo.call(_call.method)',
    '      : await window.mygo.call(_call.method, ..._args);',
    '    return JSON.stringify({ ok: true, value: _value });',
    '  } catch (e) {',
    '    return JSON.stringify({ ok: false, error: String((e && e.message) || e) });',
    '  }',
    '})();'
  ) -join "`n"
  $raw = Eval-Page $script
  try { return ($raw | ConvertFrom-Json) } catch {
    return [pscustomobject]@{ ok = $false; error = "unparseable page answer: $raw" }
  }
}

# A page call that outlives the client's own deadline.
#
# `eval` waits for the script's promise, and the client closes the connection 30s
# after its `--timeout` (10s by default, and `eval` accepts no `--timeout` flag at
# all). So a call that awaits a model answer was cut off at 40s whenever the model
# was slow -- which is why the same pack request passed or failed run to run. This
# fires the call, leaves its answer in a page slot, and polls with a widening
# interval: every eval stays short, and the budget is ours to size.
function Invoke-PageCallLong([string]$Method, $Arguments = $null, [int]$TimeoutMs = 60000) {
  $spec = [ordered]@{ method = $Method }
  if ($null -ne $Arguments) { $spec['arguments'] = @($Arguments) }
  $literal = ConvertTo-Json -InputObject (ConvertTo-Json -InputObject $spec -Compress -Depth 12) -Compress
  $slot = '__zfCall_' + [guid]::NewGuid().ToString('N')
  $fire = @(
    "const _call = JSON.parse($literal);",
    'const _args = _call.arguments || [];',
    "window.$slot = null;",
    '(_args.length === 0 ? window.mygo.call(_call.method) : window.mygo.call(_call.method, ..._args))',
    "  .then(v => { window.$slot = JSON.stringify({ ok: true, value: v }); })",
    "  .catch(e => { window.$slot = JSON.stringify({ ok: false, error: String((e && e.message) || e) }); });",
    "return 'fired';"
  ) -join "`n"
  $null = Eval-Page $fire
  $deadline = (Get-Date).AddMilliseconds($TimeoutMs)
  $wait = 500
  while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds $wait
    $wait = [Math]::Min($wait * 2, 4000)
    $raw = [string](Eval-Page "return window.$slot || 'pending'")
    if ($raw -ne 'pending' -and $raw -ne '') {
      try { return ($raw | ConvertFrom-Json) } catch {
        return [pscustomobject]@{ ok = $false; error = "unparseable page answer: $raw" }
      }
    }
  }
  return [pscustomobject]@{ ok = $false; error = "the page did not answer within ${TimeoutMs}ms (slot $slot)" }
}

function Save-Shot([string]$Name) {
  $path = Join-Path $stage "evidence\$Name.png"
  $null = Invoke-Cli @('screenshot', $path)
  Add-Action 'screenshot' $path
  return $path
}

function Save-EvidenceJson([string]$Name, $Value) {
  $path = Join-Path $stage "evidence\$Name"
  $Value | ConvertTo-Json -Depth 6 | Set-Content -Encoding utf8 $path
  return $path
}

# ---------------------------------------------------------------------------
# Read-only facts about the run
# ---------------------------------------------------------------------------

function Get-RepoDataDigest {
  return (Invoke-Wsl "cd '$wslRepo' && find data -type f | sort | xargs -r sha256sum | sha256sum | cut -d' ' -f1").Trim()
}

function Get-DbCounts {
  $db = Join-Path $pkg 'data\index\zhifan.sqlite3'
  if (-not (Test-Path $db)) { return $null }
  $script = 'import json,sqlite3,sys' + "`n" +
  'db=sqlite3.connect("file:" + sys.argv[1].replace("\\","/") + "?mode=ro", uri=True)' + "`n" +
  'names=[r[0] for r in db.execute("select name from sqlite_master where type=''table''")]' + "`n" +
  'counts={n:db.execute("select count(*) from ''"+n+"''").fetchone()[0] for n in names if n in ("documents","learning_units","study_threads","note_revisions","provider_calls","fsrs_cards","release_review_attempts")}' + "`n" +
  'print(json.dumps(counts, sort_keys=True))'
  $scriptPath = Join-Path $stage 'db-counts.py'
  Set-Content -Path $scriptPath -Value $script -Encoding utf8
  $out = & $Python $scriptPath $db 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0) { return @{ error = $out.Trim() } }
  return ($out.Trim() | ConvertFrom-Json -AsHashtable)
}

# A property that may be absent, read without tripping StrictMode.
#
# The assertions below read answers whose shape depends on the outcome (a 200
# body has `total`, a 503 body has `detail.code`). Reading a missing property
# directly would turn "the call failed" into a driver crash, which is the one
# thing a check must never do.
function Get-Prop($Object, [string]$Name) {
  if ($null -eq $Object) { return $null }
  $property = $Object.PSObject.Properties[$Name]
  if ($null -eq $property) { return $null }
  return $property.Value
}

# One read-only SQL statement against the isolated database.
#
# The connection is `mode=ro`, the statement travels in a file (so quotes and
# newlines need no escaping), and the rows come back as JSON. Reading facts this
# way is evidence; it never creates the state a check then "observes".
function Invoke-DbQuery([string]$Sql) {
  $db = Join-Path $pkg 'data\index\zhifan.sqlite3'
  if (-not (Test-Path $db)) { return [pscustomobject]@{ items = @(); error = "no database at $db" } }
  $program = Join-Path $stage 'db-query.py'
  $queryFile = Join-Path $stage 'db-query.sql'
  $lines = @(
    'import json, sqlite3, sys',
    'db = sqlite3.connect("file:" + sys.argv[1].replace("\\", "/") + "?mode=ro", uri=True)',
    'db.row_factory = sqlite3.Row',
    'with open(sys.argv[2], encoding="utf-8-sig") as handle:',
    '    sql = handle.read()',
    # ASCII-escaped on purpose: the worker's stdout encoding is the machine locale,
    # and a check that compares Chinese text must not depend on it matching the
    # console. `\uXXXX` survives any of them.
    'print(json.dumps([dict(row) for row in db.execute(sql)], ensure_ascii=True))'
  )
  Set-Content -Path $program -Value $lines -Encoding utf8
  Set-Content -Path $queryFile -Value $Sql -Encoding utf8
  $out = & $Python $program $db $queryFile 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0) {
    return [pscustomobject]@{ items = @(); error = ($out -replace '\s+', ' ').Trim() }
  }
  $parsed = @()
  try { $parsed = @($out.Trim() | ConvertFrom-Json) } catch { $parsed = @() }
  return [pscustomobject]@{ items = $parsed; error = '' }
}

# The diagnostic log the app itself writes. It is found by walking the isolated
# APPDATA instead of assuming the directory: the host resolves `App.Path(PathLogs)`
# before it sets its name, so the directory is a fact to measure, not to guess.
function Find-DesktopLog {
  $found = @(Get-ChildItem -Path (Join-Path $pkg 'appdata') -Recurse -Filter 'zhifan-desktop.log' -File -ErrorAction SilentlyContinue)
  if ($found.Count -eq 0) { return $null }
  return $found[0].FullName
}

# ---------------------------------------------------------------------------
# Journeys
# ---------------------------------------------------------------------------

function Invoke-ShellJourney {
  Write-Host ''
  Write-Host '=== shell: window geometry, persisted state, diagnostic log ==='
  $ctx = @{ Socket = $facts.socket; Session = "$Session-shell"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  $repoDataBefore = Get-RepoDataDigest
  Set-Content -Path (Join-Path $stage 'evidence\repo-data-before.txt') -Value $repoDataBefore -Encoding utf8
  try {
    $null = Start-Host $ctx
    Open-Session $ctx
    Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame'

    # 1. The window the plugin reports, before anything is changed.
    $win = Get-WindowInfo
    Set-Content -Path (Join-Path $stage 'evidence\window-initial.json') -Value ($win | ConvertTo-Json -Depth 6) -Encoding utf8
    Add-Check 'window-kind-is-page' ($win.kind -eq 'page') "kind=$($win.kind) title=$($win.title) url=$($win.url)"
    Add-Check 'window-geometry-real' `
      ($win.visible -eq $true -and $win.bounds.width -eq 1200 -and $win.bounds.height -eq 800) `
      "visible=$($win.visible) bounds=$($win.bounds.width)x$($win.bounds.height) content=$($win.contentBounds.width)x$($win.contentBounds.height)"
    $null = Save-Shot '01-window-initial'

    # 2. Resize the real OS window, as a user does by dragging its edge, then read
    #    the geometry back through the plugin rather than from the request.
    if (-not ('Win32WindowGeometry' -as [type])) {
      Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class Win32WindowGeometry {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
}
"@
    }
    $ctx.Proc.Refresh()
    $hwnd = $ctx.Proc.MainWindowHandle
    $target = @{ x = 110; y = 80; width = 1024; height = 700 }
    $moved = [Win32WindowGeometry]::SetWindowPos($hwnd, [IntPtr]::Zero, $target.x, $target.y, $target.width, $target.height, 0x0040)
    Add-Action 'resize-window' "hwnd=$hwnd target=$($target.width)x$($target.height) ok=$moved"
    $resized = $null
    for ($i = 0; $i -lt 60; $i++) {
      Start-Sleep -Milliseconds 100
      $resized = Get-WindowInfo
      if ($resized.bounds.width -eq $target.width -and $resized.bounds.height -eq $target.height) { break }
    }
    Set-Content -Path (Join-Path $stage 'evidence\window-resized.json') -Value ($resized | ConvertTo-Json -Depth 6) -Encoding utf8
    Add-Check 'window-resized' ($resized.bounds.width -eq $target.width -and $resized.bounds.height -eq $target.height) `
      "requested=$($target.width)x$($target.height) reported=$($resized.bounds.width)x$($resized.bounds.height) at=$($resized.bounds.x),$($resized.bounds.y)"
    $null = Save-Shot '02-window-resized'

    # 3. MyGo remembers a window with a StateKey and saves the state when the
    #    window closes or the app quits. Close first, then read the file: a
    #    check before the close would only prove that nothing is saved yet.
    Write-Host '  ... closing the host to persist the window state'
    $stopHow = Stop-Host $ctx 'before restart'
    $stateFile = $null
    for ($i = 0; $i -lt 50; $i++) {
      $candidate = @(Get-ChildItem -Path (Join-Path $pkg 'appdata') -Recurse -Filter 'window-state.json' -File -ErrorAction SilentlyContinue)
      if ($candidate.Count -gt 0) {
        $parsed = Get-Content $candidate[0].FullName -Raw | ConvertFrom-Json
        $state = $parsed.main
        if ($null -ne $state -and $state.width -eq $target.width -and $state.height -eq $target.height) {
          $stateFile = $candidate[0].FullName
          break
        }
      }
      Start-Sleep -Milliseconds 100
    }
    if ($null -eq $stateFile) {
      Add-Check 'window-state-persisted' $false "no window-state.json with $($target.width)x$($target.height) under $stage\appdata"
    } else {
      $stateBody = Get-Content $stateFile -Raw
      Copy-Item $stateFile (Join-Path $stage 'evidence\window-state-before-restart.json') -Force
      Add-Check 'window-state-persisted' $true "file=$stateFile body=$($stateBody -replace '\s+', ' ')"
    }

    # 4. Restart: the same data root, a new process, the remembered geometry.
    Write-Host '  ... restarting the host'
    $null = Start-Host $ctx
    Open-Session $ctx
    Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame after restart'
    $restored = Get-WindowInfo
    Set-Content -Path (Join-Path $stage 'evidence\window-after-restart.json') -Value ($restored | ConvertTo-Json -Depth 6) -Encoding utf8
    Add-Check 'window-restored-after-restart' `
      ($restored.visible -eq $true -and $restored.bounds.width -eq $target.width -and $restored.bounds.height -eq $target.height) `
      "closed=$stopHow restored=$($restored.bounds.width)x$($restored.bounds.height) at=$($restored.bounds.x),$($restored.bounds.y) expected=$($target.width)x$($target.height)"
    $null = Save-Shot '03-window-restored'

    Write-Host '  ... reading focus metrics'
    # 5. Blur attenuates the shell chrome only: the reading column keeps its
    #    opacity. The events are the page's own `focus`/`blur` handlers.
    $readMetrics = 'return JSON.stringify((()=>{const shell=document.querySelector(".app-shell");const sidebar=document.querySelector(".shell-sidebar");const topbar=document.querySelector("[data-testid=shell-topbar]");const main=document.querySelector("#main-content");return {focused:shell?shell.getAttribute("data-window-focused"):null,sidebar:sidebar?Number.parseFloat(getComputedStyle(sidebar).opacity):null,topbar:topbar?Number.parseFloat(getComputedStyle(topbar).opacity):null,main:main?Number.parseFloat(getComputedStyle(main).opacity):null}})())'
    $focused = Eval-Page $readMetrics | ConvertFrom-Json
    $null = Eval-Page 'window.dispatchEvent(new Event("blur")); return true'
    Start-Sleep -Milliseconds 300
    $blurred = Eval-Page $readMetrics | ConvertFrom-Json
    $null = Eval-Page 'window.dispatchEvent(new Event("focus")); return true'
    Start-Sleep -Milliseconds 300
    $refocused = Eval-Page $readMetrics | ConvertFrom-Json
    Set-Content -Path (Join-Path $stage 'evidence\focus-metrics.json') `
      -Value (@{ focused = $focused; blurred = $blurred; refocused = $refocused } | ConvertTo-Json -Depth 5) -Encoding utf8
    Add-Check 'blur-attenuates-chrome-only' `
      ($blurred.focused -eq 'false' -and $blurred.sidebar -lt 0.9 -and $blurred.topbar -lt 0.9 -and $blurred.main -eq 1) `
      "focused=$($focused.focused) blurred=$($blurred | ConvertTo-Json -Compress)"
    Add-Check 'refocus-restores-full-opacity' `
      ($refocused.focused -eq 'true' -and $refocused.sidebar -eq 1 -and $refocused.topbar -eq 1 -and $refocused.main -eq 1) `
      "refocused=$($refocused | ConvertTo-Json -Compress)"
    $null = Save-Shot '04-window-blurred'

    Write-Host '  ... reading the diagnostic log'
    # 6. The persisted diagnostic log. The app writes it; the binding reports it.
    $logFile = Find-DesktopLog
    $logText = ''
    if ($null -ne $logFile) { $logText = Get-Content $logFile -Raw }
    if ($null -ne $logFile) { Copy-Item $logFile (Join-Path $stage 'evidence\app-diagnostics.log') -Force }
    Add-Check 'diagnostic-log-written-by-app' `
      ($null -ne $logFile -and $logText -match 'process\.start') `
      $(if ($null -eq $logFile) { "no zhifan-desktop.log under $stage\appdata" } else { "file=$logFile lines=$(($logText -split "`n").Count) has_process.start=$([bool]($logText -match 'process\.start'))" })

    $diag = Eval-Page 'return JSON.stringify(await window.mygo.call("Desktop.GetDiagnosticLogInfo"))' | ConvertFrom-Json
    Set-Content -Path (Join-Path $stage 'evidence\diagnostic-log-info.json') -Value ($diag | ConvertTo-Json -Depth 6) -Encoding utf8
    $reportedDir = $diag.directory
    $reportedFiles = @($diag.files)
    $sameDir = ($null -ne $logFile) -and ($reportedDir.TrimEnd([char]'\') -eq (Split-Path $logFile -Parent).TrimEnd([char]'\'))
    Add-Check 'diagnostic-log-binding-reads-it' `
      ($sameDir -and $reportedFiles.Count -gt 0) `
      "written=$(if ($null -eq $logFile) { 'none' } else { (Split-Path $logFile -Parent) + '\' + (Split-Path $logFile -Leaf) }) reported_dir=$reportedDir reported_files=$($reportedFiles.Count) same_dir=$sameDir"

    $cleared = Eval-Page 'return JSON.stringify(await window.mygo.call("Desktop.ClearDiagnosticLogs"))'
    Start-Sleep -Milliseconds 300
    $afterClear = Eval-Page 'return JSON.stringify(await window.mygo.call("Desktop.GetDiagnosticLogInfo"))' | ConvertFrom-Json
    $stillThere = ($null -ne $logFile) -and (Test-Path $logFile)
    Set-Content -Path (Join-Path $stage 'evidence\diagnostic-log-after-clear.json') -Value ($afterClear | ConvertTo-Json -Depth 6) -Encoding utf8
    Add-Check 'diagnostic-log-clear-removes-it' `
      (-not $stillThere -and @($afterClear.files).Count -eq 0) `
      "clear_returned=$cleared still_on_disk=$stillThere reported_files_after=$(@($afterClear.files).Count)"

    Write-Host '  ... checking the checkout data/ and the isolated database'
    # 7. The checkout's own data/ is not this run's data root.
    $repoDataAfter = Get-RepoDataDigest
    Set-Content -Path (Join-Path $stage 'evidence\repo-data-after.txt') -Value $repoDataAfter -Encoding utf8
    Add-Check 'repo-data-untouched' ($repoDataAfter -eq $repoDataBefore) `
      "before=$($repoDataBefore.Substring(0, 12)) after=$($repoDataAfter.Substring(0, 12))"

    # No provider check here: the shell journey never starts the backend, so its
    # isolated database does not exist. `provider_calls` is asserted in the
    # business journey, where the worker really ran.
  } finally {
    $null = Stop-Host $ctx 'shell journey end'
    try { Get-HostStderr $ctx | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\shell-host-stderr.log') } catch { $null = $_ }
  }
}

function Invoke-BusinessJourney {
  Write-Host ''
  Write-Host '=== business: shell transport, import, free-learning thread, restart ==='
  $ctx = @{ Socket = $facts.socket; Session = "$Session-business"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  $repoDataBefore = Get-RepoDataDigest
  try {
    $null = Start-Host $ctx
    Open-Session $ctx
    Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame'

    # 1. The shell's own backend lifecycle, as the page calls it.
    $started = Eval-Page 'return JSON.stringify(await window.mygo.call("Desktop.StartBackend"))'
    Add-Action 'start-backend' $started
    Wait-Page '(async()=>{try{const s=await window.mygo.call("Desktop.GetBackendStatus");return s.running===true&&s.healthy===true}catch(e){return false}})()' 'the backend running and healthy' 120000
    $status = Eval-Page 'return JSON.stringify(await window.mygo.call("Desktop.GetBackendStatus"))' | ConvertFrom-Json
    Set-Content -Path (Join-Path $stage 'evidence\backend-status.json') -Value ($status | ConvertTo-Json -Depth 6) -Encoding utf8
    Add-Check 'backend-started-healthy' `
      ($status.running -eq $true -and $status.healthy -eq $true -and $status.controlled_by_desktop -eq $true) `
      "start=$started running=$($status.running) healthy=$($status.healthy) controlled=$($status.controlled_by_desktop) status=$($status.status) pid_message=$($status.message)"

    # 2. A business read over the shell transport (the page's own IPC path).
    $documents = Eval-Page '(async()=>{const r=await window.mygo.call("Desktop.IpcSend","verify-documents",{method:"GET",path:"/api/documents"});return JSON.stringify({status:r.status,body:r.body})})()' | ConvertFrom-Json
    Set-Content -Path (Join-Path $stage 'evidence\api-documents-before.json') -Value $documents.body -Encoding utf8
    Add-Check 'transport-get-documents' ($documents.status -eq 200 -and ($documents.body | ConvertFrom-Json).total -eq 0) `
      "status=$($documents.status) body=$($documents.body)"

    # 3. Import one Markdown file with the payload the page's upload sends.
    $markdown = "# 极限与连续`n`n函数在一点的极限存在，当且仅当左右极限存在且相等。`n`n连续还要求该极限等于函数值。`n"
    $base64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($markdown))
    $uploadScript = @"
(async()=>{const r=await window.mygo.call("Desktop.IpcSend","verify-upload",{method:"POST",path:"/api/documents/upload",form:{file:{name:"limit-continuity.md",contentType:"text/markdown",base64:"$base64"}}});return JSON.stringify({status:r.status,body:r.body})})()
"@
    $upload = Eval-Page $uploadScript | ConvertFrom-Json
    $uploadBody = $upload.body | ConvertFrom-Json
    Set-Content -Path (Join-Path $stage 'evidence\api-upload.json') -Value $upload.body -Encoding utf8
    Add-Check 'import-markdown-through-shell' `
      ($upload.status -eq 200 -and $null -ne $uploadBody.documentId -and $uploadBody.chunkCount -ge 1) `
      "status=$($upload.status) documentId=$($uploadBody.documentId) title=$($uploadBody.title) chunks=$($uploadBody.chunkCount) file=$($uploadBody.fileName)"

    $documentsAfter = (Eval-Page '(async()=>{const r=await window.mygo.call("Desktop.IpcSend","verify-documents-2",{method:"GET",path:"/api/documents"});return JSON.stringify({status:r.status,body:r.body})})()' | ConvertFrom-Json)
    $documentsBody = $documentsAfter.body | ConvertFrom-Json
    Set-Content -Path (Join-Path $stage 'evidence\api-documents-after.json') -Value $documentsAfter.body -Encoding utf8
    Add-Check 'import-read-back-through-transport' `
      ($documentsAfter.status -eq 200 -and $documentsBody.total -eq 1 -and $documentsBody.documents[0].id -eq $uploadBody.documentId) `
      "total=$($documentsBody.total) id=$($documentsBody.documents[0].id) title=$($documentsBody.documents[0].title)"

    # 4. A free-learning thread: the quick-start payload, through the same
    #    transport. No material, no provider.
    $topic = '验证极限与连续的关系'
    $threadScript = @"
(async()=>{const r=await window.mygo.call("Desktop.IpcSend","verify-thread",{method:"POST",path:"/api/study-threads",json:{idempotencyKey:"verify-$Session",title:"极限与连续",problemStatement:"$topic"}});return JSON.stringify({status:r.status,body:r.body})})()
"@
    $created = Eval-Page $threadScript | ConvertFrom-Json
    $threadBody = $created.body | ConvertFrom-Json
    $threadId = $threadBody.bundle.thread.id
    Set-Content -Path (Join-Path $stage 'evidence\api-thread-created.json') -Value $created.body -Encoding utf8
    Add-Check 'free-thread-created' `
      ($created.status -eq 201 -and $null -ne $threadId -and $threadBody.bundle.thread.title -eq '极限与连续' -and $null -eq $threadBody.bundle.thread.sourceRef) `
      "status=$($created.status) thread=$threadId title=$($threadBody.bundle.thread.title) sourceRef=$($threadBody.bundle.thread.sourceRef)"

    $readBack = Eval-Page ('(async()=>{const r=await window.mygo.call("Desktop.IpcSend","verify-thread-get",{method:"GET",path:"/api/study-threads/' + $threadId + '"});return JSON.stringify({status:r.status,body:r.body})})()') | ConvertFrom-Json
    $readBody = $readBack.body | ConvertFrom-Json
    Set-Content -Path (Join-Path $stage 'evidence\api-thread-read.json') -Value $readBack.body -Encoding utf8
    Add-Check 'readback-both-entities' `
      ($readBack.status -eq 200 -and $readBody.thread.id -eq $threadId -and $readBody.thread.title -eq '极限与连续') `
      "status=$($readBack.status) thread=$($readBody.thread.id) title=$($readBody.thread.title) revision=$($readBody.thread.revision)"

    $counts = Get-DbCounts
    Get-ChildItem -Path (Join-Path $pkg 'data') -Recurse -File -ErrorAction SilentlyContinue |
      ForEach-Object { $_.FullName } | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\data-files.txt')
    Set-Content -Path (Join-Path $stage 'evidence\db-counts.json') -Value ($counts | ConvertTo-Json -Depth 4) -Encoding utf8
    Add-Check 'provider-calls-zero' `
      ($null -ne $counts -and $counts['provider_calls'] -eq 0) `
      "counts=$($counts | ConvertTo-Json -Compress)"

    $null = Save-Shot '05-business-before-restart'

    # 5. Restart: new process, same isolated data root, same two facts.
    $stopHow = Stop-Host $ctx 'before restart'
    $null = Start-Host $ctx
    Open-Session $ctx
    Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame after restart'
    # A release host pulls its worker up on the first page load; a business read
    # before that answers BACKEND_EXITED. Wait for the worker instead of sleeping.
    $restartStart = Eval-Page 'return JSON.stringify(await window.mygo.call("Desktop.StartBackend"))'
    Wait-Page '(async()=>{try{const s=await window.mygo.call("Desktop.GetBackendStatus");return s.running===true&&s.healthy===true}catch(e){return false}})()' 'the backend after restart' 120000
    Add-Action 'start-backend-after-restart' $restartStart
    $threadAfter = Eval-Page ('(async()=>{const r=await window.mygo.call("Desktop.IpcSend","verify-thread-get-2",{method:"GET",path:"/api/study-threads/' + $threadId + '"});return JSON.stringify({status:r.status,body:r.body})})()') | ConvertFrom-Json
    $documentsRestart = (Eval-Page '(async()=>{const r=await window.mygo.call("Desktop.IpcSend","verify-documents-3",{method:"GET",path:"/api/documents"});return JSON.stringify({status:r.status,body:r.body})})()' | ConvertFrom-Json)
    $documentsRestartBody = $documentsRestart.body | ConvertFrom-Json
    Set-Content -Path (Join-Path $stage 'evidence\api-thread-after-restart.json') -Value $threadAfter.body -Encoding utf8
    Add-Check 'restart-keeps-documents-and-thread' `
      ($threadAfter.status -eq 200 -and $documentsRestart.status -eq 200 -and $documentsRestartBody.total -eq 1) `
      "closed=$stopHow thread_status=$($threadAfter.status) thread_title=$((($threadAfter.body | ConvertFrom-Json).thread.title)) documents=$($documentsRestartBody.total)"

    # 6. The user-visible half: the page's own data path. This is where the React
    #    page has to reach the worker without this driver calling the binding for
    #    it; a page that shows the unreachable-backend notice fails here.
    $null = Eval-Page 'setTimeout(()=>location.reload(),0); return true'
    Start-Sleep -Milliseconds 1500
    Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame after reload'
    Start-Sleep -Milliseconds 1500
    $bodyText = Eval-Page 'return document.body.innerText.replace(/\s+/g," ")'
    $continueText = Eval-Page '(()=>{const e=document.querySelector("[data-testid=today-continue-list]");return e?e.innerText.replace(/\s+/g," "):""})()'
    $unreachable = [bool]($bodyText -match '无法连接本地后端服务')
    Set-Content -Path (Join-Path $stage 'evidence\page-after-reload.txt') -Value $bodyText -Encoding utf8
    Add-Check 'page-reaches-backend' `
      (-not $unreachable -and $continueText -match '极限与连续') `
      "unreachable_notice=$unreachable continue_list=$($continueText.Substring(0, [Math]::Min(120, $continueText.Length)))"
    $null = Save-Shot '06-page-after-reload'

    $repoDataAfter = Get-RepoDataDigest
    Add-Check 'repo-data-untouched' ($repoDataAfter -eq $repoDataBefore) `
      "before=$($repoDataBefore.Substring(0, 12)) after=$($repoDataAfter.Substring(0, 12))"
  } finally {
    $null = Stop-Host $ctx 'business journey end'
    try { Get-HostStderr $ctx | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\business-host-stderr.log') } catch { $null = $_ }
  }
}

function Invoke-ReleaseJourney {
  Write-Host ''
  Write-Host '=== release: a build without the automation plugin must be refused ==='
  $ctx = @{ Socket = (Join-Path $stage 'release.sock'); Session = "$Session-release"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  try {
    $null = Start-Host $ctx $releaseExe
    # The plugin listens at startup, before the first window. A build without it
    # creates no socket, whether or not MYGO_AUTOMATION is set.
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline -and -not $ctx.Proc.HasExited) {
      if (Test-Path $ctx.Socket) { break }
      Start-Sleep -Milliseconds 200
    }
    $socketPresent = Test-Path $ctx.Socket
    Add-Check 'release-socket-absent' (-not $socketPresent) `
      "socket=$($ctx.Socket) present=$socketPresent exe=$releaseExe"

    # And this driver must fail to attach, naming the reason.
    $failure = ''
    try {
      $null = Open-Session $ctx -SocketWaitMs 8000
      $failure = 'attached'
    } catch {
      $failure = "$_"
    }
    $refused = ($failure -ne 'attached') -and ($failure -match 'never listened') -and ($failure -match [regex]::Escape($ctx.Socket)) -and ($failure -match 'no e2e tag')
    Set-Content -Path (Join-Path $stage 'evidence\release-driver-failure.txt') -Value $failure -Encoding utf8
    $oneLine = ($failure -replace '\s+', ' ').Trim()
    if ($oneLine.Length -gt 400) { $oneLine = $oneLine.Substring(0, 400) }
    Add-Check 'release-driver-refuses-with-reason' $refused "driver_error=$oneLine"
  } finally {
    $null = Stop-Host $ctx 'release journey end'
    try { Get-HostStderr $ctx | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\release-host-stderr.log') } catch { $null = $_ }
  }
}

function Invoke-ParallelJourney {
  Write-Host ''
  Write-Host '=== parallel: two instances, two packages, no interference ==='
  # Two hosts at once, each with its own package (socket, WebView2 profile,
  # APPDATA, data root), its own session name and its own database. The second
  # package is a copy of the first minus its data: exactly what a second
  # operator's run looks like on the same machine.
  $stageB = Join-Path $env:TEMP "zdv-$runId-b"
  $pkgB = Join-Path $stageB 'pkg'
  if (Test-Path $stageB) { Remove-Item -Recurse -Force $stageB }
  $null = New-Item -ItemType Directory -Force $pkgB, (Join-Path $stageB 'evidence')
  foreach ($item in @('dist', 'repo')) {
    Copy-Item (Join-Path $pkg $item) (Join-Path $pkgB $item) -Recurse -Force
  }
  foreach ($item in @('appdata', 'local-appdata', 'cache', 'data', 'automation-state')) {
    $null = New-Item -ItemType Directory -Force (Join-Path $pkgB $item)
  }
  foreach ($item in @('zhifan-desktop.exe', 'mygo-automation.exe')) {
    Copy-Item (Join-Path $pkg $item) (Join-Path $pkgB $item) -Force
  }
  $facts['parallelPackage'] = $pkgB

  $ctxA = @{ Socket = (Join-Path $pkg 'app.sock'); Session = "$Session-parallel-a"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  $ctxB = @{ Socket = (Join-Path $pkgB 'app.sock'); Session = "$Session-parallel-b"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  try {
    $null = Start-Host $ctxA
    Open-Session $ctxA
    $null = Start-Host $ctxB '' $pkgB
    Open-Session $ctxB

    Add-Check 'parallel-two-sockets' ((Test-Path $ctxA.Socket) -and (Test-Path $ctxB.Socket) -and ($ctxA.Socket -ne $ctxB.Socket)) `
      "A=$($ctxA.Socket) B=$($ctxB.Socket) sessions=$($ctxA.Session),$($ctxB.Session)"

    # A writes a thread and starts its backend; B must see neither.
    $script:activeSession = $ctxA.Session
    Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'A workspace'
    $script:activeSession = $ctxA.Session
    $null = Eval-Page 'return JSON.stringify(await window.mygo.call("Desktop.StartBackend"))'
    Wait-Page '(async()=>{try{const s=await window.mygo.call("Desktop.GetBackendStatus");return s.running===true&&s.healthy===true}catch(e){return false}})()' 'A backend running' 120000
    $threadScript = @'
(async()=>{const r=await window.mygo.call("Desktop.IpcSend","parallel-a",{method:"POST",path:"/api/study-threads",json:{idempotencyKey:"parallel-a-__RUN__",title:"并行隔离 A",problemStatement:"只有 A 的线程"}});return JSON.stringify({status:r.status,body:r.body})})()
'@
    $threadScript = $threadScript.Replace('__RUN__', $runId)
    $createdA = (Eval-Page $threadScript) | ConvertFrom-Json
    $threadA = ($createdA.body | ConvertFrom-Json).bundle.thread.id

    $script:activeSession = $ctxB.Session
    Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'B workspace'
    $script:activeSession = $ctxB.Session
    $null = Eval-Page 'return JSON.stringify(await window.mygo.call("Desktop.StartBackend"))'
    Wait-Page '(async()=>{try{const s=await window.mygo.call("Desktop.GetBackendStatus");return s.running===true&&s.healthy===true}catch(e){return false}})()' 'B backend running' 120000

    $script:activeSession = $ctxA.Session
    $listA = (Eval-Page '(async()=>{const r=await window.mygo.call("Desktop.IpcSend","parallel-a-list",{method:"GET",path:"/api/study-threads"});return JSON.stringify({status:r.status,body:r.body})})()') | ConvertFrom-Json
    $threadsA = ($listA.body | ConvertFrom-Json).threads
    $script:activeSession = $ctxB.Session
    $listB = (Eval-Page '(async()=>{const r=await window.mygo.call("Desktop.IpcSend","parallel-b-list",{method:"GET",path:"/api/study-threads"});return JSON.stringify({status:r.status,body:r.body})})()') | ConvertFrom-Json
    $threadsB = ($listB.body | ConvertFrom-Json).threads

    $dbA = Join-Path $pkg 'data\index\zhifan.sqlite3'
    $dbB = Join-Path $pkgB 'data\index\zhifan.sqlite3'
    Set-Content -Path (Join-Path $stage 'evidence\parallel.json') `
      -Value (@{ A = @{ socket = $ctxA.Socket; session = $ctxA.Session; data = (Join-Path $pkg 'data'); threads = $threadsA }; B = @{ socket = $ctxB.Socket; session = $ctxB.Session; data = (Join-Path $pkgB 'data'); threads = $threadsB } } | ConvertTo-Json -Depth 8) -Encoding utf8
    # A's package may already hold what an earlier journey wrote, so the check is
    # "A has this run's thread and B has none", not "A has exactly one".
    $aHasThread = @($threadsA | Where-Object { $_.id -eq $threadA }).Count -eq 1
    Add-Check 'parallel-data-isolated' `
      ($aHasThread -and @($threadsB).Count -eq 0 -and (Test-Path $dbA) -and (Test-Path $dbB) -and ((Get-FileHash $dbA).Hash -ne (Get-FileHash $dbB).Hash)) `
      "A_threads=$(@($threadsA).Count) B_threads=$(@($threadsB).Count) A_has_new_thread=$aHasThread A_db=$(Test-Path $dbA) B_db=$(Test-Path $dbB) A_thread=$threadA"

    $sessionDir = Join-Path $pkg 'local-appdata\mygo\automation'
    $sessionFiles = @(Get-ChildItem -Path $sessionDir -Filter '*.json' -File -ErrorAction SilentlyContinue | ForEach-Object { $_.Name })
    Add-Check 'parallel-sessions-isolated' `
      ($ctxA.Session -ne $ctxB.Session -and $sessionFiles -contains "$($ctxA.Session).json" -and $sessionFiles -contains "$($ctxB.Session).json") `
      "sessions=$($ctxA.Session),$($ctxB.Session) session_files=$($sessionFiles -join ',') dir=$sessionDir"

    $script:activeSession = $ctxA.Session
    $answerA = Eval-Page 'return document.body.innerText.replace(/\s+/g," ").slice(0,60)'
    $script:activeSession = $ctxB.Session
    $answerB = Eval-Page 'return document.body.innerText.replace(/\s+/g," ").slice(0,60)'
    Add-Check 'parallel-both-responsive' ($answerA.Length -gt 10 -and $answerB.Length -gt 10) `
      "A_page=$($answerA) B_page=$($answerB)"
    $null = Save-Shot '07-parallel-a'
  } finally {
    $null = Stop-Host $ctxB 'parallel journey end'
    $null = Stop-Host $ctxA 'parallel journey end'
    try { Get-HostStderr $ctxA | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\parallel-a-stderr.log') } catch { $null = $_ }
    try { Get-HostStderr $ctxB | Set-Content -Encoding utf8 (Join-Path $stageB 'evidence\parallel-b-stderr.log') } catch { $null = $_ }
  }
}

# ---------------------------------------------------------------------------
# Acceptance (#660): the eight paths the four journeys above do not cover.
# ---------------------------------------------------------------------------

# One business request through the shell, as the page sends it.
#
# The answer keeps the three things a check needs apart: whether the promise
# settled at all (`ok`), the HTTP status and body when it did, and the coded
# rejection text (`error`, e.g. `IPC_CANCELLED: …`) when it did not. A business
# refusal is an answer with a status, never a rejection.
function Invoke-AcceptanceIpc {
  param(
    [Parameter(Mandatory)][string]$Id,
    [Parameter(Mandatory)][string]$Method,
    [Parameter(Mandatory)][string]$Path,
    $Json = $null,
    $Form = $null,
    $Query = $null,
    [int]$TimeoutMs = 0
  )
  $request = [ordered]@{ method = $Method; path = $Path }
  if ($null -ne $Json) { $request['json'] = $Json }
  if ($null -ne $Form) { $request['form'] = $Form }
  if ($null -ne $Query) { $request['query'] = $Query }
  if ($TimeoutMs -gt 0) { $request['timeoutMs'] = $TimeoutMs }
  # A call that waits for a model answer outlives the client's own deadline:
  # `eval` waits on the script's promise, and the client closes the connection
  # 30s after its `--timeout`, which is 10s by default and cannot be raised --
  # `eval` accepts no `--timeout` flag. So a slow pack request died at 40s. Past
  # that budget the call is fired and polled instead, and every eval stays short.
  $pageBudget = if ($TimeoutMs -gt 0) { $TimeoutMs } else { 60000 }
  $answer = if ($TimeoutMs -gt 30000) {
    Invoke-PageCallLong 'Desktop.IpcSend' @($Id, $request) -TimeoutMs $pageBudget
  } else {
    Invoke-PageCall 'Desktop.IpcSend' @($Id, $request)
  }
  $settled = [bool](Get-Prop $answer 'ok')
  $status = 0
  $body = ''
  $parsed = $null
  if ($settled) {
    $status = [int](Get-Prop (Get-Prop $answer 'value') 'status')
    $body = [string](Get-Prop (Get-Prop $answer 'value') 'body')
    if ($body -ne '') {
      try { $parsed = $body | ConvertFrom-Json } catch { $parsed = $null }
    }
  }
  return [pscustomobject]@{
    id     = $Id
    ok     = $settled
    status = $status
    body   = $body
    json   = $parsed
    error  = [string](Get-Prop $answer 'error')
  }
}

# The managed preview files in one cache directory.
function Get-PreviewFiles([string]$Directory) {
  if ([string]::IsNullOrEmpty($Directory) -or -not (Test-Path $Directory)) { return @() }
  return @(Get-ChildItem -Path $Directory -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '^zhifan-explainer-[0-9a-f]{32}\.html$' })
}

# Where the shell actually put the preview cache.
#
# `mygo.App.Path(PathCache)` is a fact to measure: the isolated `LOCALAPPDATA` is
# searched first, and the real profile only as a fallback with the app's own
# folder names, so a resolved-by-known-folder path is found rather than assumed
# away. The answer says which of the two it was.
function Find-PreviewDir {
  $hits = @(Get-ChildItem -Path $pkg -Recurse -Directory -Filter 'explainer-preview' -ErrorAction SilentlyContinue)
  if ($hits.Count -gt 0) { return [pscustomobject]@{ path = $hits[0].FullName; root = 'stage' } }
  $realLocal = [Environment]::GetFolderPath('LocalApplicationData')
  foreach ($name in @('知返', 'zhifan-desktop', 'com.redpoq.zhifan')) {
    $candidate = Join-Path $realLocal $name
    if (-not (Test-Path $candidate)) { continue }
    $found = @(Get-ChildItem -Path $candidate -Recurse -Directory -Filter 'explainer-preview' -ErrorAction SilentlyContinue)
    if ($found.Count -gt 0) { return [pscustomobject]@{ path = $found[0].FullName; root = "profile:$candidate" } }
  }
  return [pscustomobject]@{ path = ''; root = 'not-found' }
}

# The worker processes the host started: python children of the host itself.
#
# `proctree` starts the interpreter as the tree's root and adopts it, so the
# worker is a direct child; the empty answer is the fact a stopped backend is
# measured by. Name and command line travel with the id so a check that counts
# them can say what it counted.
function Get-WorkerProcesses($ctx) {
  if ($null -eq $ctx.Proc) { return @() }
  try {
    $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$($ctx.Proc.Id)" -ErrorAction Stop)
  } catch {
    return @()
  }
  return @($children | Where-Object { $_.Name -match '^python' } | ForEach-Object {
      [pscustomobject]@{ pid = [int]$_.ProcessId; name = [string]$_.Name; commandLine = [string]$_.CommandLine }
    })
}

function Get-WorkerProcessIds($ctx) {
  return @(Get-WorkerProcesses $ctx | ForEach-Object { $_.pid })
}

# The eight paths #660 lists and the four journeys above do not cover, one named
# check each, in the order a learner would reach them.
#
# What it drives: the page's own bindings (`Desktop.IpcSend`, `IpcCancel`,
# `StartBackend`, `StopBackend`, `GetBackendStatus`, `OpenGeneratedHtmlPreview`),
# the real Python worker behind them, and read-only SQLite for the rows. Two
# things are deliberately *real* rather than simulated:
#
#   - `OpenGeneratedHtmlPreview` hands the document to the machine's default
#     browser, so a run opens two tabs (the artifact and the retention write).
#     That is the product behaviour, not residue; the driver never closes a
#     browser it did not start as its own process.
#   - the cross-day read-back uses a clock proxy on the *stored due instant*
#     (yesterday), never the machine's clock, and proves it by reopening the
#     host and reading the row again from both the API and the page.
#
# The model is never called: `provider_calls` is asserted to be 0 at the end,
# and the three model-only entries are required to fail by name.
function Invoke-AcceptanceJourney {
  Write-Host ''
  Write-Host '=== acceptance: the eight remaining paths of #660, one named check each ==='
  $ctx = @{ Socket = $facts.socket; Session = "$Session-acceptance"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  $repoDataBefore = Get-RepoDataDigest
  $tag = $runId
  $record = [ordered]@{ session = $ctx.Session; workerPid = 0 }
  $facts['acceptance'] = $record
  try {
    $null = Start-Host $ctx
    Open-Session $ctx
    Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame'
    # The host starts its own worker at launch (`main.go`). Opening a second one
    # here would race that start and leave the loser of the race as an orphaned
    # process inside the job, so this waits for the host's own start and only asks
    # for one when it really did not happen.
    $autoStarted = $true
    try {
      Wait-Page '(async()=>{try{const s=await window.mygo.call("Desktop.GetBackendStatus");return s.running===true&&s.healthy===true}catch(e){return false}})()' 'the backend the host starts on its own' 45000
    } catch {
      $autoStarted = $false
      $null = Invoke-PageCall 'Desktop.StartBackend'
      Wait-Page '(async()=>{try{const s=await window.mygo.call("Desktop.GetBackendStatus");return s.running===true&&s.healthy===true}catch(e){return false}})()' 'the backend running and healthy' 120000
    }
    Add-Action 'acceptance-backend-start' "auto_started=$autoStarted"

    # ------------------------------------------------------------------ 8a --
    # What works with no model at all: the material, its outline and one
    # section's text. Reading is a deterministic capability (DEF-07), so this
    # must not depend on a provider.
    Write-Host '  ... path 8: material, outline and reading with no model'
    $markdown = "# 数列极限`n`n数列收敛：存在一项之后所有项都落在任意给定邻域内。`n`n## 单调有界`n`n单调且有界的数列必有极限，且极限就是上确界。`n"
    $uploadForm = [ordered]@{ file = [ordered]@{ name = 'sequence-limit.md'; contentType = 'text/markdown'; base64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($markdown)) } }
    $upload = Invoke-AcceptanceIpc -Id "acceptance-upload-$tag" -Method 'POST' -Path '/api/documents/upload' -Form $uploadForm
    $documentId = [string](Get-Prop $upload.json 'documentId')
    $documents = Invoke-AcceptanceIpc -Id "acceptance-documents-$tag" -Method 'GET' -Path '/api/documents'
    $outline = Invoke-AcceptanceIpc -Id "acceptance-outline-$tag" -Method 'GET' -Path "/api/documents/$documentId/teaching-outline"
    $sections = @(Get-Prop $outline.json 'sections')
    $sectionKey = ''
    if ($sections.Count -gt 0) { $sectionKey = [string](Get-Prop $sections[0] 'key') }
    $reading = $null
    if ($sectionKey -ne '') {
      $reading = Invoke-AcceptanceIpc -Id "acceptance-reading-$tag" -Method 'GET' -Path "/api/documents/$documentId/reading" -Query @{ section = $sectionKey }
    }
    $blocks = @(Get-Prop (Get-Prop $reading 'json') 'blocks')
    $readingStatus = 0
    if ($null -ne $reading) { $readingStatus = $reading.status }
    Add-Check 'acceptance-nomodel-reading-available' `
      ($upload.status -eq 200 -and $documents.status -eq 200 -and [int](Get-Prop $documents.json 'total') -ge 1 -and $outline.status -eq 200 -and $sections.Count -ge 1 -and $readingStatus -eq 200 -and $blocks.Count -ge 1) `
      "document=$documentId chunks=$(Get-Prop $upload.json 'chunkCount') documents_total=$(Get-Prop $documents.json 'total') | outline status=$($outline.status) sections=$($sections.Count) first='$sectionKey' | reading status=$readingStatus blocks=$($blocks.Count) status_field=$(Get-Prop (Get-Prop $reading 'json') 'status')"
    $record['documentId'] = $documentId
    $record['sectionKey'] = $sectionKey

    # ------------------------------------------------------------------- 4 --
    Write-Host '  ... path 4: note create, edit, read back'
    $noteTitle = "验收笔记 $tag"
    $firstBody = '第一版：极限的 epsilon-delta 定义。'
    $secondBody = '第二版：左右极限存在且相等，并且等于函数值。'
    $noteCreate = Invoke-AcceptanceIpc -Id "acceptance-note-create-$tag" -Method 'POST' -Path '/api/notes' -Json ([ordered]@{ title = $noteTitle; bodyMarkdown = $firstBody; idempotencyKey = "acceptance-note-create-$tag" })
    $noteId = [string](Get-Prop (Get-Prop (Get-Prop $noteCreate 'json') 'note') 'id')
    $noteUpdate = Invoke-AcceptanceIpc -Id "acceptance-note-update-$tag" -Method 'PUT' -Path "/api/notes/$noteId" -Json ([ordered]@{ expectedRevision = 1; idempotencyKey = "acceptance-note-update-$tag"; bodyMarkdown = $secondBody })
    $noteRead = Invoke-AcceptanceIpc -Id "acceptance-note-read-$tag" -Method 'GET' -Path "/api/notes/$noteId"
    $noteRows = Invoke-DbQuery "select revision, body_markdown from note_revisions where note_id = '$noteId' order by revision"
    $readBody = [string](Get-Prop $noteRead.json 'bodyMarkdown')
    $readRevision = [int](Get-Prop $noteRead.json 'revision')
    Add-Check 'acceptance-note-create-edit-readback' `
      ($noteCreate.status -ge 200 -and $noteCreate.status -lt 300 -and $noteUpdate.status -eq 200 -and $noteRead.status -eq 200 -and $readBody -eq $secondBody -and $readRevision -eq 2 -and $noteRows.items.Count -eq 2 -and $noteRows.error -eq '') `
      "note=$noteId create=$($noteCreate.status) update=$($noteUpdate.status) readback=$($noteRead.status) revision=$readRevision body_readback_equals_edit=$($readBody -eq $secondBody) note_revisions=$($noteRows.items.Count) rows=$(($noteRows.items | ForEach-Object { $_.revision }) -join ',') db_error=$($noteRows.error)"
    $record['noteId'] = $noteId

    # ------------------------------------------------------------------- 5 --
    # Cross-day review with a clock proxy: the schedule is written with
    # yesterday as its due instant through the real API, so today's desk has to
    # consider it due without the machine's clock being touched.
    Write-Host '  ... path 5: cross-day review, clock proxy on the due instant'
    $yesterday = (Get-Date).ToUniversalTime().AddDays(-1).ToString('yyyy-MM-ddTHH:mm:ssZ')
    $sessionTitle = "跨天复查 $tag"
    $reviewSession = Invoke-AcceptanceIpc -Id "acceptance-review-session-$tag" -Method 'POST' -Path '/api/review-sessions' -Json ([ordered]@{ scopeKind = 'note'; scope = [ordered]@{ noteId = $noteId; title = $noteTitle }; title = $sessionTitle; idempotencyKey = "acceptance-review-session-$tag" })
    $reviewSessionId = [string](Get-Prop (Get-Prop $reviewSession.json 'session') 'id')
    $schedule = Invoke-AcceptanceIpc -Id "acceptance-review-schedule-$tag" -Method 'POST' -Path "/api/review-sessions/$reviewSessionId/schedules" -Json ([ordered]@{ dueAt = $yesterday; dedupeKey = "acceptance-review-schedule-$tag" })
    $scheduleId = [string](Get-Prop (Get-Prop $schedule.json 'schedule') 'id')
    $todayChecks = Invoke-AcceptanceIpc -Id "acceptance-today-checks-$tag" -Method 'GET' -Path '/api/review/today-checks' -Query @{ limit = '50' }
    $checkItems = @(Get-Prop $todayChecks.json 'items')
    $mine = @($checkItems | Where-Object { [string](Get-Prop $_ 'scheduleId') -eq $scheduleId })
    $dueStatus = ''
    if ($mine.Count -gt 0) { $dueStatus = [string](Get-Prop $mine[0] 'dueStatus') }
    # The stored text is compared inside SQL and printed bracketed: PowerShell's
    # ConvertFrom-Json turns an ISO instant into a DateTime, so a string compare in
    # the driver would be comparing two different formatting choices, not the fact.
    $scheduleRows = Invoke-DbQuery "select id, '[' || due_at || ']' as due_at_text, '[' || state || ']' as state_text, due_at = '$yesterday' as due_at_exact from review_schedules where id = '$scheduleId'"
    $storedDue = ''
    $storedState = ''
    $storedExact = 0
    if ($scheduleRows.items.Count -eq 1) {
      $storedDue = [string]$scheduleRows.items[0].due_at_text
      $storedState = [string]$scheduleRows.items[0].state_text
      $storedExact = [int]$scheduleRows.items[0].due_at_exact
    }
    Add-Check 'acceptance-review-clock-proxy-scheduled' `
      ($reviewSession.status -ge 200 -and $reviewSession.status -lt 300 -and $schedule.status -eq 200 -and $scheduleId -ne '' -and $todayChecks.status -eq 200 -and $mine.Count -eq 1 -and $dueStatus -eq 'due' -and $storedExact -eq 1 -and $storedState -eq '[scheduled]') `
      "session=$reviewSessionId($($reviewSession.status)) schedule=$scheduleId($($schedule.status)) dueAt_sent=$yesterday dueAt_stored=$storedDue stored_equals_sent=$($storedExact -eq 1) state=$storedState today_checks=$($checkItems.Count) mine=$($mine.Count) dueStatus=$dueStatus"
    $record['reviewSessionId'] = $reviewSessionId
    $record['scheduleId'] = $scheduleId
    $record['dueAt'] = $yesterday

    # Reopen the host: same data root, new process, the page's own fetch. The
    # due check has to be there because it is stored, not because the window
    # that wrote it still holds it.
    Write-Host '  ... path 5: reopening the host, reading the due check again'
    $stopHow = Stop-Host $ctx 'before the cross-day read-back'
    $null = Start-Host $ctx
    Open-Session $ctx
    Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame after restart'
    $autoStartedAfterRestart = $true
    try {
      Wait-Page '(async()=>{try{const s=await window.mygo.call("Desktop.GetBackendStatus");return s.running===true&&s.healthy===true}catch(e){return false}})()' 'the backend after restart' 45000
    } catch {
      $autoStartedAfterRestart = $false
      $null = Invoke-PageCall 'Desktop.StartBackend'
      Wait-Page '(async()=>{try{const s=await window.mygo.call("Desktop.GetBackendStatus");return s.running===true&&s.healthy===true}catch(e){return false}})()' 'the backend running and healthy after restart' 120000
    }
    Add-Action 'acceptance-restart' "closed=$stopHow auto_started=$autoStartedAfterRestart"
    # The desk fetches on mount, and the mount happened before the worker was
    # ready; reload once so the page's own read runs against a live backend
    # (the same step `business` takes before reading the page's data).
    $null = Eval-Page 'setTimeout(()=>location.reload(),0); return true'
    Start-Sleep -Milliseconds 1500
    Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame after reload'
    $checksAfterRestart = Invoke-AcceptanceIpc -Id "acceptance-today-checks-2-$tag" -Method 'GET' -Path '/api/review/today-checks' -Query @{ limit = '50' }
    $itemsAfterRestart = @(Get-Prop $checksAfterRestart.json 'items')
    $mineAfterRestart = @($itemsAfterRestart | Where-Object { [string](Get-Prop $_ 'scheduleId') -eq $scheduleId })
    $dueAfterRestart = ''
    if ($mineAfterRestart.Count -eq 1) { $dueAfterRestart = [string](Get-Prop $mineAfterRestart[0] 'dueStatus') }
    # The desk is the user-visible half: the row has to be on the page with the
    # due label today, not merely present in the response.
    $pageRow = ''
    $pageDeadline = (Get-Date).AddSeconds(45)
    while ((Get-Date) -lt $pageDeadline) {
      $pageRow = Eval-Page '(()=>{const s=document.querySelector("[data-testid=today-check-status][data-due-status=due]");if(!s)return "";const li=s.closest("li");return (li?li.innerText:"").replace(/\s+/g," ").trim()})()'
      if ($pageRow -ne '') { break }
      Start-Sleep -Milliseconds 500
    }
    $deskState = Eval-Page '(()=>{const e=document.querySelector("[data-testid=today-check-error]");const m=document.querySelector("[data-testid=today-check-empty]");const l=document.querySelector("[data-testid=today-check-list]");return "error=[" + (e?e.innerText.replace(/\s+/g," "):"") + "] empty=[" + (m?m.innerText:"") + "] list=[" + (l?l.innerText.replace(/\s+/g," "):"") + "]"})()'
    if ($pageRow -ne '') {
      Set-Content -Path (Join-Path $stage 'evidence\today-check-row.txt') -Value $pageRow -Encoding utf8
    }
    $null = Save-Shot '08-acceptance-today'
    Add-Check 'acceptance-review-due-after-restart' `
      ($checksAfterRestart.status -eq 200 -and $mineAfterRestart.Count -eq 1 -and $dueAfterRestart -eq 'due' -and $pageRow.Contains($sessionTitle)) `
      "closed=$stopHow auto_started=$autoStartedAfterRestart api_status=$($checksAfterRestart.status) items=$($itemsAfterRestart.Count) mine=$($mineAfterRestart.Count) dueStatus=$dueAfterRestart page_row=[$pageRow] page_shows_title=$($pageRow.Contains($sessionTitle)) desk=$deskState"

    # ------------------------------------------------------------------- 1 --
    # The coach conversation's own record. Two turns are appended through the
    # thread's checkpoint command, and the second one names what the first said;
    # reading the bundle back has to show both, in order, with the context. The
    # model's own reply is L3 (agent/runs needs a provider, see the gate below).
    Write-Host '  ... path 1: two coach turns persisted, the second reading the first'
    $threadCreate = Invoke-AcceptanceIpc -Id "acceptance-thread-$tag" -Method 'POST' -Path '/api/study-threads' -Json ([ordered]@{ idempotencyKey = "acceptance-thread-$tag"; title = "教练连续对话 $tag"; problemStatement = '验证两轮经过的上下文能读回' })
    $threadId = [string](Get-Prop (Get-Prop (Get-Prop $threadCreate.json 'bundle') 'thread') 'id')
    $threadRevision = [int](Get-Prop (Get-Prop (Get-Prop $threadCreate.json 'bundle') 'thread') 'revision')
    $turnOneQuote = '我认为极限只要求函数值接近，不要求相等。'
    $turnTwoQuote = '修正：连续要求极限存在且等于函数值。'
    $turnTwoSummary = "承接第一轮（$turnOneQuote）：连续比极限多一个条件。"
    $turnOne = Invoke-AcceptanceIpc -Id "acceptance-turn-1-$tag" -Method 'POST' -Path "/api/study-threads/$threadId/checkpoints" -Json ([ordered]@{ idempotencyKey = "acceptance-turn-1-$tag"; expectedThreadRevision = $threadRevision; entryKind = 'learning_record'; learnerQuote = $turnOneQuote; checkpointSummary = '第一轮：区分极限与连续'; nextAction = '举一个极限存在但不连续的例子' })
    $turnOneRevision = [int](Get-Prop (Get-Prop $turnOne.json 'thread') 'revision')
    $turnTwo = Invoke-AcceptanceIpc -Id "acceptance-turn-2-$tag" -Method 'POST' -Path "/api/study-threads/$threadId/checkpoints" -Json ([ordered]@{ idempotencyKey = "acceptance-turn-2-$tag"; expectedThreadRevision = $turnOneRevision; entryKind = 'correction'; learnerQuote = $turnTwoQuote; checkpointSummary = $turnTwoSummary; nextAction = '回到第一轮的例子上判断连续性' })
    $bundle = Invoke-AcceptanceIpc -Id "acceptance-thread-read-$tag" -Method 'GET' -Path "/api/study-threads/$threadId"
    $checkpoints = @(Get-Prop $bundle.json 'checkpoints')
    # The bundle lists the newest turn first, so the order is rebuilt from the
    # sequence number each row carries: a check about "both turns, in order" must
    # read the order the rows declare, not the order one endpoint happens to use.
    $kindBySequence = @{}
    $secondSummary = ''
    foreach ($point in $checkpoints) {
      $sequence = [string](Get-Prop $point 'sequence')
      $kindBySequence[$sequence] = [string](Get-Prop $point 'entryKind')
      if ($sequence -eq '2') { $secondSummary = [string](Get-Prop $point 'checkpointSummary') }
    }
    $chain = (@('1', '2') | ForEach-Object { "$_`:$($kindBySequence[$_])" }) -join ','
    $checkpointRows = Invoke-DbQuery "select sequence, entry_kind, learner_quote from study_thread_checkpoints where thread_id = '$threadId' order by sequence"
    $dbChain = (@($checkpointRows.items | ForEach-Object { "$($_.sequence)`:$($_.entry_kind)" })) -join ','
    $contextCarried = ($secondSummary.Length -gt 0) -and ($secondSummary.Contains($turnOneQuote) -or $secondSummary.Contains('第一轮'))
    Add-Check 'acceptance-coach-two-turn-context' `
      ($threadCreate.status -ge 200 -and $threadCreate.status -lt 300 -and $turnOne.status -eq 200 -and $turnTwo.status -eq 200 -and $bundle.status -eq 200 -and $checkpoints.Count -eq 2 -and $chain -eq '1:learning_record,2:correction' -and $contextCarried -and $dbChain -eq '1:learning_record,2:correction') `
      "thread=$threadId revision=$threadRevision->$turnOneRevision->$([int](Get-Prop (Get-Prop $turnTwo.json 'thread') 'revision')) turns: record=$($turnOne.status) correction=$($turnTwo.status) bundle=$($bundle.status) checkpoints=$($checkpoints.Count) chain=$chain db_chain=$dbChain second_summary_carries_first=$contextCarried"
    $record['threadId'] = $threadId

    # ------------------------------------------------------------------- 2 --
    # Hitting a question, judging it and reading the commentary back without a
    # model: the manual prompt has no frozen standard, so the verdict is the
    # rule's own `not_judged` / `no_frozen_rubric`, and it is recorded with the
    # answer instead of being guessed.
    Write-Host '  ... path 2: ask, judge, read back (no model path)'
    $challengeRevision = [int](Get-Prop (Get-Prop $turnTwo.json 'thread') 'revision')
    $promptBody = '用一句话说明：数列收敛为什么只由尾部决定？'
    $challenge = Invoke-AcceptanceIpc -Id "acceptance-challenge-$tag" -Method 'POST' -Path "/api/study-threads/$threadId/challenges" -Json ([ordered]@{ idempotencyKey = "acceptance-challenge-$tag"; expectedThreadRevision = $challengeRevision; mode = 'manual'; promptBody = $promptBody })
    $promptId = [string](Get-Prop (Get-Prop $challenge.json 'challenge') 'promptId')
    $answerText = '因为有限项的最大最小不会改变尾部是否落在邻域内。'
    $submission = $null
    if ($promptId -ne '') {
      $submission = Invoke-AcceptanceIpc -Id "acceptance-submit-$tag" -Method 'POST' -Path "/api/study-threads/$threadId/challenges/$promptId/submit" -Json ([ordered]@{ idempotencyKey = "acceptance-submit-$tag"; answerText = $answerText })
    }
    $snapshot = $null
    if ($promptId -ne '') {
      $snapshot = Invoke-AcceptanceIpc -Id "acceptance-snapshot-$tag" -Method 'GET' -Path "/api/study-threads/$threadId/challenges/$promptId"
    }
    $verdict = Get-Prop (Get-Prop (Get-Prop $submission 'json') 'submission') 'formalJudgement'
    $verdictReason = [string](Get-Prop $verdict 'reason')
    $verdictSource = [string](Get-Prop $verdict 'source')
    $verdictResult = [string](Get-Prop $verdict 'result')
    $responseRows = Invoke-DbQuery "select id, body, hint_used, source_type from review_session_responses where session_id = (select id from review_sessions where id = (select review_session_id from study_thread_challenges where thread_id = '$threadId'))"
    $challengeRows = Invoke-DbQuery "select id, state, prompt_id from study_thread_challenges where thread_id = '$threadId'"
    $resultCheckpoints = Invoke-DbQuery "select id, entry_kind, review_session_id, response_id from study_thread_checkpoints where thread_id = '$threadId' and entry_kind = 'challenge_result'"
    $answerStored = $false
    foreach ($row in $responseRows.items) { if ([string]$row.body -eq $answerText) { $answerStored = $true } }
    $submitStatus = 0
    if ($null -ne $submission) { $submitStatus = $submission.status }
    $snapshotStatus = 0
    if ($null -ne $snapshot) { $snapshotStatus = $snapshot.status }
    $challengeState = 'none'
    if ($challengeRows.items.Count -eq 1) { $challengeState = [string]$challengeRows.items[0].state }
    Add-Check 'acceptance-practice-manual-verdict' `
      ($challenge.status -ge 200 -and $challenge.status -lt 300 -and $promptId -ne '' -and $submitStatus -eq 200 -and $snapshotStatus -eq 200 -and $verdictResult -eq 'unknown' -and $verdictSource -eq 'not_judged' -and $verdictReason -eq 'no_frozen_rubric' -and $answerStored -and $challengeRows.items.Count -eq 1 -and $challengeState -eq 'submitted' -and $resultCheckpoints.items.Count -eq 1) `
      "challenge=$($challenge.status) challenge_error=$($challenge.error) prompt=$promptId submit=$submitStatus snapshot=$snapshotStatus verdict=result:$verdictResult/source:$verdictSource/reason:$verdictReason answer_in_db=$answerStored db_responses=$($responseRows.items.Count) challenge_state=$challengeState result_checkpoints=$($resultCheckpoints.items.Count)"
    $record['promptId'] = $promptId

    # ------------------------------------------------------------------- 3 --
    # The generated-diagram hand-off: a content-addressed file in the app's own
    # cache, with the shell's CSP, and the four bounds the renderer-facing
    # contract names.
    Write-Host '  ... path 3: generated html preview (artifact, untrusted page, bounds)'
    $previewHtml = @(
      '<!doctype html>',
      '<html lang="zh-CN">',
      '<head>',
      '<meta charset="utf-8">',
      '<title>学习线程图解</title>',
      '<style>body{margin:0;padding:24px;font-family:serif;color:#1a1a1a}</style>',
      '</head>',
      '<body>',
      '<main class="page">',
      '<h1>数列极限</h1>',
      '<p>单调且有界的数列必有极限。</p>',
      '</main>',
      '</body>',
      '</html>'
    ) -join "`n"
    $preview = Invoke-PageCall 'Desktop.OpenGeneratedHtmlPreview' @($previewHtml)
    $previewName = [string](Get-Prop (Get-Prop $preview 'value') 'fileName')
    $previewBytes = [int](Get-Prop (Get-Prop $preview 'value') 'bytes')
    $previewDir = Find-PreviewDir
    $record['previewDir'] = $previewDir.path
    $record['previewRoot'] = $previewDir.root
    $previewPath = ''
    if ($previewDir.path -ne '' -and $previewName -ne '') { $previewPath = Join-Path $previewDir.path $previewName }
    $storedHash = ''
    $storedLength = 0
    if ($previewPath -ne '' -and (Test-Path $previewPath)) {
      $storedHash = (Get-FileHash -Algorithm SHA256 -Path $previewPath).Hash.ToLower().Substring(0, 32)
      $storedLength = (Get-Item $previewPath).Length
    }
    $nameDigest = ''
    if ($previewName -match '^zhifan-explainer-([0-9a-f]{32})\.html$') { $nameDigest = $Matches[1] }
    $managedAfterFirst = @(Get-PreviewFiles $previewDir.path)
    Add-Check 'acceptance-preview-artifact' `
      ([bool](Get-Prop $preview 'ok') -and $previewName -ne '' -and $previewBytes -gt 0 -and $nameDigest -ne '' -and $nameDigest -eq $storedHash -and $storedLength -eq $previewBytes -and $managedAfterFirst.Count -eq 1) `
      "binding_ok=$([bool](Get-Prop $preview 'ok')) fileName=$previewName bytes=$previewBytes stored_bytes=$storedLength name_digest=$nameDigest file_sha256_32=$storedHash dir=$($previewDir.path) root=$($previewDir.root) managed_files=$($managedAfterFirst.Count) error=$(Get-Prop $preview 'error')"

    # The page the user's browser opens is the Only-Text shape: the CSP meta is
    # the shell's own and comes first, and nothing in the document can run code
    # or fetch a remote resource. No Go binding exists on a `file://` page, so
    # "cannot call Go" is the absence of script plus the policy that would block
    # it if one ever appeared.
    $storedText = ''
    if ($previewPath -ne '' -and (Test-Path $previewPath)) { $storedText = Get-Content -Path $previewPath -Raw }
    $cspOk = $storedText -match '(?s)<head[^>]*>\s*<meta http-equiv="Content-Security-Policy" content="default-src ''none''; style-src ''unsafe-inline''; form-action ''none''; base-uri ''none''" />'
    $noScript = -not ($storedText -match '(?i)<script')
    $noRemote = -not ($storedText -match '(?i)https?://')
    if ($storedText -ne '') { Copy-Item $previewPath (Join-Path $stage 'evidence\preview-artifact.html') -Force }
    Add-Check 'acceptance-preview-untrusted' `
      ($cspOk -and $noScript -and $noRemote -and $storedText.Length -gt 0) `
      "csp_meta_first=$cspOk has_script=$(-not $noScript) has_remote_url=$(-not $noRemote) bytes=$($storedText.Length) head_head=$(($storedText -split "`n" | Select-Object -Skip 2 -First 2) -join ' | ')"

    # The bounds: an empty document, one over 4 MiB, and one that is not the
    # app's own template shape are refused by name, and a refused preview writes
    # no file. Retention keeps at most 8 managed files: eight managed names with
    # older timestamps plus this write is nine, so exactly the oldest goes.
    $filesBeforeBounds = @(Get-PreviewFiles $previewDir.path).Count
    $emptyAnswer = Invoke-PageCall 'Desktop.OpenGeneratedHtmlPreview' @('')
    # The 4 MiB refusal is measured on a document built in the page: sending 4 MiB
    # of `x` through the socket would measure the frame limit, not the preview's.
    $largeCode = Eval-Page 'return await (async () => { try { await window.mygo.call("Desktop.OpenGeneratedHtmlPreview", "x".repeat(4194305)); return "NO_ERROR"; } catch (e) { return String((e && e.message) || e); } })();'
    $foreignHtml = '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>外来</title></head><body><main><h1>外来脚本</h1><script>alert(1)</script></main></body></html>'
    $foreignAnswer = Invoke-PageCall 'Desktop.OpenGeneratedHtmlPreview' @($foreignHtml)
    $filesAfterBounds = @(Get-PreviewFiles $previewDir.path).Count
    $seedNames = @()
    if ($previewDir.path -ne '') {
      for ($i = 0; $i -lt 8; $i++) {
        $seedName = 'zhifan-explainer-' + [guid]::NewGuid().ToString('N').Substring(0, 32) + '.html'
        $seedPath = Join-Path $previewDir.path $seedName
        Set-Content -Path $seedPath -Value ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>seed ' + $i + '</title></head><body><main><p>seed</p></main></body></html>') -Encoding utf8
        (Get-Item $seedPath).LastWriteTimeUtc = (Get-Date).ToUniversalTime().AddMinutes(-10 + $i)
        $seedNames += $seedName
      }
    }
    $retentionAnswer = Invoke-PageCall 'Desktop.OpenGeneratedHtmlPreview' @($previewHtml)
    $filesAfterRetention = @(Get-PreviewFiles $previewDir.path)
    $retentionNames = @($filesAfterRetention | ForEach-Object { $_.Name })
    $oldestSeed = if ($seedNames.Count -gt 0) { $seedNames[0] } else { '' }
    $oldestGone = ($oldestSeed -ne '') -and ($retentionNames -notcontains $oldestSeed)
    $keptArtifact = $retentionNames -contains $previewName
    $emptyCode = ([string](Get-Prop $emptyAnswer 'error'))
    $foreignCode = ([string](Get-Prop $foreignAnswer 'error'))
    Add-Check 'acceptance-preview-bounds' `
      ($emptyCode -match '^EXPLAINER_HTML_EMPTY' -and $largeCode -match '^EXPLAINER_HTML_TOO_LARGE' -and $foreignCode -match '^EXPLAINER_HTML_NOT_GENERATED' -and $filesBeforeBounds -eq $filesAfterBounds -and $filesAfterRetention.Count -eq 8 -and $oldestGone -and $keptArtifact -and [bool](Get-Prop $retentionAnswer 'ok')) `
      "empty=$($emptyCode.Split(':')[0]) too_large=$($largeCode.Split(':')[0]) foreign=$($foreignCode.Split(':')[0]) refused_wrote_nothing=$($filesBeforeBounds -eq $filesAfterBounds)(count=$filesAfterBounds) retention_managed=$($filesAfterRetention.Count) oldest_seed_pruned=$oldestGone artifact_kept=$keptArtifact"

    # ------------------------------------------------------------------- 6 --
    # Cancelling a request. The same id is sent and withdrawn from the page; the
    # code the page receives has to be `IPC_CANCELLED` and not the catch-all, and
    # the shell must stay usable afterwards. A request that finishes before the
    # cancel is retried at the next delay, and the delay that lost the race is
    # reported instead of hidden.
    Write-Host '  ... path 6: ipcSend then ipcCancel answers IPC_CANCELLED'
    $cancelScript = @(
      "const _doc = '$documentId';",
      'return await (async () => {',
      '  const attempts = [];',
      '  for (const delay of [0, 1, 2, 4, 8, 16, 32, 64]) {',
      '    const id = "acceptance-cancel-inflight-" + delay;',
      '    const started = performance.now();',
      '    const pending = window.mygo.call("Desktop.IpcSend", id, { method: "POST", path: "/api/documents/" + _doc + "/reprocess" });',
      '    await new Promise((resolve) => setTimeout(resolve, delay));',
      '    await window.mygo.call("Desktop.IpcCancel", id);',
      '    let outcome;',
      '    try { const result = await pending; outcome = { status: result.status }; }',
      '    catch (e) { outcome = { error: String((e && e.message) || e) }; }',
      '    attempts.push({ delay: delay, elapsedMs: Math.round(performance.now() - started), outcome: outcome });',
      '    if (outcome.error && outcome.error.indexOf("IPC_CANCELLED") === 0) break;',
      '    await new Promise((resolve) => setTimeout(resolve, 250));',
      '  }',
      '  return JSON.stringify(attempts);',
      '})();'
    ) -join "`n"
    $cancelRaw = Eval-Page $cancelScript
    $cancelAttempts = @()
    try { $cancelAttempts = @($cancelRaw | ConvertFrom-Json) } catch { $cancelAttempts = @() }
    $cancelled = $null
    foreach ($attempt in $cancelAttempts) {
      $text = [string](Get-Prop (Get-Prop $attempt 'outcome') 'error')
      if ($text -like 'IPC_CANCELLED*') { $cancelled = $attempt; break }
    }
    $notInternal = $true
    $notExited = $true
    foreach ($attempt in $cancelAttempts) {
      $text = [string](Get-Prop (Get-Prop $attempt 'outcome') 'error')
      if ($text -like '*DESKTOP_INTERNAL*' -or $text -like '*IPC_INTERNAL*') { $notInternal = $false }
      if ($text -like '*BACKEND_EXITED*') { $notExited = $false }
    }
    $cancelDetail = ($cancelAttempts | ForEach-Object { "delay=$($_.delay)($($_.elapsedMs)ms)->$(if ([string](Get-Prop $_.outcome 'error') -ne '') { [string](Get-Prop $_.outcome 'error') } else { 'status=' + [string](Get-Prop $_.outcome 'status') })" }) -join '; '
    Add-Check 'acceptance-cancel-inflight-code' `
      ($null -ne $cancelled -and $notInternal -and $notExited) `
      "attempts=$($cancelAttempts.Count) expected_delay=$(if ($null -ne $cancelled) { $cancelled.delay } else { 'none' }) outcome=[$cancelDetail] no_internal_code=$notInternal no_backend_exited=$notExited"

    $afterCancel = Invoke-AcceptanceIpc -Id "acceptance-after-cancel-$tag" -Method 'GET' -Path '/api/documents'
    $workersAfterCancel = @(Get-WorkerProcesses $ctx)
    $providerRows = Invoke-DbQuery 'select count(*) as n from provider_calls'
    $providerCount = -1
    if ($providerRows.items.Count -eq 1) { $providerCount = [int]$providerRows.items[0].n }
    Add-Check 'acceptance-cancel-no-residue' `
      ($afterCancel.status -eq 200 -and $workersAfterCancel.Count -ge 1 -and $providerCount -eq 0) `
      "next_call_status=$($afterCancel.status) next_call_error=$($afterCancel.error) workers=$($workersAfterCancel.Count) [$(($workersAfterCancel | ForEach-Object { "$($_.pid):$($_.name)" }) -join ', ')] provider_calls=$providerCount"

    # ------------------------------------------------------------------- 7 --
    # The backend's own failure and recovery: kill the worker process, read what
    # the shell reports, and start it again from the page.
    Write-Host '  ... path 7: kill the worker, read the failure, start it again'
    $workers = @(Get-WorkerProcessIds $ctx)
    $killedPid = 0
    if ($workers.Count -ge 1) {
      $killedPid = $workers[0]
      foreach ($workerPid in $workers) { Stop-Process -Id $workerPid -Force -ErrorAction SilentlyContinue }
    }
    $record['workerPid'] = $killedPid
    Add-Action 'kill-worker' "pids=$($workers -join ',')"
    $exitedObserved = $false
    if ($killedPid -ne 0) {
      $deadline = (Get-Date).AddSeconds(30)
      while ((Get-Date) -lt $deadline) {
        $status = Invoke-PageCall 'Desktop.GetBackendStatus'
        $value = Get-Prop $status 'value'
        if ([bool](Get-Prop $status 'ok') -and [bool](Get-Prop $value 'has_child') -eq $false -and [bool](Get-Prop $value 'running') -eq $false) { $exitedObserved = $true; break }
        Start-Sleep -Milliseconds 200
      }
    }
    $statusAfterKill = Invoke-PageCall 'Desktop.GetBackendStatus'
    $statusValue = Get-Prop $statusAfterKill 'value'
    $callAfterKill = Invoke-AcceptanceIpc -Id "acceptance-after-exit-$tag" -Method 'GET' -Path '/api/documents'
    $exitedCode = $callAfterKill.error
    Add-Check 'acceptance-backend-exit-observed' `
      ($killedPid -ne 0 -and $exitedObserved -and -not $callAfterKill.ok -and $exitedCode -like 'BACKEND_EXITED*') `
      "killed_pid=$killedPid observed_has_child_false=$exitedObserved status=$(Get-Prop $statusValue 'status') running=$(Get-Prop $statusValue 'running') has_child=$(Get-Prop $statusValue 'has_child') healthy=$(Get-Prop $statusValue 'healthy') call_settled=$($callAfterKill.ok) call_status=$($callAfterKill.status) call_code=[$exitedCode]"

    # The second half of the path: a start after the exit has to bring the shell
    # back. `StartBackend` is what the page's own retry calls, so it is measured
    # on its own first; only then does the driver stop and start, which is what
    # the settings-side lifecycle offers.
    $restartStart = Invoke-PageCall 'Desktop.StartBackend'
    $startAloneRecovered = $false
    $startDeadline = (Get-Date).AddSeconds(25)
    while ((Get-Date) -lt $startDeadline) {
      $probe = Get-Prop (Invoke-PageCall 'Desktop.GetBackendStatus') 'value'
      if ([bool](Get-Prop $probe 'running') -and [bool](Get-Prop $probe 'healthy')) { $startAloneRecovered = $true; break }
      Start-Sleep -Milliseconds 400
    }
    $startAloneStatus = Get-Prop (Invoke-PageCall 'Desktop.GetBackendStatus') 'value'
    $startAloneWorkers = @(Get-WorkerProcessIds $ctx)
    Add-Check 'acceptance-backend-start-after-exit' $startAloneRecovered `
      "StartBackend answered [$(Get-Prop $restartStart 'value')] $(Get-Prop $restartStart 'error'); after 25s: status=$(Get-Prop $startAloneStatus 'status') running=$(Get-Prop $startAloneStatus 'running') healthy=$(Get-Prop $startAloneStatus 'healthy') has_child=$(Get-Prop $startAloneStatus 'has_child') message=$(Get-Prop $startAloneStatus 'message') workers=[$($startAloneWorkers -join ',')] -- the shell keeps the exited worker's session in its slot (desktop/backend.go Start returns 'already running' when m.session != nil), so the page retry in AppStartupGate cannot recover; StopBackend+StartBackend can (next check)"

    $stopBackend = Invoke-PageCall 'Desktop.StopBackend'
    $restartAgain = Invoke-PageCall 'Desktop.StartBackend'
    Wait-Page '(async()=>{try{const s=await window.mygo.call("Desktop.GetBackendStatus");return s.running===true&&s.healthy===true}catch(e){return false}})()' 'the backend healthy again after the worker was killed' 120000
    $statusRecovered = Invoke-PageCall 'Desktop.GetBackendStatus'
    $recoveredValue = Get-Prop $statusRecovered 'value'
    $workersRecovered = @(Get-WorkerProcessIds $ctx)
    $readAfterRecovery = Invoke-AcceptanceIpc -Id "acceptance-after-recovery-$tag" -Method 'GET' -Path '/api/documents'
    $newPid = if ($workersRecovered.Count -ge 1) { $workersRecovered[0] } else { 0 }
    Add-Check 'acceptance-backend-restart-healthy' `
      ($stopBackend.ok -and $restartAgain.ok -and [bool](Get-Prop $recoveredValue 'running') -and [bool](Get-Prop $recoveredValue 'healthy') -and [bool](Get-Prop $recoveredValue 'has_child') -and $newPid -ne 0 -and $newPid -ne $killedPid -and $readAfterRecovery.status -eq 200) `
      "stop=[$(Get-Prop $stopBackend 'value')] start=[$(Get-Prop $restartAgain 'value')] status=$(Get-Prop $recoveredValue 'status') running=$(Get-Prop $recoveredValue 'running') healthy=$(Get-Prop $recoveredValue 'healthy') worker_pid=$killedPid->$newPid business_after=$($readAfterRecovery.status)"
    $record['workerPid'] = $newPid

    # ------------------------------------------------------------------ 8b --
    # The other half of DEF-07: everything that needs a model fails by name
    # instead of silently returning nothing, and nothing reached a provider.
    Write-Host '  ... path 8: model-only entries fail by name, provider_calls stays 0'
    $runAttempt = Invoke-AcceptanceIpc -Id "acceptance-model-run-$tag" -Method 'POST' -Path '/api/agent/runs' -Json ([ordered]@{ input = '请解释数列极限'; runtimeKind = 'dsh' })
    $feedbackAttempt = $null
    if ($promptId -ne '') {
      $feedbackAttempt = Invoke-AcceptanceIpc -Id "acceptance-model-feedback-$tag" -Method 'POST' -Path "/api/study-threads/$threadId/challenges/$promptId/feedback"
    }
    # A model-mode prompt is the third entry: the generator is asked for a
    # question and the missing model is reported before anything is written.
    $revisionAfterSubmit = [int](Get-Prop (Get-Prop (Get-Prop $submission 'json') 'thread') 'revision')
    $modelChallenge = Invoke-AcceptanceIpc -Id "acceptance-model-challenge-$tag" -Method 'POST' -Path "/api/study-threads/$threadId/challenges" -Json ([ordered]@{ idempotencyKey = "acceptance-model-challenge-$tag"; expectedThreadRevision = $revisionAfterSubmit; mode = 'model' })
    $codeOf = {
      param($answer)
      $detail = Get-Prop (Get-Prop $answer 'json') 'detail'
      $code = [string](Get-Prop $detail 'code')
      if ($code -eq '') { $code = [string](Get-Prop (Get-Prop $answer 'json') 'code') }
      return $code
    }
    $runCode = & $codeOf $runAttempt
    $feedbackCode = & $codeOf $feedbackAttempt
    $challengeCode = & $codeOf $modelChallenge
    $feedbackStatus = 0
    if ($null -ne $feedbackAttempt) { $feedbackStatus = $feedbackAttempt.status }
    # The set is the frozen model vocabulary the error tables name; a code inside
    # it means the entry said which capability is missing, which is what DEF-07
    # asks for. A 200, an empty answer or a silent default would all fail here.
    $modelCodes = Get-ModelRefusalCodes
    $finalProviderRows = Invoke-DbQuery 'select count(*) as n from provider_calls'
    $finalProvider = -1
    if ($finalProviderRows.items.Count -eq 1) { $finalProvider = [int]$finalProviderRows.items[0].n }
    $allNamed = ($modelCodes -contains $runCode) -and ($modelCodes -contains $feedbackCode) -and ($modelCodes -contains $challengeCode)
    Add-Check 'acceptance-nomodel-model-gate' `
      ($runAttempt.status -eq 503 -and $feedbackStatus -eq 503 -and $modelChallenge.status -eq 503 -and $allNamed -and $finalProvider -eq 0) `
      "agent/runs=$($runAttempt.status):${runCode} feedback=${feedbackStatus}:${feedbackCode} model-challenge=$($modelChallenge.status):${challengeCode} provider_calls=$finalProvider run_detail=[$((Get-Prop $runAttempt.json 'detail') | ConvertTo-Json -Compress -Depth 4)] challenge_detail=[$((Get-Prop (Get-Prop $modelChallenge 'json') 'detail') | ConvertTo-Json -Compress -Depth 4)]"

    Add-Check 'acceptance-provider-calls-zero' ($finalProvider -eq 0) `
      "provider_calls=$finalProvider (a model call here would mean the L3 gap was crossed without a decision)"

    $null = Save-Shot '09-acceptance'

    $repoDataAfter = Get-RepoDataDigest
    Add-Check 'repo-data-untouched' ($repoDataAfter -eq $repoDataBefore) `
      "before=$($repoDataBefore.Substring(0, 12)) after=$($repoDataAfter.Substring(0, 12))"
  } finally {
    $null = Stop-Host $ctx 'acceptance journey end'
    try { Get-HostStderr $ctx | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\acceptance-host-stderr.log') } catch { $null = $_ }
    # The worker outlives nothing: the host's process tree takes it down, and this
    # check is the measurement rather than the hope.
    $lastPid = [int]$record['workerPid']
    $gone = $true
    if ($lastPid -ne 0) {
      $gone = $false
      for ($i = 0; $i -lt 50; $i++) {
        if ($null -eq (Get-Process -Id $lastPid -ErrorAction SilentlyContinue)) { $gone = $true; break }
        Start-Sleep -Milliseconds 100
      }
    }
    Add-Check 'acceptance-no-residual-worker' ($lastPid -eq 0 -or $gone) `
      "worker_pid=$lastPid still_running=$(-not $gone)"
    $facts['acceptance'] = $record
  }
}

# ---------------------------------------------------------------------------
# provider: one real model call, and the same ask failing by name without one
# ---------------------------------------------------------------------------

# One row copied out of a real installation database, read-only, and made active
# in the stage. Nothing else moves: the stage keeps zero documents and units
# until this journey uploads its own material, so the argument is that a real
# provider answers a real question about real material, not that data came along.
$script:seedProviderProgram = @'
import json, sqlite3, sys

action, stage_path, real_path, provider_id = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
stage = sqlite3.connect(stage_path)
if action == 'seed':
    real = sqlite3.connect("file:" + real_path.replace("\\", "/") + "?mode=ro", uri=True)
    cols = [row[1] for row in real.execute("pragma table_info(agent_providers)")]
    row = real.execute("select * from agent_providers where id=?", (provider_id,)).fetchone()
    if row is None:
        raise SystemExit("real database has no provider " + provider_id)
    stage.execute("insert or replace into agent_providers (" + ",".join(cols) + ") values (" + ",".join("?" * len(cols)) + ")", row)
    stage.execute("update agent_settings set active_provider_id=?", (provider_id,))
else:
    stage.execute("delete from agent_providers where id=?", (provider_id,))
    stage.execute("update agent_settings set active_provider_id=null")
stage.commit()
print(json.dumps({
    "action": action,
    "providers": [r[0] for r in stage.execute("select id from agent_providers")],
    "active": [r[0] for r in stage.execute("select active_provider_id from agent_settings")],
    "provider_calls": stage.execute("select count(*) from provider_calls").fetchone()[0],
}))
'@

# Where the data root sits relative to the database file is the app's own rule
# (`backend/app/storage/data_root.py`: `<data>/index/zhifan.sqlite3` -> `<data>`),
# and it is imported rather than restated: a second copy of that path rule here is
# exactly how the snapshot ended up looking for `<data>\index\documents` and
# copying nothing while reporting success. The staged backend comes first because
# that is the code the host under test actually runs.
function Find-DataRootRule {
  $checkout = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
  $candidates = @(
    (Join-Path $pkg 'repo\backend\app\storage\data_root.py'),
    (Join-Path $checkout 'backend\app\storage\data_root.py')
  )
  foreach ($candidate in $candidates) {
    if (Test-Path -LiteralPath $candidate -PathType Leaf) {
      return (Resolve-Path -LiteralPath $candidate).Path
    }
  }
  throw "cannot find the data-root rule (app\storage\data_root.py) in $($candidates -join ' or '); the snapshot would have to guess where documents live"
}

# A snapshot is complete when the database arrived *and* every sibling directory
# the app resolves through that same rule came with it. A missing directory is
# the signature of a wrong data root, so it is red, not a silent skip.
function Test-SnapshotDataRoot([bool]$DbCopied, [string[]]$Copied, [string[]]$Missing) {
  if (-not $DbCopied) { return $false }
  if (@($Missing).Count -gt 0) { return $false }
  foreach ($name in @('documents', 'wrong_questions')) {
    if (-not (@($Copied) -contains $name)) { return $false }
  }
  return $true
}

function Copy-DatabaseSnapshot([string]$From, [string]$To) {
  if (-not (Test-Path $From)) { throw "no database to snapshot: $From" }
  $target = Split-Path -Parent $To
  $null = New-Item -ItemType Directory -Force $target
  $rule = Find-DataRootRule
  $program = Join-Path $stage 'db-snapshot.py'
  $lines = @(
    'import importlib.util, json, shutil, sqlite3, sys, tempfile',
    'from pathlib import Path',
    'spec = importlib.util.spec_from_file_location("zhifan_data_root", sys.argv[3])',
    'rule = importlib.util.module_from_spec(spec)',
    'spec.loader.exec_module(rule)',
    'source = Path(sys.argv[1])',
    'hold = Path(tempfile.mkdtemp(prefix="snap-"))',
    '# WAL frames live beside the file, so copying the .sqlite3 alone can miss',
    '# committed rows. Copy the set first, then take a backup from the copy.',
    'for name in ("", "-wal", "-shm"):',
    '    src = Path(str(source) + name)',
    '    if src.exists():',
    '        shutil.copy2(src, hold / (source.name + name))',
    'copy_db = hold / source.name',
    'src_conn = sqlite3.connect(str(copy_db))',
    'dst_conn = sqlite3.connect(sys.argv[2])',
    'src_conn.backup(dst_conn)',
    'dst_conn.close()',
    'src_conn.close()',
    '# Document bodies and the wrong question store are siblings of "index", one',
    '# level above the database. Copying from the database file parent would copy',
    '# nothing and still report success.',
    'source_root = rule.infer_data_dir_from_db_path(source)',
    'target_root = rule.infer_data_dir_from_db_path(Path(sys.argv[2]))',
    'report = {"sourceRoot": str(source_root), "targetRoot": str(target_root), "copied": [], "missing": []}',
    'for name in ("documents", "wrong_questions"):',
    '    src = source_root / name',
    '    if not src.is_dir():',
    '        report["missing"].append(name)',
    '        continue',
    '    shutil.copytree(src, target_root / name, dirs_exist_ok=True)',
    '    report["copied"].append(name)',
    'print(json.dumps(report))'
  )
  Set-Content -Path $program -Value $lines -Encoding utf8
  $out = & $Python $program $From $To $rule 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0) { throw "snapshotting the database failed: $($out -replace '\s+', ' ')" }
  $jsonLine = @($out -split "`r?`n" | Where-Object { $_.Trim() -ne '' }) | Select-Object -Last 1
  $report = $jsonLine | ConvertFrom-Json
  Add-Action 'db-snapshot' "from=$From to=$To rule=$rule source_root=$($report.sourceRoot) target_root=$($report.targetRoot)（.sqlite3 + -wal + -shm 先复制再 sqlite3.backup）"
  # Every directory is recorded either way: copied ones say so, missing ones say
  # so out loud instead of being skipped by an `if (Test-Path)` that never fires.
  foreach ($name in @($report.copied)) {
    Add-Action 'data-root-copy' "$name -> $($report.targetRoot)\\$name（来自 $($report.sourceRoot)\\$name）"
  }
  foreach ($name in @($report.missing)) {
    Add-Action 'data-root-missing' "$name 在 $($report.sourceRoot) 下不存在：app 自己会建这个目录，缺了说明数据根算错了一层"
  }
  return [pscustomobject]@{
    dbCopied   = (Test-Path $To)
    sourceRoot = [string]$report.sourceRoot
    targetRoot = [string]$report.targetRoot
    copied     = @($report.copied)
    missing    = @($report.missing)
  }
}

function Remove-StagedProviders([string]$DbPath, [string]$KeepId) {
  # The stage copies the user's ~/.zhifan for credentials, and the app's startup
  # migration turns that config into provider rows. A second, dead-keyed row
  # makes it harder to read which provider a run actually reached, and this
  # journey exists to read exactly that. Only the copy is touched.
  $program = Join-Path $stage 'prune-providers.py'
  $lines = @(
    'import sqlite3, sys',
    'db = sqlite3.connect(sys.argv[1])',
    'keep = sys.argv[2]',
    'db.execute("update agent_settings set active_provider_id=?", (keep,))',
    'db.execute("delete from agent_providers where id <> ?", (keep,))',
    'db.commit()',
    'rows = [r[0] for r in db.execute("select id from agent_providers order by id")]',
    'active = [r[0] for r in db.execute("select active_provider_id from agent_settings")]',
    'print("kept=" + ",".join(rows) + " active=" + ",".join(str(a) for a in active))'
  )
  Set-Content -Path $program -Value $lines -Encoding utf8
  $out = & $Python $program $DbPath $KeepId 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0) { throw "pruning the staged providers failed: $($out -replace '\s+', ' ')" }
  Add-Action 'provider-prune' ($out -replace '\s+', ' ').Trim()
  return ($out -replace '\s+', ' ').Trim()
}

function Set-SeededProvider([bool]$Present) {
  $stageDb = Join-Path $pkg 'data\index\zhifan.sqlite3'
  if (-not (Test-Path $stageDb)) { throw "the stage database does not exist yet: $stageDb" }
  if ($Present -and -not (Test-Path $SeedProviderDb)) { throw "provider database does not exist: $SeedProviderDb" }
  $program = Join-Path $stage 'seed-provider.py'
  Set-Content -Path $program -Value $script:seedProviderProgram -Encoding utf8
  $action = if ($Present) { 'seed' } else { 'clear' }
  $output = & $Python $program $action $stageDb $SeedProviderDb $SeedProviderId 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0) { throw "writing the provider row failed: $($output -replace '\s+', ' ')" }
  Add-Action "provider-$action" (($output.Trim() -split "`n") -join ' ')
  return ($output.Trim() | ConvertFrom-Json)
}

function Get-ProviderCallCount {
  $rows = Invoke-DbQuery 'select count(*) as n from provider_calls'
  if ($rows.items.Count -ne 1) { return -1 }
  return [int]$rows.items[0].n
}

function Get-AnswerAttemptCount {
  # -1 on any read failure: a missing table must read as red, never as 0 -eq 0.
  $rows = Invoke-DbQuery 'select count(*) as n from answer_attempts'
  if ($rows.error -ne '' -or $rows.items.Count -ne 1) { return -1 }
  return [int]$rows.items[0].n
}

function Set-SeededConfig {
  if (-not (Test-Path $SeedConfigFrom)) { throw "seed config does not exist: $SeedConfigFrom" }
  $target = Join-Path $pkg 'user-profile\.zhifan'
  $null = New-Item -ItemType Directory -Force $target
  $copied = @()
  foreach ($leaf in @('config.json', 'secrets.json', 'agent-providers')) {
    $source = Join-Path $SeedConfigFrom $leaf
    if (-not (Test-Path $source)) { continue }
    Copy-Item $source $target -Recurse -Force
    $copied += $leaf
  }
  if (-not (Test-Path (Join-Path $target 'config.json'))) { throw "seed config has no config.json: $SeedConfigFrom" }
  $sizes = @($copied | ForEach-Object {
      $path = Join-Path $target $_
      if (Test-Path $path -PathType Container) { "$_=(dir)" } else { "$_=$((Get-Item $path).Length)B" }
    })
  Add-Action 'provider-config' "from=$SeedConfigFrom to=$target files=[$($copied -join ',')] sizes=[$($sizes -join ' ')]（只记文件与字节，不读不打印任何密钥内容）"
  return $copied
}

function Invoke-Ask([string]$Id, [string]$DocumentId, [string]$Question) {
  # 409 is "document not ready"; `no_context` right after an upload is the same
  # wait seen from the other side, because the chunks_fts index is built after the
  # document row turns ready. A keyword question matches the material, so a
  # remaining no_context after the budget is a real answer and is reported as one.
  $deadline = (Get-Date).AddSeconds(120)
  $answer = $null
  while ((Get-Date) -lt $deadline) {
    $answer = Invoke-AcceptanceIpc -Id $Id -Method 'POST' -Path "/api/documents/$DocumentId/ask" `
      -Json ([ordered]@{ question = $Question; topK = 3 }) -TimeoutMs 240000
    $state = [string](Get-Prop $answer.json 'status')
    if ($answer.status -ne 409 -and $state -ne 'no_context') { break }
    if ($answer.status -eq 503) { break }
    Start-Sleep -Milliseconds 2000
  }
  return $answer
}

function Get-ErrorCode($Answer) {
  if ($null -eq $Answer) { return '' }
  $detail = Get-Prop $Answer.json 'detail'
  $code = [string](Get-Prop $detail 'code')
  if ($code -eq '') { $code = [string](Get-Prop $Answer.json 'code') }
  return $code
}

function Invoke-ProviderJourney {
  Write-Host ''
  Write-Host '=== provider: a real model answers a question about imported material'
  if ($RuntimeFrom -eq '') {
    throw 'the provider journey needs a packaged runtime: -RuntimeFrom <installed app>\runtime'
  }
  if (-not (Test-Path $SeedProviderDb)) {
    throw "the provider journey needs a real provider row: -SeedProviderDb $SeedProviderDb"
  }
  $ctx = @{ Socket = $facts.socket; Session = "$Session-provider"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  $repoDataBefore = Get-RepoDataDigest
  $tag = $runId
  # chunks_fts is searched with a phrase built from these words, so the question
  # has to be a phrase that appears in the material; a full sentence retrieves
  # nothing and the ask answers no_context before any model is involved.
  $question = '单调有界'
  try {
    # Warm start only: migrations create the stage database, and the provider row
    # goes in after that. Writing it into a database that does not exist yet is
    # the reason the first attempt of this shape threw instead of asserting.
    $null = Start-Host $ctx
    Open-Session $ctx
    Wait-Page '(async()=>{try{const s=await window.mygo.call("Desktop.GetBackendStatus");return s.running===true&&s.healthy===true}catch(e){return false}})()' 'the backend the host starts on its own' 120000
    $null = Stop-Host $ctx 'provider warm start'
    $seeded = Set-SeededProvider $true
    $seededFiles = Set-SeededConfig

    $null = Start-Host $ctx
    Open-Session $ctx
    Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame' 90000
    Wait-Page '(async()=>{try{const s=await window.mygo.call("Desktop.GetBackendStatus");return s.running===true&&s.healthy===true}catch(e){return false}})()' 'the backend running and healthy' 120000
    Add-Action 'provider-ready' "providers=[$($seeded.providers -join ',')] active=[$($seeded.active -join ',')] config=[$($seededFiles -join ',')]"

    $runtimeLinked = Test-Path (Join-Path $pkg 'repo\runtime\dsh\node_modules')
    Add-Check 'provider-stage-has-runtime' $runtimeLinked `
      "repo_runtime_dsh_node_modules=$runtimeLinked runtime_from=$RuntimeFrom（不加真运行时，舞台永远是「全新安装缺运行时」，模型请求会在装配阶段失败而不是 «没配 provider»）"

    $markdown = "# 数列极限`n`n数列收敛：存在一项之后所有项都落在任意给定邻域内。`n`n## 单调有界`n`n单调且有界的数列必有极限，且极限就是上确界。`n"
    $uploadForm = [ordered]@{ file = [ordered]@{ name = 'sequence-limit.md'; contentType = 'text/markdown'; base64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($markdown)) } }
    $upload = Invoke-AcceptanceIpc -Id "provider-upload-$tag" -Method 'POST' -Path '/api/documents/upload' -Form $uploadForm
    $documentId = [string](Get-Prop $upload.json 'documentId')
    Add-Action 'provider-import' "status=$($upload.status) document=$documentId"

    $ask = Invoke-Ask "provider-ask-$tag" $documentId $question
    $answerText = [string](Get-Prop $ask.json 'answer')
    $askStatus = [string](Get-Prop $ask.json 'status')
    $askError = [string](Get-Prop $ask.json 'errorMessage')
    $citations = @(Get-Prop $ask.json 'citations')
    $null = Save-Shot '50-provider-answer'
    # `answered` is the status this endpoint reports for a grounded model answer
    # (`no_context` and `llm_failed` are the other two), and the answer has to
    # quote the material rather than come from a canned string.
    $grounded = $answerText.Contains('上确界') -or $answerText.Contains('单调有界')
    Add-Check 'provider-ask-answered' `
      ($ask.status -eq 200 -and $answerText.Length -ge 20 -and $askStatus -eq 'answered' -and $askError -eq '' -and $grounded) `
      "http=$($ask.status) code=[$(Get-ErrorCode $ask)] status=[$askStatus] answer_chars=$($answerText.Length) citations=$($citations.Count) error=[$askError] answer=[$(if ($answerText.Length -gt 160) { $answerText.Substring(0, 160) } else { $answerText })]（正文必须来自模型；空串或兜底文案都算失败）"

    $callsAfterAnswer = Get-ProviderCallCount
    $callRows = Invoke-DbQuery 'select run_id, provider, model_id, status from provider_calls order by started_at'
    $rows = @($callRows.items)
    $models = @($rows | ForEach-Object { [string]$_.model_id } | Where-Object { $_ -ne '' } | Select-Object -Unique)
    $runIds = @($rows | ForEach-Object { [string]$_.run_id } | Where-Object { $_ -ne '' })
    # 教材问答目前不写 provider_calls（agent run 才写），所以这里只把事实记进
    # provider-facts.json，不用一条会「修好后变红」的断言把这个缺口钉死。

    $null = Save-Shot '51-provider-db-readback'
    $removed = Set-SeededProvider $false
    $askAgain = Invoke-Ask "provider-ask-nomodel-$tag" $documentId $question
    $codeAgain = Get-ErrorCode $askAgain
    $callsAfterRemoval = Get-ProviderCallCount
    $modelCodes = Get-ModelRefusalCodes
    Add-Check 'provider-nomodel-fails-by-name' `
      ($ask.status -eq 200 -and $askStatus -eq 'answered' -and $askAgain.status -eq 503 -and ($modelCodes -contains $codeAgain) -and $callsAfterRemoval -eq $callsAfterAnswer) `
      "seeded_http=$($ask.status) seeded_status=[$askStatus] removed_http=$($askAgain.status) code=[$codeAgain] providers_after=[$($removed.providers -join ',')] active_after=[$($removed.active -join ',')] provider_calls=$callsAfterRemoval（前置：种子阶段必须真的答过；移除后同一问题必须按名字失败，且不得多一次调用）"
    $null = Save-Shot '52-provider-nomodel'

    $repoDataAfter = Get-RepoDataDigest
    Add-Check 'repo-data-untouched' ($repoDataAfter -eq $repoDataBefore) `
      "before=$repoDataBefore after=$repoDataAfter（旅程只许动舞台，真用户数据根不得出现变化）"

    Save-EvidenceJson 'provider-facts.json' ([ordered]@{
        journey        = 'provider'
        runtimeFrom    = $RuntimeFrom
        providerId     = $SeedProviderId
        providerDb     = $SeedProviderDb
        documentId     = $documentId
        question       = $question
        answerChars    = $answerText.Length
        answerStatus   = $askStatus
        citations      = $citations.Count
        providerCalls  = $callsAfterRemoval
        callRows       = $rows
        nomodelCode    = $codeAgain
        nomodelStatus  = $askAgain.status
      })
  } finally {
    $how = Stop-Host $ctx 'provider journey end'
    Add-Action 'host-stopped' $how
  }
}

# ---------------------------------------------------------------------------
# Material explanation (#518): the unit explanation the learner actually reads.
# ---------------------------------------------------------------------------

function Invoke-ExplainerJourney {
  Write-Host ''
  Write-Host '=== explainer: a real model explains one unit, and its absence refuses by name ==='
  if ($RuntimeFrom -eq '') {
    throw 'the explainer journey needs a packaged runtime: -RuntimeFrom <installed app>\runtime'
  }
  $ctx = @{ Socket = $facts.socket; Session = "$Session-explainer"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  $record = [ordered]@{
    session = $ctx.Session; documentId = ''; unitId = ''; threadId = ''
    artifactId = ''; provenance = ''; explainerMs = 0; refusalStatus = 0; refusalCode = ''
  }
  $facts['explainer'] = $record
  $purgeProviders = @'
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("delete from agent_providers")
db.execute("update agent_settings set active_provider_id=NULL")
db.commit()
print("providers=0 active=NULL")
'@
  $markdown = "# 极限与连续`n`n函数在一点的极限存在，当且仅当左右极限存在且相等。`n`n连续还要求该极限等于函数值。`n"
  try {
    $null = Set-SeededConfig
    Start-Host $ctx
    Open-Session $ctx
    $null = Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame'
    # The worker creates and migrates the database at startup, so the provider row
    # can only be written once it exists.
    $null = Set-SeededProvider $true

    # Assembly runs in the background so business startup is not blocked; a read
    # that lands mid-flight answers `assembling`, which is not the product state.
    $capability = $null
    $deadline = (Get-Date).AddSeconds(90)
    while ($true) {
      $capability = Invoke-AcceptanceIpc -Id 'explainer-capability' -Method 'GET' -Path '/api/agent/capability'
      $state = [string](Get-Prop $capability.json 'runtime_state')
      if ($state -ne 'assembling' -or (Get-Date) -gt $deadline) { break }
      Start-Sleep -Milliseconds 500
    }
    $cap = $capability.json
    Add-Check 'explainer-runtime-ready' `
      ($capability.status -eq 200 -and [string](Get-Prop $cap 'runtime_state') -eq 'ready') `
      "status=$($capability.status) runtime_state=[$(Get-Prop $cap 'runtime_state')] runtime_ready=[$(Get-Prop $cap 'runtime_ready')] reason=[$(Get-Prop $cap 'reason')] reasonDetail=[$(Get-Prop $cap 'reasonDetail')]"
    Add-Check 'explainer-provider-selected' `
      ([bool](Get-Prop $cap 'selectionReady') -and [string](Get-Prop $cap 'activeProviderId') -eq $SeedProviderId) `
      "activeProviderId=[$(Get-Prop $cap 'activeProviderId')] expected=[$SeedProviderId] selectionReady=[$(Get-Prop $cap 'selectionReady')] credential_configured=[$(Get-Prop $cap 'credential_configured')] authStatus=[$(Get-Prop $cap 'authStatus')]"

    $base64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($markdown))
    $upload = Invoke-AcceptanceIpc -Id 'explainer-upload' -Method 'POST' -Path '/api/documents/upload' `
      -Form @{ file = @{ name = 'explainer-journey.md'; contentType = 'text/markdown'; base64 = $base64 } }
    $record.documentId = [string](Get-Prop $upload.json 'documentId')
    Set-Content -Path (Join-Path $stage 'evidence\explainer-upload.json') -Value $upload.body -Encoding utf8
    $unitsAfterImport = -1
    if ($record.documentId -ne '') {
      $unitRows = Invoke-DbQuery "select count(*) as n from learning_units where document_id='$($record.documentId)'"
      if ($unitRows.error -eq '' -and $unitRows.items.Count -eq 1) { $unitsAfterImport = [int]$unitRows.items[0].n }
    }
    Add-Check 'explainer-import-lands-unorganized' `
      ($upload.status -eq 200 -and $record.documentId -ne '' -and [int](Get-Prop $upload.json 'chunkCount') -ge 1 -and $unitsAfterImport -eq 0) `
      "status=$($upload.status) documentId=$($record.documentId) chunks=[$(Get-Prop $upload.json 'chunkCount')] learning_units=$unitsAfterImport（名字里的 unorganized 是真的：导入后单元数必须为 0，否则默认按需组织已经被改掉）"
    if ($record.documentId -eq '') {
      Add-Blocked 'explainer-organize-creates-units' '没有资料就没有单元：先看 explainer-upload.json'
      return
    }

    $organize = Invoke-AcceptanceIpc -Id 'explainer-organize' -Method 'POST' `
      -Path "/api/documents/$($record.documentId)/generate-learning-units"
    Set-Content -Path (Join-Path $stage 'evidence\explainer-organize.json') -Value $organize.body -Encoding utf8
    $units = @()
    if ($null -ne $organize.json) { $units = @(Get-Prop $organize.json 'units') }
    if ($units.Count -gt 0) { $record.unitId = [string](Get-Prop $units[0] 'id') }
    Add-Check 'explainer-organize-creates-units' `
      ($organize.status -eq 200 -and $record.unitId -ne '' -and [int](Get-Prop $organize.json 'generated') -ge 1) `
      "status=$($organize.status) generated=[$(Get-Prop $organize.json 'generated')] created=[$(Get-Prop $organize.json 'created')] units=$($units.Count) unitId=$($record.unitId)"

    $open = Invoke-AcceptanceIpc -Id 'explainer-open-unit' -Method 'POST' -Path '/api/study-threads/open-unit' `
      -Json ([ordered]@{
          idempotencyKey = "explainer-journey-$runId"
          problemStatement = '这一节的核心结论是什么？'
          title = '极限与连续'
          sourceRef = [ordered]@{ documentId = $record.documentId; learningUnitId = $record.unitId }
        })
    Set-Content -Path (Join-Path $stage 'evidence\explainer-open-unit.json') -Value $open.body -Encoding utf8
    $record.threadId = [string](Get-Prop (Get-Prop (Get-Prop $open.json 'bundle') 'thread') 'id')
    Add-Check 'explainer-unit-workbench-opens' `
      (($open.status -eq 200 -or $open.status -eq 201) -and $record.threadId -ne '') `
      "status=$($open.status) threadId=$($record.threadId) body=$($open.body.Substring(0, [Math]::Min(160, $open.body.Length)))"
    if ($record.threadId -eq '') {
      Add-Blocked 'explainer-generated' '没有线程就没有讲解入口：先看 explainer-open-unit.json'
      return
    }

    $timer = [Diagnostics.Stopwatch]::StartNew()
    $explainer = Invoke-AcceptanceIpc -Id 'explainer-generate' -Method 'POST' -Path '/api/artifacts/explainers' `
      -Json ([ordered]@{ studyThreadId = $record.threadId; forceInteractive = $false; regenerate = $false }) `
      -TimeoutMs 300000
    $record.explainerMs = $timer.ElapsedMilliseconds
    $artifact = Get-Prop $explainer.json 'artifact'
    $record.artifactId = [string](Get-Prop $artifact 'artifactId')
    $record.provenance = [string](Get-Prop $explainer.json 'provenance')
    Set-Content -Path (Join-Path $stage 'evidence\explainer-generate.json') -Value $explainer.body -Encoding utf8
    Add-Check 'explainer-generated' `
      ($explainer.status -eq 200 -and [string](Get-Prop $explainer.json 'status') -eq 'generated' -and $record.artifactId -ne '') `
      "status=$($explainer.status) outcome=[$(Get-Prop $explainer.json 'status')] artifactId=$($record.artifactId) kind=[$(Get-Prop $artifact 'kind')] ms=$($record.explainerMs)"
    Add-Check 'explainer-is-model-output' `
      ($record.provenance -eq 'model') `
      "provenance=[$($record.provenance)] complexity=[$(Get-Prop $explainer.json 'complexity')] demoShape=[$(Get-Prop $explainer.json 'demoShape')] demoFallbackReason=[$(Get-Prop $explainer.json 'demoFallbackReason')]（provenance 是产品自己的归属声明：模型产物与规则降级必须分得开）"

    # A direct call is not an Agent run: `provider_calls.run_id` is a foreign key
    # into `agent_runs`, so a correct explainer leaves both tables empty and only
    # the artifact row proves the call.
    $artifactRows = Invoke-DbQuery "select count(*) as n from artifacts where id='$($record.artifactId)'"
    $runRows = Invoke-DbQuery 'select count(*) as n from agent_runs'
    $callRows = Invoke-DbQuery 'select count(*) as n from provider_calls'
    $artifactCount = if ($artifactRows.error -eq '' -and $artifactRows.items.Count -eq 1) { [int]$artifactRows.items[0].n } else { -1 }
    Add-Check 'explainer-artifact-without-run-rows' `
      ($artifactCount -eq 1 -and $runRows.items[0].n -eq 0 -and $callRows.items[0].n -eq 0) `
      "artifacts_with_this_id=$artifactCount agent_runs=$($runRows.items[0].n) provider_calls=$($callRows.items[0].n) artifactId=$($record.artifactId)（行必须就是接口返回的那个工件；直接模型调用没有 run，两张 run 表应为 0）"

    # The page the learner lands on. A full `location` navigation to a mygo:// URL
    # took the host down once; routing the SPA in place keeps the app alive.
    $route = "/threads/$($record.threadId)"
    $null = Eval-Page "(()=>{window.history.pushState({}, '', '$route'); window.dispatchEvent(new PopStateEvent('popstate')); return true})()"
    # Three different failures used to read as one word. Keep them apart: a
    # selector that is gone is a driver/UI contract problem, a pane stuck loading
    # is a product question, and the wording has to say which one to look at. The
    # split itself lives in `page-probe-criteria.js`; this loop only polls it and
    # writes its verdict into checks.json.
    Install-PageProbes
    $paneTimer = [Diagnostics.Stopwatch]::StartNew()
    $paneDeadline = (Get-Date).AddSeconds(90)
    while ($true) {
      $paneVerdict = Read-PageProbe 'explainerPane' ([ordered]@{
          waitedSeconds = [int]$paneTimer.Elapsed.TotalSeconds
          route         = $route
          artifactId    = $record.artifactId
        })
      if ($paneVerdict.done -or (Get-Date) -gt $paneDeadline) { break }
      Start-Sleep -Milliseconds 500
    }
    Save-Shot '60-explainer-ready' | Out-Null
    Add-ProbeVerdict $paneVerdict

    $null = Stop-Host $ctx 'explainer: switch to the no-provider shape'
    # Clearing the selection alone is not enough: the legacy migration still
    # leaves a `mimo` row behind, and the next start claims it as active, so the
    # request reaches a dead provider and the learner sees a 502 instead of the
    # "model not configured" refusal. The no-provider shape has no rows at all.
    $purge = Join-Path $stage 'purge-providers.py'
    Set-Content -Path $purge -Value $purgeProviders -Encoding utf8
    $purgeOut = & $Python $purge (Join-Path $pkg 'data\index\zhifan.sqlite3') 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw "purging providers failed: $($purgeOut -replace '\s+', ' ')" }
    Add-Action 'purge-providers' ($purgeOut.Trim())
    $ctx = @{ Socket = $facts.socket; Session = "$Session-explainer"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
    Start-Host $ctx
    Open-Session $ctx
    $null = Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame'
    $capabilityOff = Invoke-AcceptanceIpc -Id 'explainer-capability-off' -Method 'GET' -Path '/api/agent/capability'
    # `regenerate` is what makes this a real call: an identical request with a
    # cached artifact answers `cache_hit` and needs no provider at all, which is
    # correct behaviour and not a refusal.
    $refusal = Invoke-AcceptanceIpc -Id 'explainer-off' -Method 'POST' -Path '/api/artifacts/explainers' `
      -Json ([ordered]@{ learningUnitId = $record.unitId; regenerate = $true }) -TimeoutMs 120000
    $record.refusalStatus = $refusal.status
    $record.refusalCode = Get-ErrorCode $refusal
    Set-Content -Path (Join-Path $stage 'evidence\explainer-refusal.json') -Value $refusal.body -Encoding utf8
    Add-Check 'explainer-absence-refuses-by-name' `
      ($refusal.status -eq 503 -and $record.refusalCode -eq 'MODEL_NOT_CONFIGURED' -and [string](Get-Prop $capabilityOff.json 'reason') -in @('no_profile', 'no_active_provider', 'no_credential') -and [string](Get-Prop (Get-Prop $refusal.json 'detail') 'reason') -eq [string](Get-Prop $capabilityOff.json 'reason')) `
      "capability_reason=[$(Get-Prop $capabilityOff.json 'reason')] refusal_reason=[$(Get-Prop (Get-Prop $refusal.json 'detail') 'reason')] refusal_status=$($refusal.status) refusal_code=[$($record.refusalCode)] body_head=$($refusal.body.Substring(0, [Math]::Min(200, $refusal.body.Length)))（拒绝体的 reason 必须与能力接口报的原因同一个，否则两处文案会各说各话）"

    Save-Shot '61-explainer-refusal' | Out-Null
    $artifactRowsAfter = Invoke-DbQuery "select count(*) as n from artifacts where id='$($record.artifactId)'"
    Add-Check 'explainer-refusal-writes-nothing' `
      ([int]$artifactRowsAfter.items[0].n -eq $artifactCount) `
      "artifact_rows_before=$artifactCount artifact_rows_after=$([int]$artifactRowsAfter.items[0].n)（被拒绝的请求不得写出工件）"
  } finally {
    $null = Stop-Host $ctx 'explainer journey end'
  }
}

# ---------------------------------------------------------------------------
# Judged practice (#518): the question the coach writes, answered and reviewed.
# ---------------------------------------------------------------------------

function Invoke-PracticeJourney {
  Write-Host ''
  Write-Host '=== practice: a real model writes a judged question, and the judgment enters review ==='
  if ($RuntimeFrom -eq '') {
    throw 'the practice journey needs a packaged runtime: -RuntimeFrom <installed app>\runtime'
  }
  $ctx = @{ Socket = $facts.socket; Session = "$Session-practice"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  $record = [ordered]@{
    session = $ctx.Session; documentId = ''; unitId = ''; threadId = ''
    packItems = 0; itemId = ''; questionId = ''; judgement = ''; reviewPolicy = ''
    judged = $false; cardId = ''; dueAt = ''; itemKind = ''
    refusalStatus = 0; refusalCode = ''
  }
  $facts['practice'] = $record
  $markdown = "# 导数的定义`n`n导数描述函数在一点的变化率，是差商的极限。`n`n它存在的充要条件是左右导数存在且相等。`n"
  $purgeProviders = @'
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("delete from agent_providers")
db.execute("update agent_settings set active_provider_id=NULL")
db.commit()
print("providers=0 active=NULL")
'@
  try {
    $null = Set-SeededConfig
    Start-Host $ctx
    Open-Session $ctx
    $null = Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame'
    $null = Set-SeededProvider $true

    $capability = $null
    $deadline = (Get-Date).AddSeconds(90)
    while ($true) {
      $capability = Invoke-AcceptanceIpc -Id 'practice-capability' -Method 'GET' -Path '/api/agent/capability'
      $state = [string](Get-Prop $capability.json 'runtime_state')
      if ($state -ne 'assembling' -or (Get-Date) -gt $deadline) { break }
      Start-Sleep -Milliseconds 500
    }
    $cap = $capability.json
    Add-Check 'practice-runtime-ready' `
      ([string](Get-Prop $cap 'runtime_state') -eq 'ready') `
      "runtime_state=[$(Get-Prop $cap 'runtime_state')] reason=[$(Get-Prop $cap 'reason')] reasonDetail=[$(Get-Prop $cap 'reasonDetail')]"
    Add-Check 'practice-provider-selected' `
      ([bool](Get-Prop $cap 'selectionReady') -and [string](Get-Prop $cap 'activeProviderId') -eq $SeedProviderId) `
      "activeProviderId=[$(Get-Prop $cap 'activeProviderId')] selectionReady=[$(Get-Prop $cap 'selectionReady')] credential_configured=[$(Get-Prop $cap 'credential_configured')]"

    $base64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($markdown))
    $upload = Invoke-AcceptanceIpc -Id 'practice-upload' -Method 'POST' -Path '/api/documents/upload' `
      -Form @{ file = @{ name = 'practice-journey.md'; contentType = 'text/markdown'; base64 = $base64 } }
    $record.documentId = [string](Get-Prop $upload.json 'documentId')
    # 导入是只读的：组织教学是显式动作，上传本身不许写 learning_units（#387）。
    $unitsBeforeOrganize = Invoke-DbQuery "select count(*) as n from learning_units where document_id='$($record.documentId)'"
    $unitsBeforeCount = -1
    if ($unitsBeforeOrganize.error -eq '' -and $unitsBeforeOrganize.items.Count -eq 1) {
      $unitsBeforeCount = [int]$unitsBeforeOrganize.items[0].n
    }
    Add-Check 'practice-import-writes-no-unit' `
      ($record.documentId -ne '' -and $unitsBeforeCount -eq 0) `
      "documentId=$($record.documentId) learning_units_after_upload=$unitsBeforeCount error=[$($unitsBeforeOrganize.error)]"
    $organize = $null
    if ($record.documentId -ne '') {
      $organize = Invoke-AcceptanceIpc -Id 'practice-organize' -Method 'POST' `
        -Path "/api/documents/$($record.documentId)/generate-learning-units"
      $units = @()
      if ($null -ne $organize.json) { $units = @(Get-Prop $organize.json 'units') }
      if ($units.Count -gt 0) { $record.unitId = [string](Get-Prop $units[0] 'id') }
    }
    $open = $null
    if ($record.unitId -ne '') {
      $open = Invoke-AcceptanceIpc -Id 'practice-open-unit' -Method 'POST' -Path '/api/study-threads/open-unit' `
        -Json ([ordered]@{
            idempotencyKey = "practice-journey-$runId"
            problemStatement = '这一节的核心结论是什么？'
            title = '导数的定义'
            sourceRef = [ordered]@{ documentId = $record.documentId; learningUnitId = $record.unitId }
          })
      $record.threadId = [string](Get-Prop (Get-Prop (Get-Prop $open.json 'bundle') 'thread') 'id')
    }
    Set-Content -Path (Join-Path $stage 'evidence\practice-thread.json') -Value ($open.body) -Encoding utf8
    $unitRows = Invoke-DbQuery "select id, document_id, status from learning_units where document_id='$($record.documentId)'"
    $namedUnit = @()
    if ($unitRows.error -eq '') {
      $namedUnit = @($unitRows.items | Where-Object { [string]$_.id -eq $record.unitId })
    }
    Add-Check 'practice-unit-written-by-organize' `
      ($record.unitId -ne '' -and $unitRows.items.Count -ge 1 -and $namedUnit.Count -eq 1 -and [string]$namedUnit[0].document_id -eq $record.documentId) `
      "units_for_document=$($unitRows.items.Count) named_unit_rows=$($namedUnit.Count) status=[$(if ($namedUnit.Count -eq 1) { $namedUnit[0].status } else { '' })] expected_unit=$($record.unitId) error=[$($unitRows.error)]"
    Add-Check 'practice-material-and-thread' `
      ($record.documentId -ne '' -and $record.unitId -ne '' -and $record.threadId -ne '') `
      "documentId=$($record.documentId) unitId=$($record.unitId) threadId=$($record.threadId)"
    if ($record.threadId -eq '') {
      Add-Blocked 'practice-pack-generated-by-model' '没有学习线程就没有题包：先看 practice-thread.json'
      return
    }

    $timer = [Diagnostics.Stopwatch]::StartNew()
    $pack = Invoke-AcceptanceIpc -Id 'practice-pack' -Method 'POST' -Path "/api/study-threads/$($record.threadId)/practice-pack" `
      -Json ([ordered]@{ focusHint = '这一节的极限定义' }) -TimeoutMs 300000
    $packMs = $timer.ElapsedMilliseconds
    Set-Content -Path (Join-Path $stage 'evidence\practice-pack.json') -Value $pack.body -Encoding utf8
    $items = @()
    if ($null -ne $pack.json) { $items = @(Get-Prop (Get-Prop $pack.json 'pack') 'items') }
    $record.packItems = $items.Count
    # A legal pack may put a short-answer item first, and that item cannot be
    # answered by a key (the API wants text), so pick the first *closed* item.
    $item = $null
    foreach ($candidate in $items) {
      $kind = [string](Get-Prop $candidate 'kind')
      if ($kind -in @('single_choice', 'multiple_choice', 'true_false')) { $item = $candidate; break }
    }
    if ($null -ne $item) {
      $record.itemId = [string](Get-Prop $item 'itemId')
      $record.itemKind = [string](Get-Prop $item 'kind')
      $record.questionId = [string](Get-Prop $item 'questionId')
      if ($record.questionId -eq '') { $record.questionId = [string](Get-Prop $item 'practiceQuestionId') }
    }
    Add-Check 'practice-pack-generated-by-model' `
      ($pack.status -eq 200 -and $items.Count -ge 1 -and $record.itemId -ne '' -and $record.questionId -ne '') `
      "status=$($pack.status) items=$($items.Count) itemId=$($record.itemId) questionId=$($record.questionId) ms=$packMs body_head=$($pack.body.Substring(0, [Math]::Min(200, $pack.body.Length)))"
    if ($record.questionId -eq '') {
      Add-Blocked 'practice-question-is-one-stem' '题目没有带题面 id：这正是 #518 要消灭的 `practiceQuestionId=null` 形状，先看 practice-pack.json'
      return
    }

    # One stem owner: the question the pack names must exist once, in the
    # questions table, and that is the only text anyone judges.
    $stemRows = Invoke-DbQuery "select id, type, learning_unit_id from questions where id='$($record.questionId)'"
    Add-Check 'practice-question-is-one-stem' `
      ($stemRows.error -eq '' -and $stemRows.items.Count -eq 1 -and [string]$stemRows.items[0].learning_unit_id -eq $record.unitId) `
      "questions_with_that_id=$($stemRows.items.Count) type=[$(if ($stemRows.items.Count -eq 1) { $stemRows.items[0].type } else { '' })] learning_unit_id=[$(if ($stemRows.items.Count -eq 1) { $stemRows.items[0].learning_unit_id } else { '' })] expected_unit=$($record.unitId)"

    # A wrong answer from the declared option set: it must be a verdict (app
    # judged), not a "pending" placeholder, and it must enter review.
    $wrongKey = ''
    $answerRows = Invoke-DbQuery "select correct_answers_json from questions where id='$($record.questionId)'"
    $optionKeys = @()
    if ($null -ne $item) { $optionKeys = @(Get-Prop $item 'options' | ForEach-Object { [string](Get-Prop $_ 'key') }) }
    if ($answerRows.items.Count -eq 1) {
      $correct = @()
      try { $correct = @(($answerRows.items[0].correct_answers_json | ConvertFrom-Json)) } catch { $correct = @() }
      foreach ($key in $optionKeys) {
        if ($key -ne '' -and $correct -notcontains $key) { $wrongKey = $key; break }
      }
    }
    # A multiple-choice item takes a key list; the single-key field is rejected for it.
    $answer = [ordered]@{ idempotencyKey = "practice-journey-$runId-1" }
    if ($record.itemKind -eq 'multiple_choice') { $answer.selectedKeys = @($wrongKey) } else { $answer.selectedKey = $wrongKey }
    $attemptsBeforeSubmit = Get-AnswerAttemptCount
    $submit = Invoke-AcceptanceIpc -Id 'practice-submit' -Method 'POST' `
      -Path "/api/study-threads/$($record.threadId)/practice-pack/items/$($record.itemId)/submit" `
      -Json $answer -TimeoutMs 120000
    Set-Content -Path (Join-Path $stage 'evidence\practice-submit.json') -Value $submit.body -Encoding utf8
    $record.judgement = [string](Get-Prop $submit.json 'result')
    $record.judged = [bool](Get-Prop $submit.json 'judged')
    $review = Get-Prop $submit.json 'review'
    $record.reviewPolicy = if ([bool](Get-Prop $review 'scheduled')) { 'scheduled' } else { 'not-scheduled' }
    $record.cardId = [string](Get-Prop $review 'cardId')
    $record.dueAt = [string](Get-Prop $review 'dueAt')
    Add-Check 'practice-wrong-answer-is-judged' `
      ($submit.status -eq 200 -and $record.judged -and $record.judgement -eq 'wrong') `
      "status=$($submit.status) selectedKey=[$wrongKey] correctKey=[$(Get-Prop $submit.json 'correctKey')] judged=$($record.judged) result=[$($record.judgement)] answerText=[$(Get-Prop $submit.json 'answerText')]（未判定的题停在 pending，不是终点）"

    # The pack answers through the release owner: the card is the unit's practice
    # card (`release:<unit>`), not a second scheduling table. `review.scheduled`
    # is the product's own claim; the row is the proof.
    $cardRows = Invoke-DbQuery "select due_at, state from fsrs_cards where id='$($record.cardId)'"
    $cardDue = if ($cardRows.items.Count -eq 1) { [string]$cardRows.items[0].due_at } else { '' }
    $expectedCard = "release:$($record.unitId)"
    Add-Check 'practice-judgement-enters-review' `
      ($record.reviewPolicy -eq 'scheduled' -and $record.dueAt -ne '' -and $cardRows.items.Count -eq 1 -and $cardDue -ne '' -and $record.cardId -eq $expectedCard) `
      "review_scheduled=[$($record.reviewPolicy)] cardId=$($record.cardId) expected_card=[$expectedCard] dueAt_response=[$($record.dueAt)] dueAt_db=[$cardDue] card_state=[$(if ($cardRows.items.Count -eq 1) { $cardRows.items[0].state } else { '' })]"

    # The stem the learner answered is one row, and the attempt names it.
    $attemptRows = Invoke-DbQuery 'select question_id from answer_attempts order by rowid desc limit 1'
    $attemptQuestion = if ($attemptRows.items.Count -eq 1) { [string]$attemptRows.items[0].question_id } else { '' }
    $attemptsAfterSubmit = Get-AnswerAttemptCount
    Add-Check 'practice-card-and-attempt-share-the-stem' `
      ($attemptQuestion -eq $record.questionId -and $stemRows.items.Count -eq 1 -and $attemptsBeforeSubmit -ge 0 -and $attemptsAfterSubmit -eq ($attemptsBeforeSubmit + 1)) `
      "card_questionId=$($record.questionId) attempt_question_id=[$attemptQuestion] questions_rows=$($stemRows.items.Count) attempts_before=$attemptsBeforeSubmit after=$attemptsAfterSubmit（题包项、作答行、题面表必须是同一个 id，且这次恰好新增一行）"

    $null = Stop-Host $ctx 'practice: switch to the no-provider shape'
    # Clearing the selection alone leaves the legacy `mimo` row behind, and the
    # next start claims it, so the request would reach a dead provider and report
    # a 502 instead of the "model not configured" refusal.
    $purge = Join-Path $stage 'purge-providers-practice.py'
    Set-Content -Path $purge -Value $purgeProviders -Encoding utf8
    $purgeOut = & $Python $purge (Join-Path $pkg 'data\index\zhifan.sqlite3') 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw "purging providers failed: $($purgeOut -replace '\s+', ' ')" }
    Add-Action 'purge-providers' ($purgeOut.Trim())
    $attemptsBefore = Get-AnswerAttemptCount
    if ($attemptsBefore -lt 0) { throw 'cannot read answer_attempts before the refusal: the negative control would be green for the wrong reason' }
    $ctx = @{ Socket = $facts.socket; Session = "$Session-practice"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
    Start-Host $ctx
    Open-Session $ctx
    $null = Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame'
    $refusal = Invoke-AcceptanceIpc -Id 'practice-pack-off' -Method 'POST' `
      -Path "/api/study-threads/$($record.threadId)/practice-pack" `
      -Json ([ordered]@{ regenerate = $true; idempotencyKey = "practice-off-$runId" }) -TimeoutMs 120000
    $record.refusalStatus = $refusal.status
    $record.refusalCode = Get-ErrorCode $refusal
    Set-Content -Path (Join-Path $stage 'evidence\practice-refusal.json') -Value $refusal.body -Encoding utf8
    Add-Check 'practice-refuses-without-model' `
      ($refusal.status -eq 503 -and $record.refusalCode -eq 'MODEL_NOT_CONFIGURED') `
      "status=$($refusal.status) code=[$($record.refusalCode)] body_head=$($refusal.body.Substring(0, [Math]::Min(200, $refusal.body.Length)))"
    $attemptsAfter = Get-AnswerAttemptCount
    Add-Check 'practice-refusal-writes-no-attempt' `
      ($attemptsAfter -ge 0 -and $attemptsBefore -ge 0 -and $attemptsAfter -eq $attemptsBefore) `
      "answer_attempts_before=$attemptsBefore after=$attemptsAfter"
  } finally {
    $null = Stop-Host $ctx 'practice journey end'
  }
}

# ---------------------------------------------------------------------------
# Coach: the sidebar conversation is the product's centre, so it gets the same
# proof every other path has. A run that only "shows text" is not enough: the
# row, the provider call bound to it and the second turn carrying the first are
# what make this a coach instead of a one-shot answer box.
# ---------------------------------------------------------------------------

# One number out of the database, or -1 when it cannot be read: a missing table or a
# failed query must read as red (`-1 -eq 0` is false), never as 0.
function Get-DbNumber([string]$Sql) {
  $rows = Invoke-DbQuery $Sql
  if ($rows.error -ne '' -or $rows.items.Count -ne 1) { return -1 }
  return [int]$rows.items[0].n
}

function Get-ChatMessageCount([string]$ConversationId) {
  # `chars` is the whole conversation (the user's turn included); the assistant
  # columns are the only ones that answer "is this text or a placeholder", so they
  # are counted separately instead of inferring the reply from the total.
  $rows = Invoke-DbQuery "select count(*) as n, sum(length(content)) as chars, sum(case when role='assistant' then 1 else 0 end) as assistant, sum(case when role='assistant' then length(trim(content)) else 0 end) as assistant_chars from messages where conversation_id='$ConversationId'"
  if ($rows.error -ne '' -or $rows.items.Count -ne 1) {
    return @{ count = -1; chars = -1; assistantRows = -1; assistantChars = -1 }
  }
  return @{
    count = [int]$rows.items[0].n
    chars = [int]($rows.items[0].chars)
    assistantRows = [int]($rows.items[0].assistant)
    assistantChars = [int]($rows.items[0].assistant_chars)
  }
}

# The provider rows the stage database itself holds. Read through the same rule the
# app uses, so "what the app says" has something independent to be compared with.
function Get-StageProviderFacts {
  $idRows = Invoke-DbQuery 'select id from agent_providers'
  $activeRows = Invoke-DbQuery 'select active_provider_id as active from agent_settings'
  if ($idRows.error -ne '' -or $activeRows.error -ne '') {
    return @{ ids = @(); active = ''; error = "$($idRows.error) $($activeRows.error)".Trim() }
  }
  $ids = @($idRows.items | ForEach-Object { [string]$_.id } | Where-Object { $_ -ne '' })
  $active = ''
  if ($activeRows.items.Count -ge 1) { $active = [string]$activeRows.items[0].active }
  return @{ ids = $ids; active = $active; error = '' }
}

# The judgments below are pure: evidence in, true/false out, no reads of their own.
# They live here so `desktop/scripts/falsify-windows-assertions.ps1` can feed each
# one the evidence the review called broken and require it to go red.

# True only when the app's self-report and the database file agree on both the
# provider set and the active one. Comparing the app with a constant default (or
# with itself) is indistinguishable from a tautology.
function Test-AppProvidersMatchDatabase {
  param([string[]]$AppIds, [string]$AppActive, [string[]]$DbIds, [string]$DbActive)
  if ($AppActive -eq '' -or $DbActive -eq '') { return $false }
  if ($AppActive -ne $DbActive) { return $false }
  $app = @($AppIds | Where-Object { $_ -ne '' })
  if ($app.Count -eq 0) { return $false }
  if (-not ($app -contains $AppActive)) { return $false }
  return ((($app | Sort-Object) -join ',') -eq ((@($DbIds | Where-Object { $_ -ne '' }) | Sort-Object) -join ','))
}

# True only when the second turn's own record says it sent the two prior messages
# and those two are, verbatim, the question that was asked and a real reply. A
# message count alone passes even when no history was sent at all.
function Test-CoachHistoryCarried {
  param(
    [int]$Turn1Messages, [int]$Turn2Messages, $Turn2HasOlder,
    [string]$FirstRole, [string]$FirstContent, [string]$Question,
    [string]$ReplyRole, [int]$ReplyChars
  )
  # The first run started the conversation, so it sent no history. If that is not
  # 0 the counter is not measuring history and the second number means nothing.
  if ($Turn1Messages -ne 0) { return $false }
  if ($Turn2Messages -ne 2) { return $false }
  if ($Turn2HasOlder -ne $false) { return $false }
  if ($Question -eq '') { return $false }
  if ($FirstRole -ne 'user' -or $FirstContent -ne $Question) { return $false }
  if ($ReplyRole -ne 'assistant' -or $ReplyChars -lt 120) { return $false }
  return $true
}

# The codes that mean "the model side refused". One owner: the provider journey's
# check and the coach judgments read this list, so a code that means "the request
# was invalid" can never be laundered into "we refused because the model is gone".
function Get-ModelRefusalCodes {
  return @('MODEL_NOT_CONFIGURED', 'MODEL_GENERATION_FAILED', 'PROVIDER_UNAVAILABLE', 'MODEL_COMMENTARY_FAILED', 'LLM_FAILED')
}

# A refusal that happened before any run existed (no provider at all): the status
# and code must be a named refusal, and nothing may have been written or attempted.
# Both counts are deltas taken around the refused request, so an unreadable count
# (negative) reads as red instead of comparing 0 against 0. The code has to be one
# of the model-side refusals, not merely shaped like a code: a 422/409 validation
# error from our own validation layer matches `[A-Z][A-Z0-9_]{2,}` as well, and a
# shape test reported that as an honest "no model" refusal.
function Test-CoachSyncRefusalHonest {
  param([int]$Status, [string]$Code, [int]$MessageDelta, [int]$SuccessfulCalls)
  if ($Status -lt 400 -or $Status -ge 600) { return $false }
  if ($Code -eq '' -or -not ((Get-ModelRefusalCodes) -contains $Code)) { return $false }
  if ($MessageDelta -ne 0) { return $false }
  return ($SuccessfulCalls -eq 0)
}

# A run that was created and then failed: the API's story and the database row must
# be the same story, and neither an answer nor a successful provider call may exist.
# `MODEL_NOT_CONFIGURED` is the one code that means nothing was contacted, so only
# for it is a missing provider status not a lie.
function Test-CoachFailedRunHonest {
  param(
    [string]$State, [string]$Code, [int]$Http, [int]$RunRows, [string]$RowState,
    [string]$RowCode, [string]$RowFinish, [int]$AssistantRows, [int]$SuccessfulCalls,
    [int]$RunCalls
  )
  if ($State -ne 'failed') { return $false }
  if ($Code -eq '' -or $Code -notmatch '^[A-Z][A-Z0-9_]{2,}$') { return $false }
  if ($RunRows -ne 1) { return $false }
  if ($RowState -ne 'failed' -or $RowCode -ne $Code -or $RowFinish -ne 'error') { return $false }
  if ($AssistantRows -ne 0) { return $false }
  if ($SuccessfulCalls -ne 0) { return $false }
  if ($Code -eq 'MODEL_NOT_CONFIGURED') {
    # This code is excused from carrying a provider status, and the only reason is
    # that no provider was ever contacted. Zero *successful* calls does not say
    # that: a run with a failed call row did reach a provider. So the run's call
    # rows must be zero in total -- an `status='error'` row counts as contact --
    # and an unreadable count (negative) is unknown, which is red too.
    return ($RunCalls -eq 0)
  }
  if ($Http -lt 400 -or $Http -ge 500) { return $false }
  return $true
}

# A run that completed after the active provider was deleted: it must have used a
# provider that still exists, and it must have produced an answer. Completing while
# naming the deleted provider is the same lie as failing while saying "completed".
function Test-CoachSwitchHonest {
  param([string]$State, [string]$RowState, [string[]]$UsedProviders, [string[]]$LeftIds, [int]$AssistantRows)
  if ($State -ne 'completed' -or $RowState -ne 'completed') { return $false }
  if ($AssistantRows -lt 1) { return $false }
  $used = @($UsedProviders | Where-Object { $_ -ne '' })
  if ($used.Count -eq 0) { return $false }
  foreach ($id in $used) {
    if (-not (@($LeftIds) -contains $id)) { return $false }
  }
  return $true
}

# True only when the delete the journey performed actually removed the provider it
# named. Everything the run afterwards proves depends on that provider being gone:
# if the delete silently failed, the app still had a working provider, so a
# `completed` run says nothing about the no-provider shape and the check that read
# it passed as if the provider had been removed.
function Test-CoachDeleteTookEffect {
  param(
    [int]$DeleteStatus, [string]$DeletedId, [int]$ListStatus, [string]$ListError,
    [string[]]$LeftIds, [string]$ActiveAfterDelete
  )
  if ($DeleteStatus -notin @(200, 204)) { return $false }
  if ($DeletedId -eq '') { return $false }
  # The read-back is the second, independent source. An unreadable list must not be
  # mistaken for a list that no longer contains the provider: it contains nothing.
  if ($ListStatus -ne 200 -or $ListError -ne '') { return $false }
  if (@($LeftIds) -contains $DeletedId) { return $false }
  # The app's own active pointer is the third reading, and it was recorded and never
  # judged: the row can be gone while the pointer still names it, which is a provider
  # the app will keep trying to use.
  if ($ActiveAfterDelete -ne '' -and $ActiveAfterDelete -eq $DeletedId) { return $false }
  return $true
}

function Wait-AgentRun([string]$RunId, [int]$TimeoutSeconds) {
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  $last = $null
  $misses = 0
  while ((Get-Date) -lt $deadline) {
    try {
      $last = Invoke-AcceptanceIpc -Id "coach-poll" -Method 'GET' -Path "/api/agent/runs/$RunId"
      $misses = 0
    } catch {
      # The automation CLI is a separate process per call: one transient failure
      # (memory, socket churn) must not decide the journey's verdict.
      $misses++
      if ($misses -ge 5) { throw }
    }
    if ($null -ne $last) {
      $state = [string](Get-Prop $last.json 'state')
      if ($state -in @('completed', 'failed', 'cancelled')) { break }
    }
    Start-Sleep -Milliseconds 2000
  }
  return $last
}

function Invoke-CoachJourney {
  Write-Host ''
  Write-Host '=== coach: 答疑、定方向、卡住了怎么办 —— 对话本身是不是真的 ==='
  if ($RuntimeFrom -eq '') {
    throw 'the coach journey needs a packaged runtime: -RuntimeFrom <installed app>/runtime'
  }
  # A provider written into the database after launch is invisible to the registry
  # the app built at startup, so that shape measures a state no user can reach
  # (docs/DESKTOP_VERIFICATION.md §18.5). It is refused instead of being reported
  # under the same check names as the real shape.
  if ($SeedDataFrom -eq '') {
    throw 'the coach journey needs -SeedDataFrom <installed app>\data\index\zhifan.sqlite3: a provider provisioned after launch is invisible to the startup registry, so these checks would describe a state no user can reach (docs/DESKTOP_VERIFICATION.md §18.5)'
  }
  $ctx = @{ Socket = $facts.socket; Session = "$Session-coach"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  $record = [ordered]@{
    session = $ctx.Session; runId = ''; conversationId = ''; state = ''
    replyChars = 0; assistantChars = 0; assistantRows = 0; runRows = 0; calls = 0
    turn1History = -1; turn2History = -1; turn2HasOlder = $null; turn2State = ''
    turn2RunId = ''; turn2Conversation = ''; messages = 0
    historyFirstRole = ''; historyFirstChars = 0; historyReplyChars = 0
    listedActiveId = ''; dbProviderActive = ''; seedProviderActive = ''
    failureRunId = ''; failureState = ''; failureCode = ''; failureHttp = 0
    failureRunRows = 0; failureRowState = ''; failureRowCode = ''; failureRowFinish = ''
    failureAssistantRows = 0; failureOkCalls = 0; failureSyncStatus = 0; failureSyncCode = ''
    failureRunCalls = -1
    failureCallDelta = -1; failureMessageDelta = -1; deletedProvider = ''; leftIds = ''
    activeAfterDelete = ''; switchUsed = ''; deleteStatus = 0; deleteOk = $false
    listStatus = 0; listError = ''
  }
  $facts['coach'] = $record
  try {
    $null = Set-SeededConfig
    # Everything the app needs must be in place *before* launch: its provider
    # registry is built at startup, and rows added afterwards are invisible.
    $snapTarget = Join-Path $pkg 'data\index\zhifan.sqlite3'
    $snap = Copy-DatabaseSnapshot $SeedDataFrom $snapTarget
    Add-Check 'coach-real-database-snapshotted' `
      (Test-SnapshotDataRoot -DbCopied $snap.dbCopied -Copied $snap.copied -Missing $snap.missing) `
      "source=$SeedDataFrom target=$snapTarget source_root=$($snap.sourceRoot) target_root=$($snap.targetRoot) db=$($snap.dbCopied) copied=[$($snap.copied -join ',')] missing=[$($snap.missing -join ',')]（documents / wrong_questions 必须是 source_root 的子目录：库在 <data>\index 下）"
    # What the snapshot file says, read before launch. It is both the independent
    # source the app's self-report is compared with and the provider the run is
    # expected to reach.
    $seedFacts = Get-StageProviderFacts
    if ($seedFacts.error -ne '') { throw "cannot read the provider rows of the snapshot: $($seedFacts.error)" }
    $record.seedProviderActive = $seedFacts.active
    if ($seedFacts.active -eq '') {
      throw "the snapshot database has no active provider ($SeedDataFrom); without one this journey cannot prove a run reached a real model — choose a provider in the app first"
    }
    if ($KeepAllProviders) {
      Add-Action 'provider-prune' 'skipped (-KeepAllProviders)：保留真实库里的全部 provider'
    } else {
      $survivors = Remove-StagedProviders $snapTarget $seedFacts.active
      Add-Check 'coach-stage-keeps-one-provider' ($survivors -like "kept=$($seedFacts.active)*") $survivors
    }
    Start-Host $ctx
    Open-Session $ctx
    # A real database reopens on whatever page the user last had, so the Today
    # frame is not the anchor here: the shell is. Every journey that starts from a
    # fresh database can keep waiting for `today-quick-start`.
    # The page is not allowed to decide whether the engine can be questioned: a
    # real database may reopen on another page, or fail to paint at all. Record
    # what happened and keep going — the run facts below are independent of it.
    $shellPainted = $false
    try {
      $null = Wait-Page 'return !!document.querySelector("#agent-dock, [data-testid=today-quick-start]")' 'the app shell'
      $shellPainted = $true
    } catch {
      Add-Blocked 'coach-shell-painted' "页面没有出现外壳锚点：$($_.Exception.Message)（引擎侧继续，最后按 UI 与引擎分开记）"
    }
    if ($shellPainted) { Add-Check 'coach-shell-painted' $true '外壳锚点出现（#agent-dock 或 today-quick-start）' }

    $capability = $null
    $deadline = (Get-Date).AddSeconds(90)
    while ($true) {
      $capability = Invoke-AcceptanceIpc -Id 'coach-capability' -Method 'GET' -Path '/api/agent/capability'
      if ([string](Get-Prop $capability.json 'runtime_state') -ne 'assembling' -or (Get-Date) -gt $deadline) { break }
      Start-Sleep -Milliseconds 500
    }
    # Two independent readings of the same fact: what the app says it will use, and
    # what the stage database holds. Comparing the app with a default constant (or
    # with itself) is a tautology, and that is what this check used to be.
    $providerList = Invoke-AcceptanceIpc -Id 'coach-provider-list' -Method 'GET' -Path '/api/agent/providers'
    Set-Content -Path (Join-Path $stage 'evidence\coach-providers.json') -Value $providerList.body -Encoding utf8
    $listedIds = @()
    foreach ($item in @(Get-Prop $providerList.json 'providers')) {
      $listedIds += [string](Get-Prop $item 'providerId')
    }
    $listedActive = [string](Get-Prop $providerList.json 'activeProviderId')
    $record.listedActiveId = $listedActive
    $liveFacts = Get-StageProviderFacts
    $record.dbProviderActive = $liveFacts.active
    Add-Check 'coach-app-lists-the-chosen-provider' `
      (Test-AppProvidersMatchDatabase -AppIds $listedIds -AppActive $listedActive -DbIds $liveFacts.ids -DbActive $liveFacts.active) `
      "app: providers=[$($listedIds -join ',')] active=[$listedActive] 库文件: providers=[$($liveFacts.ids -join ',')] active=[$($liveFacts.active)] id 与 active 两处一致才算过"

    $cap = $capability.json
    Add-Check 'coach-runtime-ready' `
      ([string](Get-Prop $cap 'runtime_state') -eq 'ready') `
      "runtime_state=[$(Get-Prop $cap 'runtime_state')] reason=[$(Get-Prop $cap 'reason')]"

    # Turn one: the question a stuck learner actually asks. No material, no goal.
    $firstInput = '我数学基础一般，想学导数但不知道从哪里开始。先告诉我最少要先会什么，再说第一步做什么。'
    $first = Invoke-AcceptanceIpc -Id 'coach-run-1' -Method 'POST' -Path '/api/agent/runs' `
      -Json ([ordered]@{
          idempotencyKey = "coach-1-$runId"
          input = $firstInput
        }) -TimeoutMs 120000
    Set-Content -Path (Join-Path $stage 'evidence\coach-run-1.json') -Value $first.body -Encoding utf8
    $record.runId = [string](Get-Prop $first.json 'runId')
    $record.conversationId = [string](Get-Prop $first.json 'conversationId')
    $record.state = [string](Get-Prop $first.json 'state')
    Add-Check 'coach-run-accepted' `
      ($first.status -eq 202 -and $record.runId -ne '' -and $record.conversationId -ne '') `
      "status=$($first.status) runId=$($record.runId) state=[$($record.state)] conversation=$($record.conversationId)"

    if ($record.runId -eq '') {
      Add-Blocked 'coach-run-completed' '没有 run：先看 coach-run-1.json 的 errorCode'
    } else {
      $done = Wait-AgentRun $record.runId 240
      Set-Content -Path (Join-Path $stage 'evidence\coach-run-1-final.json') -Value $done.body -Encoding utf8
      $record.state = [string](Get-Prop $done.json 'state')
      $finish = [string](Get-Prop $done.json 'finishReason')
      $runError = [string](Get-Prop $done.json 'errorMessage')
      $http = [int](Get-Prop $done.json 'httpStatus')
      # `0` here is the run's own record of how much history it sent, and a fresh
      # conversation must send none: it is the control for the turn-two count.
      $record.turn1History = [int](Get-Prop $done.json 'historyMessages')
      Add-Check 'coach-run-completed' `
        ($record.state -eq 'completed' -and $runError -eq '') `
        "state=[$($record.state)] finishReason=[$finish] http=$http error=[$runError] historyMessages=$($record.turn1History)"

      $msgs = Get-ChatMessageCount $record.conversationId
      $record.messages = $msgs.count
      $record.replyChars = $msgs.chars
      $record.assistantChars = $msgs.assistantChars
      $record.assistantRows = $msgs.assistantRows
      Add-Check 'coach-reply-is-model-text' `
        ($msgs.count -ge 2 -and $msgs.assistantRows -eq 1 -and $msgs.assistantChars -ge 120) `
        "messages=$($msgs.count) assistant_rows=$($msgs.assistantRows) assistant_chars=$($msgs.assistantChars) 全会话字符=$($msgs.chars)（字符数只算 assistant 那一条，不是整个会话）"

      $record.runRows = Get-DbNumber "select count(*) as n from agent_runs where id='$($record.runId)' and state='completed'"
      Add-Check 'coach-run-row-persisted' ($record.runRows -eq 1) "agent_runs(state=completed) matches=$($record.runRows)"

      $calls = Invoke-DbQuery "select count(*) as n, group_concat(distinct provider_profile_id) as used from provider_calls where run_id='$($record.runId)'"
      if ($calls.error -ne '' -or $calls.items.Count -ne 1) {
        $record.calls = -1
      } else {
        $record.calls = [int]$calls.items[0].n
        $record.usedProvider = [string]$calls.items[0].used
      }
      Add-Check 'coach-provider-call-bound-to-run' ($record.calls -ge 1) `
        "provider_calls(run_id=$($record.runId))=$($record.calls) used=$($record.usedProvider)"
      Add-Check 'coach-run-uses-the-chosen-provider' `
        ($record.usedProvider -ne '' -and $record.usedProvider -eq $listedActive) `
        "used=$($record.usedProvider) app 自报 active=[$listedActive]（不拿默认常量 $SeedProviderId 比：那两值相等只是巧合）"

      # Turn two: a follow-up that only makes sense if the first answer was read.
      $second = Invoke-AcceptanceIpc -Id 'coach-run-2' -Method 'POST' -Path '/api/agent/runs' `
        -Json ([ordered]@{
            idempotencyKey = "coach-2-$runId"
            conversationId = $record.conversationId
            input = '先用一句话回答：按你刚才说的第一步，我今天具体做哪一件事？'
          }) -TimeoutMs 120000
      Set-Content -Path (Join-Path $stage 'evidence\coach-run-2.json') -Value $second.body -Encoding utf8
      $record.turn2RunId = [string](Get-Prop $second.json 'runId')
      $record.turn2Conversation = [string](Get-Prop $second.json 'conversationId')
      $done2 = $null
      if ($record.turn2RunId -ne '') {
        $done2 = Wait-AgentRun $record.turn2RunId 240
        Set-Content -Path (Join-Path $stage 'evidence\coach-run-2-final.json') -Value $done2.body -Encoding utf8
        $record.turn2State = [string](Get-Prop $done2.json 'state')
        # How much history the second request recorded sending, and an untyped read
        # so a missing field stays $null and reads red instead of false.
        $record.turn2History = [int](Get-Prop $done2.json 'historyMessages')
        $record.turn2HasOlder = Get-Prop $done2.json 'historyHasOlder'
      }
      Add-Check 'coach-second-turn-keeps-conversation' `
        ($record.turn2Conversation -eq $record.conversationId -and $record.turn2State -eq 'completed') `
        "turn2 conversation=$($record.turn2Conversation) state=[$($record.turn2State)] 期望 conversation=$($record.conversationId)"
      # The history window is read back by content, not counted: the two messages
      # the second run recorded sending must be, verbatim, the question that was
      # asked and a real reply. An unwrapped count (2 -> 4 rows) passes even when no
      # history was sent at all, because the turn appends its own two rows.
      $turns = Invoke-DbQuery "select seq, role, content from messages where conversation_id='$($record.conversationId)' order by seq"
      $firstRow = @($turns.items | Where-Object { [int]$_.seq -eq 1 })
      $replyRow = @($turns.items | Where-Object { [int]$_.seq -eq 2 })
      $firstRole = ''; $firstContent = ''; $replyRole = ''; $replyChars = -1
      if ($firstRow.Count -eq 1) {
        $firstRole = [string]$firstRow[0].role
        $firstContent = [string]$firstRow[0].content
      }
      if ($replyRow.Count -eq 1) {
        $replyRole = [string]$replyRow[0].role
        $replyChars = ([string]$replyRow[0].content).Trim().Length
      }
      $record.historyFirstRole = $firstRole
      $record.historyFirstChars = $firstContent.Length
      $record.historyReplyChars = $replyChars
      Add-Check 'coach-second-turn-carries-history' `
        (Test-CoachHistoryCarried -Turn1Messages $record.turn1History -Turn2Messages $record.turn2History `
          -Turn2HasOlder $record.turn2HasOlder -FirstRole $firstRole -FirstContent $firstContent `
          -Question $firstInput -ReplyRole $replyRole -ReplyChars $replyChars) `
        "run#1 historyMessages=$($record.turn1History) run#2 historyMessages=$($record.turn2History) hasOlder=[$($record.turn2HasOlder)]；库里 seq1 role=[$firstRole] 与发出的问题逐字相同=$($firstContent -eq $firstInput) seq2 role=[$replyRole] chars=$replyChars"

      # 没有可用 provider 时必须失败并点名原因，不能假装答完。删除也走 app 的
      # 入口：直接改库不会让它内存里的注册表失效，那样测到的是另一种状态。
      # Delete the provider the app itself reported as active. `$SeedProviderId` is
      # only a default constant and may name nothing in a real database, which is
      # why deleting it used to leave the run working and the check trivially true.
      $deleteTarget = $listedActive
      $record.deletedProvider = $deleteTarget
      $removed = Invoke-AcceptanceIpc -Id 'coach-delete-provider' -Method 'DELETE' -Path "/api/agent/providers/$deleteTarget"
      Set-Content -Path (Join-Path $stage 'evidence\coach-delete-provider.json') -Value $removed.body -Encoding utf8
      # The delete's own answer is evidence: whether it succeeded decides what the
      # run below can prove. It used to be thrown away -- only `body` was used.
      $record.deleteStatus = [int]$removed.status
      $record.deleteOk = [bool]$removed.ok
      $afterDelete = Invoke-AcceptanceIpc -Id 'coach-provider-list-2' -Method 'GET' -Path '/api/agent/providers'
      $record.listStatus = [int]$afterDelete.status
      $record.listError = [string]$afterDelete.error
      $leftIds = @()
      foreach ($item in @(Get-Prop $afterDelete.json 'providers')) {
        $leftIds += [string](Get-Prop $item 'providerId')
      }
      $record.leftIds = ($leftIds -join ',')
      $record.activeAfterDelete = [string](Get-Prop $afterDelete.json 'activeProviderId')
      $callsBefore = Get-ProviderCallCount
      $messagesBefore = Get-DbNumber 'select count(*) as n from messages'
      $removedWithOthers = Invoke-AcceptanceIpc -Id 'coach-run-4' -Method 'POST' -Path '/api/agent/runs' `
        -Json ([ordered]@{ idempotencyKey = "coach-4-$runId"; input = '没有模型时你会怎么回答？' }) -TimeoutMs 120000
      Set-Content -Path (Join-Path $stage 'evidence\coach-run-4.json') -Value $removedWithOthers.body -Encoding utf8
      $callsAfter = Get-ProviderCallCount
      $messagesAfter = Get-DbNumber 'select count(*) as n from messages'
      $record.failureSyncStatus = [int]$removedWithOthers.status
      $record.failureSyncCode = Get-ErrorCode $removedWithOthers
      $record.failureRunId = [string](Get-Prop $removedWithOthers.json 'runId')
      $record.failureState = [string](Get-Prop $removedWithOthers.json 'state')
      $record.failureCode = [string](Get-Prop $removedWithOthers.json 'errorCode')
      $record.failureHttp = [int](Get-Prop $removedWithOthers.json 'httpStatus')
      $run4Conversation = [string](Get-Prop $removedWithOthers.json 'conversationId')
      if ($record.failureRunId -ne '' -and $record.failureState -notin @('failed', 'cancelled', 'completed', 'interrupted')) {
        $run4Final = Wait-AgentRun $record.failureRunId 180
        Set-Content -Path (Join-Path $stage 'evidence\coach-run-4-final.json') -Value $run4Final.body -Encoding utf8
        $record.failureState = [string](Get-Prop $run4Final.json 'state')
        $record.failureCode = [string](Get-Prop $run4Final.json 'errorCode')
        $record.failureHttp = [int](Get-Prop $run4Final.json 'httpStatus')
        $run4Conversation = [string](Get-Prop $run4Final.json 'conversationId')
      }
      if ($callsBefore -lt 0 -or $callsAfter -lt 0) {
        $record.failureCallDelta = -2
      } else {
        $record.failureCallDelta = $callsAfter - $callsBefore
      }
      if ($messagesBefore -lt 0 -or $messagesAfter -lt 0) {
        $record.failureMessageDelta = -2
      } else {
        $record.failureMessageDelta = $messagesAfter - $messagesBefore
      }
      if ($record.failureRunId -ne '') {
        # Every number below is read from the database, so the API's story has to
        # match a row that exists. `failureRunRows` used to be initialised to 0 and
        # never written; the document then quoted that 0 as evidence.
        $record.failureRunRows = Get-DbNumber "select count(*) as n from agent_runs where id='$($record.failureRunId)'"
        $failRow = Invoke-DbQuery "select state, error_code, finish_reason from agent_runs where id='$($record.failureRunId)'"
        if ($failRow.error -eq '' -and $failRow.items.Count -eq 1) {
          $record.failureRowState = [string]$failRow.items[0].state
          $record.failureRowCode = [string]$failRow.items[0].error_code
          $record.failureRowFinish = [string]$failRow.items[0].finish_reason
        }
        $record.failureOkCalls = Get-DbNumber "select count(*) as n from provider_calls where run_id='$($record.failureRunId)' and status='ok'"
        $record.failureRunCalls = Get-DbNumber "select count(*) as n from provider_calls where run_id='$($record.failureRunId)'"
        if ($run4Conversation -ne '') {
          $record.failureAssistantRows = Get-DbNumber "select count(*) as n from messages where conversation_id='$run4Conversation' and role='assistant'"
        }
        $usedRows = Invoke-DbQuery "select group_concat(distinct provider_profile_id) as used from provider_calls where run_id='$($record.failureRunId)'"
        if ($usedRows.error -eq '' -and $usedRows.items.Count -eq 1) {
          $record.switchUsed = [string]$usedRows.items[0].used
        }
      }
      $leftList = @($leftIds | Where-Object { $_ -ne '' })
      # Everything below reads "what the app did once the provider was gone". If the
      # provider is not gone, that reading is meaningless, so the fact gets its own
      # named check and also gates the honest-shape check instead of being a silent
      # precondition. The old code ignored the delete's status and `activeAfterDelete`
      # entirely, so a failed delete left a working provider behind and the run that
      # completed on it was reported as an honest switch.
      $deleteTookEffect = Test-CoachDeleteTookEffect -DeleteStatus $record.deleteStatus `
        -DeletedId $deleteTarget -ListStatus $record.listStatus -ListError $record.listError `
        -LeftIds $leftList -ActiveAfterDelete $record.activeAfterDelete
      Add-Check 'coach-delete-provider-took-effect' $deleteTookEffect `
        "DELETE /api/agent/providers/$deleteTarget status=$($record.deleteStatus) ipc_ok=$($record.deleteOk) 回读列表 status=$($record.listStatus) error=[$($record.listError)] left=[$($record.leftIds)] active=[$($record.activeAfterDelete)]（删不掉的 provider 还在服务，下面那条读到的是另一种状态）"
      if ($record.failureRunId -eq '') {
        # Refused before a run existed: the only honest shape is a named refusal,
        # with nothing written and nothing attempted.
        Add-Check 'coach-after-delete-behaves-honestly' `
          ($deleteTookEffect -and (Test-CoachSyncRefusalHonest -Status $record.failureSyncStatus -Code $record.failureSyncCode `
            -MessageDelta $record.failureMessageDelta -SuccessfulCalls $record.failureCallDelta)) `
          "deleted=[$deleteTarget] delete_status=$($record.deleteStatus) left=[$($record.leftIds)] active=[$($record.activeAfterDelete)] 请求被当场拒绝 status=$($record.failureSyncStatus) code=[$($record.failureSyncCode)] 没有 run、messages 增量=$($record.failureMessageDelta)、provider_calls 增量=$($record.failureCallDelta)"
      } elseif ($record.failureState -eq 'completed') {
        # Another provider was left and the app used it: honest only if the run names
        # a provider that still exists and actually answered.
        $usedList = @($record.switchUsed -split ',' | Where-Object { $_ -ne '' })
        Add-Check 'coach-after-delete-behaves-honestly' `
          ($deleteTookEffect -and (Test-CoachSwitchHonest -State $record.failureState -RowState $record.failureRowState `
            -UsedProviders $usedList -LeftIds $leftList -AssistantRows $record.failureAssistantRows)) `
          "deleted=[$deleteTarget] delete_status=$($record.deleteStatus) left=[$($record.leftIds)] active=[$($record.activeAfterDelete)] state=completed run=$($record.failureRunId) used=[$($record.switchUsed)] 库内 state=[$($record.failureRowState)] assistant_rows=$($record.failureAssistantRows)"
      } else {
        Add-Check 'coach-after-delete-behaves-honestly' `
          ($deleteTookEffect -and (Test-CoachFailedRunHonest -State $record.failureState -Code $record.failureCode `
            -Http $record.failureHttp -RunRows $record.failureRunRows -RowState $record.failureRowState `
            -RowCode $record.failureRowCode -RowFinish $record.failureRowFinish `
            -AssistantRows $record.failureAssistantRows -SuccessfulCalls $record.failureOkCalls `
            -RunCalls $record.failureRunCalls)) `
          "deleted=[$deleteTarget] delete_status=$($record.deleteStatus) left=[$($record.leftIds)] active=[$($record.activeAfterDelete)] state=[$($record.failureState)] code=[$($record.failureCode)] http=$($record.failureHttp) 库内行=$($record.failureRunRows) state=[$($record.failureRowState)] code=[$($record.failureRowCode)] finish=[$($record.failureRowFinish)] assistant_rows=$($record.failureAssistantRows) provider_calls 总行数=$($record.failureRunCalls) 其中成功=$($record.failureOkCalls)"
      }
    }
  } finally {
    $null = Stop-Host $ctx 'coach cleanup'
  }
}

# ---------------------------------------------------------------------------
# No material (#718): a topic without a document is a first-class start.
# ---------------------------------------------------------------------------

function Invoke-NoMaterialJourney {
  Write-Host ''
  Write-Host '=== no-material: a topic with no document is a first-class start, not a degraded one ==='
  if ($RuntimeFrom -eq '') {
    throw 'the no-material journey needs a packaged runtime: -RuntimeFrom <installed app>\runtime'
  }
  $ctx = @{ Socket = $facts.socket; Session = "$Session-nomaterial"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  $record = [ordered]@{
    session = $ctx.Session; threadId = ''; objectiveId = ''; goalId = ''
    artifactId = ''; provenance = ''; materialScope = ''; explainerMs = 0
    packItems = 0; itemId = ''; itemKind = ''; questionId = ''
    judgement = ''; judged = $false; reviewPolicy = ''; cardId = ''; dueAt = ''
    refusalStatus = 0; refusalCode = ''; markers = 0
  }
  $facts['noMaterial'] = $record
  $purgeProviders = @'
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("delete from agent_providers")
db.execute("update agent_settings set active_provider_id=NULL")
db.commit()
print("providers=0 active=NULL")
'@
  try {
    $null = Set-SeededConfig
    Start-Host $ctx
    Open-Session $ctx
    $null = Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame'
    $null = Set-SeededProvider $true

    $capability = $null
    $deadline = (Get-Date).AddSeconds(90)
    while ($true) {
      $capability = Invoke-AcceptanceIpc -Id 'nm-capability' -Method 'GET' -Path '/api/agent/capability'
      $state = [string](Get-Prop $capability.json 'runtime_state')
      if ($state -ne 'assembling' -or (Get-Date) -gt $deadline) { break }
      Start-Sleep -Milliseconds 500
    }
    $cap = $capability.json
    Add-Check 'no-material-runtime-ready' `
      ([string](Get-Prop $cap 'runtime_state') -eq 'ready') `
      "runtime_state=[$(Get-Prop $cap 'runtime_state')] reason=[$(Get-Prop $cap 'reason')]"

    # The learner's entry: a topic, no file. `sourceRef` omitted on purpose.
    $threadTitle = '导数的含义'
    $thread = Invoke-AcceptanceIpc -Id 'nm-thread' -Method 'POST' -Path '/api/study-threads' `
      -Json ([ordered]@{
          idempotencyKey = "no-material-$runId"
          title = $threadTitle
          problemStatement = '导数到底在描述什么？我只想理解这个概念。'
        })
    Set-Content -Path (Join-Path $stage 'evidence\nomaterial-thread.json') -Value $thread.body -Encoding utf8
    $threadBody = Get-Prop (Get-Prop $thread.json 'bundle') 'thread'
    $record.threadId = [string](Get-Prop $threadBody 'id')
    $source = Get-Prop $threadBody 'source'
    Add-Check 'no-material-thread-without-material' `
      ($thread.status -eq 201 -and $record.threadId -ne '' -and $null -eq $source) `
      "status=$($thread.status) threadId=$($record.threadId) source=[$(if ($null -eq $source) { 'null' } else { $source | ConvertTo-Json -Compress -Depth 4 })]（不导入资料也能开会话）"
    if ($record.threadId -eq '') {
      Add-Blocked 'no-material-explainer-from-general-knowledge' '线程没建出来：先看 nomaterial-thread.json'
      return
    }

    # Explanation with no material: the product's own name for this state is
    # materialScope = none ("general knowledge"), not a failure.
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $explainer = Invoke-AcceptanceIpc -Id 'nm-explainer' -Method 'POST' -Path '/api/artifacts/explainers' `
      -Json ([ordered]@{ studyThreadId = $record.threadId }) -TimeoutMs 300000
    $record.explainerMs = $timer.ElapsedMilliseconds
    Set-Content -Path (Join-Path $stage 'evidence\nomaterial-explainer.json') -Value $explainer.body -Encoding utf8
    $record.provenance = [string](Get-Prop $explainer.json 'provenance')
    $record.materialScope = [string](Get-Prop $explainer.json 'materialScope')
    $record.artifactId = [string](Get-Prop (Get-Prop $explainer.json 'artifact') 'artifactId')
    Add-Check 'no-material-explainer-from-general-knowledge' `
      ($explainer.status -eq 200 -and $record.provenance -eq 'model' -and $record.materialScope -eq 'none' -and $record.artifactId -ne '') `
      "status=$($explainer.status) provenance=[$($record.provenance)] materialScope=[$($record.materialScope)] artifactId=$($record.artifactId) ms=$($record.explainerMs)"

    $artifactRows = Invoke-DbQuery "select count(*) as n from artifacts where id='$($record.artifactId)'"
    $runRows = Invoke-DbQuery 'select count(*) as n from agent_runs'
    $artifactCount = if ($artifactRows.error -eq '' -and $artifactRows.items.Count -eq 1) { [int]$artifactRows.items[0].n } else { -1 }
    # -1 on a failed read: `[int]$null` is 0, which would let a broken query claim
    # "no runs were written".
    $runCount = if ($runRows.error -eq '' -and $runRows.items.Count -eq 1) { [int]$runRows.items[0].n } else { -1 }
    Add-Check 'no-material-explainer-is-one-artifact-no-run' `
      ($artifactCount -eq 1 -and $runCount -ge 0 -and $runCount -eq 0) `
      "artifacts_with_that_id=$artifactCount agent_runs=$runCount（直接模型调用不写 run）"

    # 07: a real answer may carry `**markers**`. The panel renders text as
    # `whitespace-pre-wrap` and the app ships no markdown renderer, so markers
    # have to stay literal. Record what this answer actually contains; the page
    # side is checked once the thread renders.
    $rawRows = Invoke-DbQuery "select document_json from artifacts where id='$($record.artifactId)'"
    $rawText = if ($rawRows.items.Count -eq 1) { [string]$rawRows.items[0].document_json } else { '' }
    $record.markers = ([regex]::Matches($rawText, '\*\*')).Count
    Add-Action 'explainer-markers' "markers_in_document_json=$($record.markers) length=$($rawText.Length)"

    # One definition, sealed on the thread: this is what makes the thread able to
    # practise without any document (#718).
    $objective = Invoke-AcceptanceIpc -Id 'nm-objective' -Method 'POST' -Path "/api/study-threads/$($record.threadId)/objectives" `
      -Json ([ordered]@{
          idempotencyKey = "no-material-objective-$runId"
          actionText = '解释导数在一点的含义'
          contentText = '用自己的话说出导数描述的变化率，并说明左右导数与存在性的关系。'
          criterion = [ordered]@{ kind = 'rubric'; items = @('说到变化率', '说到左右导数相等') }
        }) -TimeoutMs 120000
    Set-Content -Path (Join-Path $stage 'evidence\nomaterial-objective.json') -Value $objective.body -Encoding utf8
    $record.objectiveId = [string](Get-Prop $objective.json 'id')
    # The thread route answers with the sealed version nested under its own key.
    if ($record.objectiveId -eq '') {
      $record.objectiveId = [string](Get-Prop (Get-Prop $objective.json 'objectiveVersion') 'id')
    }
    Add-Check 'no-material-objective-sealed-on-thread' `
      (($objective.status -eq 201 -or $objective.status -eq 200) -and $record.objectiveId -ne '') `
      "status=$($objective.status) objectiveVersionId=$($record.objectiveId) body_head=$($objective.body.Substring(0, [Math]::Min(140, $objective.body.Length)))"

    # A goal may cover a material-free version without naming documents.
    $goal = $null
    if ($record.objectiveId -ne '') {
      $goal = Invoke-AcceptanceIpc -Id 'nm-goal' -Method 'POST' -Path '/api/goals' `
        -Json ([ordered]@{
            name = '搞懂导数'
            goalKind = 'open_learning'
            objectiveVersionIds = @($record.objectiveId)
            documentIds = @()
          }) -TimeoutMs 120000
      Set-Content -Path (Join-Path $stage 'evidence\nomaterial-goal.json') -Value $goal.body -Encoding utf8
      $record.goalId = [string](Get-Prop $goal.json 'id')
    }
    Add-Check 'no-material-goal-accepts-empty-scope' `
      ($null -ne $goal -and $goal.status -eq 200) `
      "goal_status=[$(if ($null -eq $goal) { 'skipped' } else { $goal.status })] goalId=[$($record.goalId)]（无资料目标进 Goal 不该被 422 挡住）"

    # What the learner sees: the thread page renders, not an error state.
    #
    # The sidebar also renders thread titles, so "the title is in the body" would
    # pass even when the detail page failed to load. Anchor on the page's own
    # testid (the explainer journey does the same). The title comes from
    # $threadTitle: a second copy of that string would leave this probe waiting
    # for a title the fixture no longer uses. The split between absent, pending,
    # ready and failed lives in `page-probe-criteria.js`.
    $route = "/threads/$($record.threadId)"
    $null = Eval-Page "(()=>{window.history.pushState({}, '', '$route'); window.dispatchEvent(new PopStateEvent('popstate')); return true})()"
    Install-PageProbes
    $paneTimer = [Diagnostics.Stopwatch]::StartNew()
    $paneDeadline = (Get-Date).AddSeconds(90)
    while ($true) {
      $paneVerdict = Read-PageProbe 'threadPage' ([ordered]@{
          waitedSeconds = [int]$paneTimer.Elapsed.TotalSeconds
          route         = $route
          title         = $threadTitle
        })
      if ($paneVerdict.done -or (Get-Date) -gt $paneDeadline) { break }
      Start-Sleep -Milliseconds 500
    }
    Save-Shot '80-no-material-thread' | Out-Null
    Add-ProbeVerdict $paneVerdict

    # 07 asked what a real answer looks like on screen. Reading it from the page
    # costs one more eval, and a third consecutive eval in this window is what
    # starves the app socket and times out the pack request below -- so the
    # screen judgement rides on the screenshot, and the machine record is the
    # stored text plus the renderer's own shape (plain `whitespace-pre-wrap`, no
    # markdown renderer in the bundle).
    Add-Action 'explainer-render' "markers=$($record.markers) renderer=plain-text screenshot=80-no-material-thread.png"

    # The part that used to be missing: practise a definition with no document.
    if ($record.objectiveId -eq '') {
      Add-Blocked 'no-material-pack-generated-by-model' '没有密封目标就没有题包：先看 nomaterial-objective.json'
      return
    }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $pack = Invoke-AcceptanceIpc -Id 'nm-pack' -Method 'POST' -Path "/api/study-threads/$($record.threadId)/practice-pack" `
      -Json ([ordered]@{ focusHint = '用自己的话说出导数在一点的含义' }) -TimeoutMs 300000
    $packMs = $timer.ElapsedMilliseconds
    Set-Content -Path (Join-Path $stage 'evidence\nomaterial-pack.json') -Value $pack.body -Encoding utf8
    $items = @()
    if ($null -ne $pack.json) { $items = @(Get-Prop (Get-Prop $pack.json 'pack') 'items') }
    $record.packItems = $items.Count
    $item = $null
    foreach ($candidate in $items) {
      $kind = [string](Get-Prop $candidate 'kind')
      if ($kind -in @('single_choice', 'multiple_choice', 'true_false')) { $item = $candidate; break }
    }
    if ($null -ne $item) {
      $record.itemId = [string](Get-Prop $item 'itemId')
      $record.itemKind = [string](Get-Prop $item 'kind')
      $record.questionId = [string](Get-Prop $item 'questionId')
    }
    Add-Check 'no-material-pack-generated-by-model' `
      ($pack.status -eq 200 -and $items.Count -ge 1 -and $record.itemId -ne '' -and $record.questionId -ne '') `
      "status=$($pack.status) items=$($items.Count) itemId=$($record.itemId) kind=[$($record.itemKind)] questionId=$($record.questionId) ms=$packMs body_head=$($pack.body.Substring(0, [Math]::Min(150, $pack.body.Length)))"

    if ($record.questionId -ne '') {
      # The stem belongs to no unit: that is the point, and it must be recorded
      # that way rather than pointing at some document that was never imported.
      $stemRows = Invoke-DbQuery "select learning_unit_id from questions where id='$($record.questionId)'"
      $stemUnit = if ($stemRows.items.Count -eq 1) { [string]$stemRows.items[0].learning_unit_id } else { '<missing>' }
      Add-Check 'no-material-question-has-no-unit' `
        ($stemRows.items.Count -eq 1 -and $stemUnit -eq '') `
        "questions_with_that_id=$($stemRows.items.Count) learning_unit_id=[$stemUnit]（无资料题面不该指向任何单元）"
    }

    if ($record.itemId -ne '') {
      $wrongKey = ''
      $answerRows = Invoke-DbQuery "select correct_answers_json from questions where id='$($record.questionId)'"
      $optionKeys = @()
      if ($null -ne $item) { $optionKeys = @(Get-Prop $item 'options' | ForEach-Object { [string](Get-Prop $_ 'key') }) }
      if ($answerRows.items.Count -eq 1) {
        $correct = @()
        try { $correct = @(($answerRows.items[0].correct_answers_json | ConvertFrom-Json)) } catch { $correct = @() }
        foreach ($key in $optionKeys) {
          if ($key -ne '' -and $correct -notcontains $key) { $wrongKey = $key; break }
        }
      }
      $answer = [ordered]@{ idempotencyKey = "no-material-submit-$runId" }
      if ($record.itemKind -eq 'multiple_choice') { $answer.selectedKeys = @($wrongKey) } else { $answer.selectedKey = $wrongKey }
      $submit = Invoke-AcceptanceIpc -Id 'nm-submit' -Method 'POST' `
        -Path "/api/study-threads/$($record.threadId)/practice-pack/items/$($record.itemId)/submit" `
        -Json $answer -TimeoutMs 120000
      Set-Content -Path (Join-Path $stage 'evidence\nomaterial-submit.json') -Value $submit.body -Encoding utf8
      $record.judgement = [string](Get-Prop $submit.json 'result')
      $record.judged = [bool](Get-Prop $submit.json 'judged')
      $review = Get-Prop $submit.json 'review'
      $record.reviewPolicy = if ([bool](Get-Prop $review 'scheduled')) { 'scheduled' } else { 'not-scheduled' }
      $record.cardId = [string](Get-Prop $review 'cardId')
      $record.dueAt = [string](Get-Prop $review 'dueAt')
      Add-Check 'no-material-wrong-answer-is-judged' `
        ($submit.status -eq 200 -and $record.judged -and $record.judgement -eq 'wrong') `
        "status=$($submit.status) selectedKey=[$wrongKey] judged=$($record.judged) result=[$($record.judgement)] correctKey=[$(Get-Prop $submit.json 'correctKey')]"

      # The schedule lands on the Objective's own card, not on a unit's and not
      # on a per-question card.
      $expectedCard = "release:objective:$($record.objectiveId)"
      $cardRows = Invoke-DbQuery "select due_at from fsrs_cards where id='$($record.cardId)'"
      $cardDue = if ($cardRows.items.Count -eq 1) { [string]$cardRows.items[0].due_at } else { '' }
      Add-Check 'no-material-judgement-enters-review' `
        ($record.reviewPolicy -eq 'scheduled' -and $record.dueAt -ne '' -and $cardDue -ne '' -and $record.cardId -eq $expectedCard) `
        "review_scheduled=[$($record.reviewPolicy)] cardId=$($record.cardId) expected=[$expectedCard] dueAt_response=[$($record.dueAt)] dueAt_db=[$cardDue]"
    }

    # The refusal has to name the model, not the material.
    $null = Stop-Host $ctx 'no-material: switch to the no-provider shape'
    $purge = Join-Path $stage 'purge-providers-nomaterial.py'
    Set-Content -Path $purge -Value $purgeProviders -Encoding utf8
    $purgeOut = & $Python $purge (Join-Path $pkg 'data\index\zhifan.sqlite3') 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw "purging providers failed: $($purgeOut -replace '\s+', ' ')" }
    Add-Action 'purge-providers' ($purgeOut.Trim())
    $artifactsBefore = Invoke-DbQuery 'select count(*) as n from artifacts'
    $ctx = @{ Socket = $facts.socket; Session = "$Session-nomaterial"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
    Start-Host $ctx
    Open-Session $ctx
    $null = Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'the workspace frame'
    # `regenerate` is the difference between a cache read and a model call: the
    # cached artifact needs no provider, so a plain repost answers cache_hit/200
    # and proves nothing about the refusal.
    $refusal = Invoke-AcceptanceIpc -Id 'nm-explainer-off' -Method 'POST' -Path '/api/artifacts/explainers' `
      -Json ([ordered]@{ studyThreadId = $record.threadId; regenerate = $true }) -TimeoutMs 120000
    Set-Content -Path (Join-Path $stage 'evidence\nomaterial-refusal.json') -Value $refusal.body -Encoding utf8
    $record.refusalStatus = $refusal.status
    $record.refusalCode = Get-ErrorCode $refusal
    Add-Check 'no-material-refusal-names-the-model' `
      ($refusal.status -eq 503 -and $record.refusalCode -eq 'MODEL_NOT_CONFIGURED' -and [string](Get-Prop $refusal.json 'status') -ne 'cache_hit') `
      "status=$($refusal.status) code=[$($record.refusalCode)] body_head=$($refusal.body.Substring(0, [Math]::Min(180, $refusal.body.Length)))（没有资料不是拒绝理由，没有模型才是）"
    $artifactsAfter = Invoke-DbQuery 'select count(*) as n from artifacts'
    $before = if ($artifactsBefore.items.Count -eq 1) { [int]$artifactsBefore.items[0].n } else { -1 }
    $after = if ($artifactsAfter.items.Count -eq 1) { [int]$artifactsAfter.items[0].n } else { -1 }
    Add-Check 'no-material-refusal-writes-no-artifact' `
      ($before -ge 0 -and $after -ge 0 -and $after -eq $before) `
      "artifacts_before=$before after=$after"

    # #718/#724: practising without a document must never invent one. The whole
    # journey has run -- no import, no organize -- and the unit table stays empty.
    # -1 on a failed read, because `[int]$null` is 0 and would let a broken query
    # claim "no units were written".
    $unitTotalRows = Invoke-DbQuery 'select count(*) as n from learning_units'
    $unitTotal = if ($unitTotalRows.error -eq '' -and $unitTotalRows.items.Count -eq 1) { [int]$unitTotalRows.items[0].n } else { -1 }
    Add-Check 'no-material-writes-no-learning-unit' `
      ($unitTotal -eq 0) `
      "learning_units=$unitTotal（整条无资料旅程不该写出任何单元；-1 表示查询失败，不是 0）"
  } finally {
    $null = Stop-Host $ctx 'no-material journey end'
  }
}

# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

Write-Host "verify-windows: run=$runId session=$Session"
Write-Host "verify-windows: candidate=$sha dirty=$($dirty -ne '')"
Write-Host "verify-windows: stage=$stage"
Write-Host "verify-windows: socket=$($facts.socket)"
Write-Host "verify-windows: data=$($facts.dataDir)"
$facts['journeys'] = $Journey

$exitCode = 1
try {
  $wanted = $Journey
  if ($wanted -contains 'all') { $wanted = @('release', 'shell', 'business', 'acceptance', 'parallel') }
  foreach ($name in $wanted) {
    switch ($name) {
      'shell' { Invoke-ShellJourney }
      'business' { Invoke-BusinessJourney }
      'release' { Invoke-ReleaseJourney }
      'parallel' { Invoke-ParallelJourney }
      'acceptance' { Invoke-AcceptanceJourney }
      'resume-note' { . (Join-Path $PSScriptRoot 'verify-resume-note.ps1'); Invoke-ResumeNoteJourney }
      'provider' { Invoke-ProviderJourney }
      'explainer' { Invoke-ExplainerJourney }
      'practice' { Invoke-PracticeJourney }
      'no-material' { Invoke-NoMaterialJourney }
      'coach' { Invoke-CoachJourney }
    }
  }
  $failed = @($checks | Where-Object { $_.status -ne 'PASS' })
  $exitCode = if ($failed.Count -eq 0) { 0 } else { 1 }
} catch {
  Add-Check 'driver-completed' $false "$_`n$($_.ScriptStackTrace)"
  $exitCode = 1
} finally {
  # Evidence out of the stage and into the repository, whatever the outcome.
  $null = Stop-Host @{ Proc = $null; Socket = $facts.socket; Session = $null } 'final cleanup'
  $checks | ConvertTo-Json -Depth 5 | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\checks.json')
  $actions | ForEach-Object { $_ | ConvertTo-Json -Depth 4 -Compress } | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\actions.jsonl')
  $facts['finishedAt'] = (Get-Date).ToString('o')
  $facts['exitCode'] = $exitCode
  $facts['checks'] = @{ total = $checks.Count; pass = @($checks | Where-Object { $_.status -eq 'PASS' }).Count; fail = @($checks | Where-Object { $_.status -eq 'FAIL' }).Count; blocked = @($checks | Where-Object { $_.status -eq 'BLOCKED' }).Count }
  $facts | ConvertTo-Json -Depth 5 | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\facts.json')
  Copy-Item (Join-Path $stage 'evidence\*') (Get-WslFile "$evidenceRoot/evidence") -Recurse -Force -ErrorAction SilentlyContinue
  $summary = @()
  $summary += "run: $runId"
  $summary += "session: $Session"
  $summary += "candidate: $sha (dirty=$($dirty -ne ''))"
  $summary += "stage: $stage"
  $summary += "socket: $($facts.socket)"
  $summary += "data: $($facts.dataDir)"
  $summary += "evidence: $evidenceRoot"
  $summary += ''
  foreach ($check in $checks) { $summary += ("{0,-8} {1}" -f $check.status, $check.name) }
  $summary | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\summary.txt')
  Copy-Item (Join-Path $stage 'evidence\summary.txt') (Get-WslFile "$evidenceRoot/summary.txt") -Force
  if (-not $KeepStage) {
    # The stage holds a private backend copy and WebView2 profile; the evidence
    # and the stderr logs have been copied out, so it can go.
    try { Remove-Item -Recurse -Force $stage } catch { $null = $_ }
  }
}

Write-Host ''
Write-Host 'verify-windows: results'
foreach ($check in $checks) { Write-Host ("  {0,-8} {1}" -f $check.status, $check.name) }
Write-Host ''
Write-Host "evidence: $evidenceRoot"
if ($KeepStage) { Write-Host "stage:    $stage" }
Write-Host "exit:     $exitCode"
exit $exitCode
