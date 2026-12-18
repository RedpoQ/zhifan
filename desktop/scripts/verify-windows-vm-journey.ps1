# Fixed journey driver executed inside the Omarchy Windows VM by the local launcher.
# ASCII-only source: Windows PowerShell 5.1 reads BOM-less scripts as ANSI.
param(
  [Parameter(Mandatory)][ValidateSet('smoke', 'business', 'acceptance')][string]$Journey,
  [Parameter(Mandatory)][string]$StageDir,
  [Parameter(Mandatory)][string]$WorkDir,
  [Parameter(Mandatory)][string]$ResultPath,
  [string]$Nonce = ''
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch {}

$script:configuredPython = $env:ZHIFAN_WIN_PYTHON
function Clear-SensitiveEnv {
  foreach ($name in @([Environment]::GetEnvironmentVariables().Keys)) {
    if ($name -match '(?i)(^ZHIFAN_|^VITE_|^MYGO_|KEY|TOKEN|PASSWORD|SECRET)') {
      try { Remove-Item -LiteralPath ("Env:" + $name) -ErrorAction SilentlyContinue } catch { $null = $_ }
    }
  }
}
Clear-SensitiveEnv

$checks = New-Object System.Collections.ArrayList
$evidence = Join-Path $WorkDir 'evidence'
New-Item -ItemType Directory -Force -Path $evidence | Out-Null
$startedAt = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
$tracked = New-Object System.Collections.ArrayList

function Add-Check([string]$Name, [string]$Status, [string]$Detail) {
  $null = $checks.Add([ordered]@{ name = $Name; status = $Status; detail = $Detail })
  Write-Host ("[{0}] {1} - {2}" -f $Status, $Name, $Detail)
}

function Save-Json([string]$Name, $Value) {
  $path = Join-Path $evidence $Name
  $Value | ConvertTo-Json -Depth 12 | Set-Content -Path $path -Encoding UTF8
  return $path
}

function Write-Result {
  $status = 'PASS'
  if (@($checks | Where-Object { $_.status -eq 'FAIL' }).Count -gt 0) {
    $status = 'FAIL'
  } elseif (@($checks | Where-Object { $_.status -eq 'BLOCKED' }).Count -gt 0) {
    $status = 'BLOCKED'
  }
  $exitCode = 0
  if ($status -eq 'FAIL') { $exitCode = 1 }
  if ($status -eq 'BLOCKED') { $exitCode = 3 }
  $payload = [ordered]@{
    version    = 1
    journey    = $Journey
    nonce      = $Nonce
    status     = $status
    exitCode   = $exitCode
    startedAt  = $startedAt
    finishedAt = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
    host       = $env:COMPUTERNAME
    user       = [Environment]::UserName
    checks     = @($checks)
  }
  $payload | ConvertTo-Json -Depth 10 | Set-Content -Path $ResultPath -Encoding UTF8
  exit $exitCode
}

function Find-Python {
  $candidates = @()
  if ($script:configuredPython) { $candidates += $script:configuredPython }
  $candidates += @(
    (Join-Path $StageDir 'python\python.exe'),
    'C:\zf\verify\python\python.exe',
    'C:\zf\app\python\python.exe'
  )
  foreach ($candidate in $candidates) {
    if ($candidate -and (Test-Path $candidate)) { return $candidate }
  }
  $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  return $null
}

function Stop-ProcessTree([int]$ProcessId) {
  if ($ProcessId -le 0) { return }
  try { & taskkill.exe /PID $ProcessId /T /F 2>&1 | Out-Null } catch { $null = $_ }
  try {
    $p = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if ($p) { Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue }
  } catch { $null = $_ }
}

function Stop-Tracked {
  foreach ($ProcessId in @($tracked)) {
    Stop-ProcessTree $ProcessId
  }
  Start-Sleep -Milliseconds 500
}

function Find-DesktopLog([string]$Root) {
  $found = @(Get-ChildItem -Path (Join-Path $Root 'appdata') -Recurse -Filter 'zhifan-desktop.log' -File -ErrorAction SilentlyContinue)
  if ($found.Count -eq 0) { return $null }
  return $found[0].FullName
}

function Wait-DesktopLog([string]$Root, [int]$TimeoutSeconds) {
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $deadline) {
    $log = Find-DesktopLog $Root
    if ($log) { return $log }
    Start-Sleep -Milliseconds 300
  }
  return $null
}

function Wait-Pattern([string]$Path, [string]$Pattern, [int]$TimeoutSeconds) {
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $deadline) {
    $text = Read-Utf8 $Path
    if ($text -and ($text -match $Pattern)) { return $text }
    Start-Sleep -Milliseconds 300
  }
  return $null
}

function Invoke-Cli {
  param(
    [string[]]$Arguments,
    [string]$StdinText = '',
    [int]$TimeoutMs = 60000,
    [string]$Cli = '',
    [string]$Root = ''
  )
  $stamp = [guid]::NewGuid().ToString('N')
  $inFile = Join-Path $Root "in-$stamp.js"
  $outFile = Join-Path $Root "out-$stamp.txt"
  $errFile = Join-Path $Root "err-$stamp.txt"
  $exitFile = Join-Path $Root "exit-$stamp.txt"
  $batFile = Join-Path $Root "run-$stamp.cmd"
  $argLine = ''
  foreach ($arg in $Arguments) { $argLine += ' "' + ($arg -replace '"', '\"') + '"' }
  $stdinRedir = ''
  if ($StdinText -ne '') {
    [IO.File]::WriteAllText($inFile, $StdinText, [Text.UTF8Encoding]::new($false))
    $stdinRedir = ' < "' + $inFile + '"'
  }
  $bat = "@echo off`r`n`"$Cli`"$argLine$stdinRedir > `"$outFile`" 2> `"$errFile`"`r`necho %ERRORLEVEL% > `"$exitFile`"`r`n"
  [IO.File]::WriteAllText($batFile, $bat, [Text.Encoding]::ASCII)
  $proc = Start-Process -FilePath 'cmd.exe' -ArgumentList @('/c', $batFile) -NoNewWindow -PassThru
  if (-not $proc.WaitForExit($TimeoutMs)) {
    Stop-ProcessTree $proc.Id
    throw "cli timeout: $($Arguments -join ' ')"
  }
  $code = 999
  if (Test-Path $exitFile) {
    $raw = (Get-Content -Path $exitFile -Raw).Trim()
    if ($raw -match '^\d+$') { $code = [int]$raw }
  }
  $stdout = ''
  $stderr = ''
  if (Test-Path $outFile) { $stdout = Get-Content -Path $outFile -Raw -Encoding UTF8 -ErrorAction SilentlyContinue }
  if (Test-Path $errFile) { $stderr = Get-Content -Path $errFile -Raw -Encoding UTF8 -ErrorAction SilentlyContinue }
  Remove-Item -Path $inFile, $outFile, $errFile, $exitFile, $batFile -Force -ErrorAction SilentlyContinue
  if ($code -ne 0) { throw "cli exit $code : $(($stdout + $stderr).Trim())" }
  return (($stdout + $stderr).Trim())
}

function JsProp($Object, [string]$Name) {
  if ($null -eq $Object) { return $null }
  $property = $Object.PSObject.Properties[$Name]
  if ($null -eq $property) { return $null }
  return $property.Value
}

function Page-Eval([string]$Script, [int]$TimeoutMs = 60000, [string]$Cli = '', [string]$Root = '') {
  return (Invoke-Cli -Arguments @('eval', '-', '--session', $script:session) -StdinText $Script -TimeoutMs $TimeoutMs -Cli $Cli -Root $Root)
}

function Page-Call([string]$Method, $Arguments = $null, [int]$TimeoutMs = 60000, [string]$Cli = '', [string]$Root = '') {
  $spec = [ordered]@{ method = $Method }
  if ($null -ne $Arguments) { $spec['arguments'] = @($Arguments) }
  $literal = ConvertTo-Json -InputObject (ConvertTo-Json -InputObject $spec -Compress -Depth 12) -Compress
  $slot = '__zfCall_' + [guid]::NewGuid().ToString('N')
  $script = @(
    "const _call = JSON.parse($literal);",
    'const _args = _call.arguments || [];',
    "window.$slot = null;",
    '(_args.length === 0 ? window.mygo.call(_call.method) : window.mygo.call(_call.method, ..._args))',
    "  .then(function(v){ window.$slot = JSON.stringify({ ok: true, value: v }); })",
    "  .catch(function(e){ window.$slot = JSON.stringify({ ok: false, error: String((e && e.message) || e) }); });",
    "return 'fired';"
  ) -join "`n"
  $fire = Page-Eval $script 30000 $Cli $Root
  if ($fire -ne 'fired') { throw "page call did not start: $fire" }
  $deadline = (Get-Date).AddMilliseconds($TimeoutMs)
  $wait = 200
  while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds $wait
    $wait = [Math]::Min($wait * 2, 2000)
    $raw = [string](Page-Eval "return window.$slot || 'pending'" 30000 $Cli $Root)
    if ($raw -ne 'pending' -and $raw -ne '') {
      try { return ($raw | ConvertFrom-Json) } catch { return [pscustomobject]@{ ok = $false; error = "unparseable page answer: $raw" } }
    }
  }
  return [pscustomobject]@{ ok = $false; error = "page did not answer within ${TimeoutMs}ms" }
}

function Ipc([string]$Id, [string]$Method, [string]$Path, $Json = $null, [int]$TimeoutMs = 60000, [string]$Cli = '', [string]$Root = '') {
  $request = [ordered]@{ method = $Method; path = $Path }
  if ($null -ne $Json) { $request['json'] = $Json }
  if ($TimeoutMs -gt 0) { $request['timeoutMs'] = $TimeoutMs }
  $answer = Page-Call 'Desktop.IpcSend' @($Id, $request) ($TimeoutMs + 15000) $Cli $Root
  $settled = [bool](JsProp $answer 'ok')
  $status = 0
  $body = ''
  $parsed = $null
  if ($settled) {
    $value = JsProp $answer 'value'
    $status = [int](JsProp $value 'status')
    $body = [string](JsProp $value 'body')
    if ($body -ne '') { try { $parsed = $body | ConvertFrom-Json } catch { $parsed = $null } }
  }
  return [pscustomobject]@{ id = $Id; ok = $settled; status = $status; body = $body; json = $parsed; error = [string](JsProp $answer 'error') }
}

function Invoke-DbQuery([string]$Root, [string]$Python, [string]$Sql) {
  $db = Join-Path $Root 'data\index\zhifan.sqlite3'
  if (-not (Test-Path $db)) { return [pscustomobject]@{ items = @(); error = "no database at $db" } }
  $queryFile = Join-Path $Root 'db-query.sql'
  $program = Join-Path $Root 'db-query.py'
  [IO.File]::WriteAllText($queryFile, $Sql, [Text.UTF8Encoding]::new($false))
  $code = @'
import json, sqlite3, sys
db = sqlite3.connect("file:" + sys.argv[1].replace("\\", "/") + "?mode=ro", uri=True)
db.row_factory = sqlite3.Row
sql = open(sys.argv[2], encoding="utf-8").read()
print(json.dumps([dict(r) for r in db.execute(sql)], ensure_ascii=True))
'@
  [IO.File]::WriteAllText($program, $code, [Text.UTF8Encoding]::new($false))
  $out = & $Python $program $db $queryFile 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0) { return [pscustomobject]@{ items = @(); error = ($out -replace '\s+', ' ').Trim() } }
  $parsed = @()
  try { $parsed = @($out.Trim() | ConvertFrom-Json) } catch { $parsed = @() }
  return [pscustomobject]@{ items = $parsed; error = '' }
}

function Set-Isolation([string]$Root, [string]$Python, [string]$Socket, [string]$Session, [string]$HostMode) {
  $dirs = @('', 'data', 'appdata', 'local-appdata', 'user-profile', 'automation-state', 'cache', 'wv-profile', 'evidence')
  foreach ($dir in $dirs) { New-Item -ItemType Directory -Force -Path (Join-Path $Root $dir) | Out-Null }
  $env:APPDATA = Join-Path $Root 'appdata'
  $env:LOCALAPPDATA = Join-Path $Root 'local-appdata'
  $env:USERPROFILE = Join-Path $Root 'user-profile'
  $env:HOME = Join-Path $Root 'user-profile'
  $env:XDG_CACHE_HOME = Join-Path $Root 'cache'
  $env:WEBVIEW2_USER_DATA_FOLDER = Join-Path $Root 'wv-profile'
  $env:ZHIFAN_HOST_MODE = $HostMode
  $env:ZHIFAN_DESKTOP_DIST = Join-Path $StageDir 'dist'
  $env:ZHIFAN_BACKEND_DIR = Join-Path $StageDir 'repo\backend'
  $env:ZHIFAN_PYTHON = $Python
  $env:ZHIFAN_IPC_DATA_DIR = Join-Path $Root 'data'
  $env:ZHIFAN_LLM_ENABLED = '0'
  $env:MYGO_AUTOMATION = $Socket
  $env:MYGO_AUTOMATION_DIR = Join-Path $Root 'automation-state'
  $env:MYGO_AUTOMATION_SESSION = $Session
}

function Start-Host([string]$Exe, [string]$Root, [string]$Session) {
  $stdout = Join-Path $Root 'host.out'
  $stderr = Join-Path $Root 'host.err'
  $proc = Start-Process -FilePath $Exe -WorkingDirectory $Root -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
  $null = $tracked.Add($proc.Id)
  return [pscustomobject]@{ Process = $proc; Stdout = $stdout; Stderr = $stderr; Pid = $proc.Id }
}

function Wait-Socket([string]$Path, $Process, [int]$TimeoutSeconds) {
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $deadline) {
    if (Test-Path $Path) { return $true }
    if ($Process.HasExited) { return $false }
    Start-Sleep -Milliseconds 250
  }
  return $false
}

function Read-Utf8([string]$Path) {
  if (-not (Test-Path $Path)) { return '' }
  try {
    $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    $reader = New-Object IO.StreamReader($stream, [Text.Encoding]::UTF8)
    $text = $reader.ReadToEnd()
    $reader.Close()
    $stream.Close()
    return $text
  } catch {
    return ''
  }
}

function Invoke-Smoke {
  $python = Find-Python
  if (-not $python) {
    Add-Check 'python-runtime' 'BLOCKED' 'no Windows Python runtime found; set ZHIFAN_WIN_PYTHON or provision C:\zf\app\python'
    return
  }
  $root = Join-Path $WorkDir 'smoke'
  $socket = Join-Path $root 'app.sock'
  $session = 'smoke-' + $PID
  Set-Isolation $root $python $socket $session 'release'
  $exe = Join-Path $StageDir 'zhifan-desktop-release.exe'
  $hostProc = Start-Host $exe $root $session
  $log = Wait-DesktopLog $root 45
  if ($log) {
    $null = Wait-Pattern $log 'frontend\.settled' 45
  } else {
    Start-Sleep -Seconds 8
  }
  $alive = -not $hostProc.Process.HasExited
  $logText = if ($log) { Read-Utf8 $log } else { '' }
  $stderr = Read-Utf8 $hostProc.Stderr
  $stdout = Read-Utf8 $hostProc.Stdout
  $db = Join-Path $root 'data\index\zhifan.sqlite3'
  $backendOk = ($logText -match 'backend\.autostart\.finished ok=true') -or (Test-Path $db)
  Save-Json 'smoke-log.txt' $logText | Out-Null
  Save-Json 'smoke-stderr.txt' $stderr | Out-Null
  Add-Check 'release-starts' $(if ($alive) { 'PASS' } else { 'FAIL' }) "exited=$($hostProc.Process.HasExited) pid=$($hostProc.Pid)"
  Add-Check 'webview-window-created' $(if ($logText -match 'setup\.window\.created') { 'PASS' } else { 'FAIL' }) "log=$log created=$($logText -match 'setup\.window\.created')"
  Add-Check 'workspace-visible' $(if ($logText -match 'frontend\.workspace_visible' -and $logText -match 'frontend\.settled\s+ok=true') { 'PASS' } else { 'FAIL' }) "visible=$($logText -match 'frontend\.workspace_visible') settledOk=$($logText -match 'frontend\.settled\s+ok=true')"
  Add-Check 'release-mode-log' $(if ($stderr -match 'mode=release' -or $stdout -match 'mode=release') { 'PASS' } else { 'FAIL' }) "ready_line=$((($stderr + $stdout) -split "`r?`n" | Where-Object { $_ -match 'ready mode=' } | Select-Object -First 1))"
  Add-Check 'backend-started' $(if ($backendOk) { 'PASS' } else { 'FAIL' }) "dbExists=$(Test-Path $db)"
  Add-Check 'release-no-automation-socket' $(if (-not (Test-Path $socket)) { 'PASS' } else { 'FAIL' }) "socketExists=$(Test-Path $socket)"
  Stop-ProcessTree $hostProc.Pid
  Start-Sleep -Milliseconds 700
  $still = Get-Process -Id $hostProc.Pid -ErrorAction SilentlyContinue
  Add-Check 'clean-stop' $(if (-not $still) { 'PASS' } else { 'FAIL' }) "hostAliveAfterStop=$([bool]$still)"
}

function Invoke-Business {
  $python = Find-Python
  if (-not $python) {
    Add-Check 'python-runtime' 'BLOCKED' 'no Windows Python runtime found; set ZHIFAN_WIN_PYTHON or provision C:\zf\app\python'
    return
  }
  $root = Join-Path $WorkDir 'business'
  $socket = Join-Path $root 'app.sock'
  $session = 'business-' + $PID
  Set-Isolation $root $python $socket $session 'release'
  $script:session = $session
  $exe = Join-Path $StageDir 'zhifan-desktop.exe'
  $cli = Join-Path $StageDir 'mygo-automation.exe'
  $hostProc = Start-Host $exe $root $session
  $ready = Wait-Socket $socket $hostProc.Process 45
  Add-Check 'e2e-socket-ready' $(if ($ready) { 'PASS' } else { 'FAIL' }) "socketExists=$(Test-Path $socket) exited=$($hostProc.Process.HasExited) stderr=$((Read-Utf8 $hostProc.Stderr).Trim().Substring(0, [Math]::Min(200, (Read-Utf8 $hostProc.Stderr).Trim().Length)))"
  if (-not $ready) { Stop-ProcessTree $hostProc.Pid; return }
  try { $null = Invoke-Cli -Arguments @('open') -TimeoutMs 30000 -Cli $cli -Root $root } catch { $null = $_ }
  $windows = ''
  try { $windows = Invoke-Cli -Arguments @('windows', '--json') -TimeoutMs 30000 -Cli $cli -Root $root } catch { $windows = '' }
  Save-Json 'business-windows.json' $windows | Out-Null
  $windowCount = 0
  try {
    $parsedWindows = $windows | ConvertFrom-Json
    if ($parsedWindows -and $parsedWindows.windows) { $windowCount = @($parsedWindows.windows).Count }
  } catch { $windowCount = 0 }
  Add-Check 'window-present' $(if ($windowCount -gt 0) { 'PASS' } else { 'FAIL' }) "windows=$windowCount raw=$($windows.Substring(0, [Math]::Min(180, $windows.Length)))"
  $frameScript = @'
return await (async () => {
  const q = s => document.querySelector(s);
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const deadline = Date.now() + 30000;
  while (Date.now() < deadline) {
    if (q('[data-testid=workspace-shell]') || q('[data-testid=today-quick-start]')) {
      return JSON.stringify({ ready: true, bridge: typeof (window.mygo && window.mygo.call) === 'function', href: location.href, title: document.title });
    }
    await sleep(150);
  }
  return JSON.stringify({ ready: false, bridge: typeof (window.mygo && window.mygo.call) === 'function', href: location.href, title: document.title, text: document.body ? document.body.innerText.slice(0, 200) : '' });
})();
'@
  $frameRaw = Page-Eval $frameScript 45000 $cli $root
  $frame = $frameRaw | ConvertFrom-Json
  Save-Json 'business-frame.json' $frame | Out-Null
  Add-Check 'workspace-frame-visible' $(if ([bool]$frame.ready) { 'PASS' } else { 'FAIL' }) "ready=$($frame.ready) href=$($frame.href) title=$($frame.title)"
  Add-Check 'mygo-bridge' $(if ([bool]$frame.bridge) { 'PASS' } else { 'FAIL' }) "bridge=$($frame.bridge)"
  $shot = Join-Path $evidence 'business-window.png'
  try {
    $null = Invoke-Cli -Arguments @('screenshot', $shot) -TimeoutMs 60000 -Cli $cli -Root $root
    $bytes = [IO.File]::ReadAllBytes($shot)
    $png = ($bytes.Length -gt 8 -and $bytes[0] -eq 0x89 -and $bytes[1] -eq 0x50)
    Add-Check 'screenshot' $(if ($png) { 'PASS' } else { 'FAIL' }) "bytes=$($bytes.Length)"
  } catch {
    Add-Check 'screenshot' 'FAIL' ('screenshot failed: ' + $_.Exception.Message)
  }
  $markdown = "# Windows VM smoke`n`n## Application layer`n`nHTTP is an application layer protocol.`n"
  $base64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($markdown))
  $importBody = [ordered]@{
    files         = @([ordered]@{ fileName = 'vm-smoke.md'; relativePath = 'vm-smoke.md'; contentBase64 = $base64 })
    organizeUnits = $true
  }
  $import = Ipc 'vm-import' 'POST' '/api/documents/import-batch' $importBody 60000 $cli $root
  $importJson = $import.json
  $docId = ''
  if ($importJson) {
    $items = @(JsProp $importJson 'imported')
    if ($items.Count -eq 1) { $docId = [string](JsProp $items[0] 'documentId') }
  }
  Save-Json 'business-import.json' $import.body | Out-Null
  Add-Check 'material-import' $(if ($import.status -eq 200 -and $docId -ne '') { 'PASS' } else { 'FAIL' }) "status=$($import.status) documentId=$docId error=$($import.error)"
  $noteBody = [ordered]@{
    title          = 'Windows VM note'
    bodyMarkdown   = "# Windows VM note`n`nFirst line.`nSecond line."
    idempotencyKey = 'vm-note-create'
    noteId         = 'note-vm-smoke'
  }
  $noteCreate = Ipc 'vm-note-create' 'POST' '/api/notes' $noteBody 60000 $cli $root
  $noteRead = Ipc 'vm-note-read' 'GET' '/api/notes/note-vm-smoke' $null 60000 $cli $root
  $noteReadJson = $noteRead.json
  $noteText = ''
  if ($noteReadJson) { $noteText = [string](JsProp $noteReadJson 'bodyMarkdown') }
  if ($noteText -eq '' -and $noteReadJson) {
    $draft = JsProp $noteReadJson 'body_markdown'
    if ($draft) { $noteText = [string]$draft }
  }
  Save-Json 'business-note-create.json' $noteCreate.body | Out-Null
  Save-Json 'business-note-read.json' $noteRead.body | Out-Null
  Add-Check 'note-create' $(if ($noteCreate.status -ge 200 -and $noteCreate.status -lt 300) { 'PASS' } else { 'FAIL' }) "status=$($noteCreate.status)"
  Add-Check 'note-read-back' $(if ($noteRead.status -eq 200 -and $noteText -match 'First line') { 'PASS' } else { 'FAIL' }) "status=$($noteRead.status) hasBody=$($noteText -match 'First line')"
  $dbNotes = Invoke-DbQuery $root $python 'select count(*) as n from notes'
  $dbDocs = Invoke-DbQuery $root $python 'select count(*) as n from documents'
  $dbProviders = Invoke-DbQuery $root $python 'select count(*) as n from provider_calls'
  $notesN = if ($dbNotes.items.Count -eq 1) { [int]$dbNotes.items[0].n } else { -1 }
  $docsN = if ($dbDocs.items.Count -eq 1) { [int]$dbDocs.items[0].n } else { -1 }
  $providersN = if ($dbProviders.items.Count -eq 1) { [int]$dbProviders.items[0].n } else { -1 }
  Add-Check 'db-isolated-reads' $(if ($notesN -ge 1 -and $docsN -ge 1 -and $providersN -eq 0) { 'PASS' } else { 'FAIL' }) "notes=$notesN documents=$docsN provider_calls=$providersN"
  Stop-ProcessTree $hostProc.Pid
  Start-Sleep -Milliseconds 800
  if (Test-Path $socket) { Remove-Item -Path $socket -Force -ErrorAction SilentlyContinue }
  $session2 = $session + '-b'
  $env:MYGO_AUTOMATION_SESSION = $session2
  $script:session = $session2
  $host2 = Start-Host $exe $root $session2
  $ready2 = Wait-Socket $socket $host2.Process 45
  if ($ready2) {
    $opened = $false
    for ($i = 0; $i -lt 20 -and -not $opened; $i++) {
      try { $null = Invoke-Cli -Arguments @('open') -TimeoutMs 15000 -Cli $cli -Root $root; $opened = $true } catch { Start-Sleep -Milliseconds 500 }
    }
    $pageUp = $false
    for ($i = 0; $i -lt 40 -and -not $pageUp; $i++) {
      try {
        $bridgeType = Page-Eval 'return typeof (window.mygo && window.mygo.call)' 15000 $cli $root
        if ($bridgeType -eq 'function') { $pageUp = $true }
      } catch { $null = $_ }
      if (-not $pageUp) { Start-Sleep -Milliseconds 400 }
    }
    if (-not $pageUp) { Add-Check 'restart-page-ready' 'FAIL' 'page bridge did not become ready after restart' }
    else { Add-Check 'restart-page-ready' 'PASS' 'page bridge ready after restart' }
    $apiReady = $false
    $probeError = ''
    for ($i = 0; $i -lt 30 -and -not $apiReady; $i++) {
      $probe = Ipc "vm-probe-$i" 'GET' '/api/notes' $null 8000 $cli $root
      if ($probe.status -eq 200) { $apiReady = $true } else { $probeError = $probe.error; Start-Sleep -Milliseconds 600 }
    }
    Add-Check 'restart-api-ready' $(if ($apiReady) { 'PASS' } else { 'FAIL' }) "apiReady=$apiReady lastError=$probeError"
    try { $null = Invoke-Cli -Arguments @('open') -TimeoutMs 30000 -Cli $cli -Root $root } catch { $null = $_ }
    $noteAfter = Ipc 'vm-note-after' 'GET' '/api/notes/note-vm-smoke' $null 60000 $cli $root
    $noteAfterJson = $noteAfter.json
    $textAfter = ''
    if ($noteAfterJson) { $textAfter = [string](JsProp $noteAfterJson 'bodyMarkdown') }
    $docAfter = Ipc 'vm-doc-after' 'GET' ("/api/documents/" + $docId) $null 60000 $cli $root
    Save-Json 'business-note-after.json' $noteAfter.body | Out-Null
    Save-Json 'business-doc-after.json' $docAfter.body | Out-Null
    $sameDoc = ($docAfter.status -eq 200)
    Add-Check 'restart-persists-note' $(if ($noteAfter.status -eq 200 -and $textAfter -match 'Second line') { 'PASS' } else { 'FAIL' }) "status=$($noteAfter.status) kept=$($textAfter -match 'Second line') error=$($noteAfter.error)"
    Add-Check 'restart-persists-material' $(if ($sameDoc) { 'PASS' } else { 'FAIL' }) "documentId=$docId status=$($docAfter.status) error=$($docAfter.error)"
    $dbProviders2 = Invoke-DbQuery $root $python 'select count(*) as n from provider_calls'
    $providers2 = if ($dbProviders2.items.Count -eq 1) { [int]$dbProviders2.items[0].n } else { -1 }
    Add-Check 'provider-calls-zero' $(if ($providers2 -eq 0) { 'PASS' } else { 'FAIL' }) "provider_calls=$providers2"
  } else {
    Add-Check 'restart-requires-socket' 'FAIL' "socket missing after restart exited=$($host2.Process.HasExited)"
  }
  Stop-ProcessTree $host2.Pid
  Start-Sleep -Milliseconds 700
  $still2 = Get-Process -Id $host2.Pid -ErrorAction SilentlyContinue
  Add-Check 'clean-stop' $(if (-not $still2) { 'PASS' } else { 'FAIL' }) "hostAliveAfterStop=$([bool]$still2)"
}

$script:session = ''
try {
  switch ($Journey) {
    'smoke' { Invoke-Smoke }
    'business' { Invoke-Business }
    'acceptance' {
      Add-Check 'acceptance-journey' 'BLOCKED' 'VM acceptance journey is not migrated to the fixed driver yet; use smoke/business or desktop/scripts/verify-windows.ps1'
    }
  }
} catch {
  Add-Check 'journey-completed' 'FAIL' ($_.Exception.Message + ' ' + $_.ScriptStackTrace)
} finally {
  Stop-Tracked
}
Write-Result
