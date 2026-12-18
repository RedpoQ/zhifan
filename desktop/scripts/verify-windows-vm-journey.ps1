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
  try {
    $rawParsed = $out.Trim() | ConvertFrom-Json
    if ($null -ne $rawParsed) {
      if ($rawParsed -is [System.Array]) {
        foreach ($item in $rawParsed) { $parsed += $item }
      } else {
        $parsed += $rawParsed
      }
    }
  } catch { $parsed = @() }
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


function Get-ErrorCode($Answer) {
  $detail = JsProp (JsProp $Answer 'json') 'detail'
  $code = [string](JsProp $detail 'code')
  if ($code -eq '') { $code = [string](JsProp (JsProp $Answer 'json') 'code') }
  return $code
}

function Get-ModelRefusalCodes {
  return @('MODEL_NOT_CONFIGURED', 'MODEL_GENERATION_FAILED', 'PROVIDER_UNAVAILABLE', 'MODEL_COMMENTARY_FAILED', 'LLM_FAILED')
}

function Get-WorkerProcesses([int]$HostPid) {
  if ($HostPid -le 0) { return @() }
  try {
    $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$HostPid" -ErrorAction Stop)
  } catch {
    return @()
  }
  return @($children | Where-Object { $_.Name -match '^python' } | ForEach-Object {
      [pscustomobject]@{ pid = [int]$_.ProcessId; name = [string]$_.Name }
    })
}

function Acceptance-Ipc {
  param(
    [string]$Id,
    [string]$Method,
    [string]$Path,
    $Json = $null,
    $Form = $null,
    $Query = $null,
    [int]$TimeoutMs = 60000,
    [string]$Cli = '',
    [string]$Root = ''
  )
  $request = [ordered]@{ method = $Method; path = $Path }
  if ($null -ne $Json) { $request['json'] = $Json }
  if ($null -ne $Form) { $request['form'] = $Form }
  if ($null -ne $Query) { $request['query'] = $Query }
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
  return [pscustomobject]@{
    id = $Id
    ok = $settled
    status = $status
    body = $body
    json = $parsed
    error = [string](JsProp $answer 'error')
  }
}

function Get-ManagedPreviewFiles([string]$Directory) {
  if ([string]::IsNullOrEmpty($Directory) -or -not (Test-Path $Directory)) { return @() }
  return @(Get-ChildItem -Path $Directory -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '^zhifan-explainer-[0-9a-f]{32}\.html$' })
}

function Find-VMPreviewDir([string]$Root) {
  $search = @()
  if ($env:LOCALAPPDATA) { $search += $env:LOCALAPPDATA }
  $search += (Join-Path $Root 'local-appdata')
  $search += (Join-Path $Root 'appdata')
  foreach ($base in $search) {
    if ([string]::IsNullOrEmpty($base) -or -not (Test-Path $base)) { continue }
    $hits = @(Get-ChildItem -Path $base -Recurse -Directory -Filter 'explainer-preview' -ErrorAction SilentlyContinue)
    if ($hits.Count -gt 0) { return [pscustomobject]@{ path = $hits[0].FullName; root = 'stage' } }
  }
  return [pscustomobject]@{ path = ''; root = 'not-found' }
}

function Wait-PageCondition([string]$Script, [int]$TimeoutSeconds, [string]$Cli, [string]$Root) {
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $deadline) {
    try {
      $value = Page-Eval $Script 15000 $Cli $Root
      if ($value -eq 'yes') { return $true }
    } catch { $null = $_ }
    Start-Sleep -Milliseconds 500
  }
  return $false
}

$pageReadyScript = 'return (typeof (window.mygo && window.mygo.call) === "function" && (!!document.querySelector("[data-testid=workspace-shell]") || !!document.querySelector("[data-testid=today-quick-start]"))) ? "yes" : "no";'
$backendReadyScript = 'return await (async () => { try { const s = await window.mygo.call("Desktop.GetBackendStatus"); return (s && s.running === true && s.healthy === true) ? "yes" : "no"; } catch (e) { return "no"; } })();'

function Add-BoolCheck([string]$Name, [bool]$Ok, [string]$Detail) {
  if ($Ok) { Add-Check $Name 'PASS' $Detail } else { Add-Check $Name 'FAIL' $Detail }
}

function Invoke-Acceptance {
  $python = Find-Python
  if (-not $python) {
    Add-Check 'python-runtime' 'BLOCKED' 'no Windows Python runtime found; set ZHIFAN_WIN_PYTHON or provision C:\zf\app\python'
    return
  }
  $root = Join-Path $WorkDir 'acceptance'
  $socket = Join-Path $root 'app.sock'
  $session = 'acceptance-' + $PID
  Set-Isolation $root $python $socket $session 'release'
  $script:session = $session
  $exe = Join-Path $StageDir 'zhifan-desktop.exe'
  $cli = Join-Path $StageDir 'mygo-automation.exe'
  $tag = 'vm-' + $PID
  $hostProc = Start-Host $exe $root $session
  $ready = Wait-Socket $socket $hostProc.Process 45
  if (-not $ready) { throw "acceptance host socket not ready exited=$($hostProc.Process.HasExited)" }
  try { $null = Invoke-Cli -Arguments @('open') -TimeoutMs 30000 -Cli $cli -Root $root } catch { $null = $_ }
  if (-not (Wait-PageCondition $pageReadyScript 45 $cli $root)) { throw 'acceptance page bridge not ready' }
  $autoStarted = $true
  if (-not (Wait-PageCondition $backendReadyScript 45 $cli $root)) {
    $autoStarted = $false
    $null = Page-Call 'Desktop.StartBackend' $null 60000 $cli $root
    if (-not (Wait-PageCondition $backendReadyScript 120 $cli $root)) { throw 'acceptance backend not healthy' }
  }

  $markdown = "# Limits`n`nA sequence converges when all terms after some index lie in any given neighbourhood.`n`n## Monotone bounded`n`nEvery monotone bounded sequence has a limit.`n"
  $uploadForm = [ordered]@{ file = [ordered]@{ name = 'sequence-limit.md'; contentType = 'text/markdown'; base64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($markdown)) } }
  $upload = Acceptance-Ipc "acceptance-upload-$tag" 'POST' '/api/documents/upload' $null $uploadForm $null 60000 $cli $root
  $documentId = [string](JsProp (JsProp $upload 'json') 'documentId')
  $documents = Acceptance-Ipc "acceptance-documents-$tag" 'GET' '/api/documents' $null $null $null 60000 $cli $root
  $outline = $null
  if ($documentId -ne '') { $outline = Acceptance-Ipc "acceptance-outline-$tag" 'GET' "/api/documents/$documentId/teaching-outline" $null $null $null 60000 $cli $root }
  $sections = @()
  if ($null -ne $outline) { $sections = @(JsProp (JsProp $outline 'json') 'sections') }
  $sectionKey = ''
  if ($sections.Count -gt 0) { $sectionKey = [string](JsProp $sections[0] 'key') }
  $reading = $null
  if ($sectionKey -ne '') {
    $reading = Acceptance-Ipc "acceptance-reading-$tag" 'GET' "/api/documents/$documentId/reading" $null $null @{ section = $sectionKey } 60000 $cli $root
  }
  $blocks = @()
  if ($null -ne $reading) { $blocks = @(JsProp (JsProp $reading 'json') 'blocks') }
  $readingStatus = 0
  if ($null -ne $reading) { $readingStatus = $reading.status }
  Add-BoolCheck 'acceptance-nomodel-reading-available' `
    ($upload.status -eq 200 -and $documents.status -eq 200 -and [int](JsProp (JsProp $documents 'json') 'total') -ge 1 -and $null -ne $outline -and $outline.status -eq 200 -and $sections.Count -ge 1 -and $readingStatus -eq 200 -and $blocks.Count -ge 1) `
    "document=$documentId chunks=$(JsProp (JsProp $upload 'json') 'chunkCount') documents_total=$(JsProp (JsProp $documents 'json') 'total') | outline=$($outline.status) sections=$($sections.Count) first='$sectionKey' | reading=$readingStatus blocks=$($blocks.Count) status_field=$(JsProp (JsProp $reading 'json') 'status')"

  $noteTitle = "Acceptance note $tag"
  $firstBody = 'First version: epsilon-delta definition of a limit.'
  $secondBody = 'Second version: left and right limits exist and equal the function value.'
  $noteCreate = Acceptance-Ipc "acceptance-note-create-$tag" 'POST' '/api/notes' ([ordered]@{ title = $noteTitle; bodyMarkdown = $firstBody; idempotencyKey = "acceptance-note-create-$tag" }) $null $null 60000 $cli $root
  $noteId = [string](JsProp (JsProp (JsProp $noteCreate 'json') 'note') 'id')
  $noteUpdate = $null
  $noteRead = $null
  if ($noteId -ne '') {
    $noteUpdate = Acceptance-Ipc "acceptance-note-update-$tag" 'PUT' "/api/notes/$noteId" ([ordered]@{ expectedRevision = 1; idempotencyKey = "acceptance-note-update-$tag"; bodyMarkdown = $secondBody }) $null $null 60000 $cli $root
    $noteRead = Acceptance-Ipc "acceptance-note-read-$tag" 'GET' "/api/notes/$noteId" $null $null $null 60000 $cli $root
  }
  $noteRows = Invoke-DbQuery $root $python "select revision, body_markdown from note_revisions where note_id = '$noteId' order by revision"
  $readBody = ''
  $readRevision = 0
  if ($null -ne $noteRead) {
    $readBody = [string](JsProp (JsProp $noteRead 'json') 'bodyMarkdown')
    $readRevision = [int](JsProp (JsProp $noteRead 'json') 'revision')
  }
  $noteUpdateStatus = 0
  if ($null -ne $noteUpdate) { $noteUpdateStatus = $noteUpdate.status }
  $noteReadStatus = 0
  if ($null -ne $noteRead) { $noteReadStatus = $noteRead.status }
  Add-BoolCheck 'acceptance-note-create-edit-readback' `
    ($noteCreate.status -ge 200 -and $noteCreate.status -lt 300 -and $noteUpdateStatus -eq 200 -and $noteReadStatus -eq 200 -and $readBody -eq $secondBody -and $readRevision -eq 2 -and $noteRows.items.Count -eq 2 -and $noteRows.error -eq '') `
    "note=$noteId create=$($noteCreate.status) update=$noteUpdateStatus readback=$noteReadStatus revision=$readRevision body_readback_equals_edit=$($readBody -eq $secondBody) note_revisions=$($noteRows.items.Count) rows=$(($noteRows.items | ForEach-Object { $_.revision }) -join ',') db_error=$($noteRows.error)"

  $yesterday = (Get-Date).ToUniversalTime().AddDays(-1).ToString('yyyy-MM-ddTHH:mm:ssZ')
  $sessionTitle = "Cross-day review $tag"
  $reviewSession = $null
  $schedule = $null
  if ($noteId -ne '') {
    $reviewSession = Acceptance-Ipc "acceptance-review-session-$tag" 'POST' '/api/review-sessions' ([ordered]@{ scopeKind = 'note'; scope = [ordered]@{ noteId = $noteId; title = $noteTitle }; title = $sessionTitle; idempotencyKey = "acceptance-review-session-$tag" }) $null $null 60000 $cli $root
  }
  $reviewSessionId = ''
  if ($null -ne $reviewSession) { $reviewSessionId = [string](JsProp (JsProp (JsProp $reviewSession 'json') 'session') 'id') }
  if ($reviewSessionId -ne '') {
    $schedule = Acceptance-Ipc "acceptance-review-schedule-$tag" 'POST' "/api/review-sessions/$reviewSessionId/schedules" ([ordered]@{ dueAt = $yesterday; dedupeKey = "acceptance-review-schedule-$tag" }) $null $null 60000 $cli $root
  }
  $scheduleId = ''
  if ($null -ne $schedule) { $scheduleId = [string](JsProp (JsProp (JsProp $schedule 'json') 'schedule') 'id') }
  $todayChecks = Acceptance-Ipc "acceptance-today-checks-$tag" 'GET' '/api/review/today-checks' $null $null @{ limit = '50' } 60000 $cli $root
  $checkItems = @(JsProp (JsProp $todayChecks 'json') 'items')
  $mine = @($checkItems | Where-Object { [string](JsProp $_ 'scheduleId') -eq $scheduleId })
  $dueStatus = ''
  if ($mine.Count -gt 0) { $dueStatus = [string](JsProp $mine[0] 'dueStatus') }
  $scheduleRows = Invoke-DbQuery $root $python "select id, '[' || due_at || ']' as due_at_text, '[' || state || ']' as state_text, due_at = '$yesterday' as due_at_exact from review_schedules where id = '$scheduleId'"
  $storedDue = ''
  $storedState = ''
  $storedExact = 0
  if ($scheduleRows.items.Count -eq 1) {
    $storedDue = [string]$scheduleRows.items[0].due_at_text
    $storedState = [string]$scheduleRows.items[0].state_text
    $storedExact = [int]$scheduleRows.items[0].due_at_exact
  }
  $reviewSessionStatus = 0
  if ($null -ne $reviewSession) { $reviewSessionStatus = $reviewSession.status }
  $scheduleStatus = 0
  if ($null -ne $schedule) { $scheduleStatus = $schedule.status }
  Add-BoolCheck 'acceptance-review-clock-proxy-scheduled' `
    ($reviewSessionStatus -ge 200 -and $reviewSessionStatus -lt 300 -and $scheduleStatus -eq 200 -and $scheduleId -ne '' -and $todayChecks.status -eq 200 -and $mine.Count -eq 1 -and $dueStatus -eq 'due' -and $storedExact -eq 1 -and $storedState -eq '[scheduled]') `
    "session=$reviewSessionId($reviewSessionStatus) schedule=$scheduleId($scheduleStatus) dueAt_sent=$yesterday dueAt_stored=$storedDue stored_equals_sent=$($storedExact -eq 1) state=$storedState today_checks=$($checkItems.Count) mine=$($mine.Count) dueStatus=$dueStatus"

  Stop-ProcessTree $hostProc.Pid
  Start-Sleep -Milliseconds 800
  if (Test-Path $socket) { Remove-Item -Path $socket -Force -ErrorAction SilentlyContinue }
  $session2 = $session + '-b'
  $env:MYGO_AUTOMATION_SESSION = $session2
  $script:session = $session2
  $hostProc = Start-Host $exe $root $session2
  $ready2 = Wait-Socket $socket $hostProc.Process 45
  if ($ready2) {
    try { $null = Invoke-Cli -Arguments @('open') -TimeoutMs 30000 -Cli $cli -Root $root } catch { $null = $_ }
    $null = Wait-PageCondition $pageReadyScript 45 $cli $root
    $autoStartedAfterRestart = Wait-PageCondition $backendReadyScript 45 $cli $root
    if (-not $autoStartedAfterRestart) {
      $null = Page-Call 'Desktop.StartBackend' $null 60000 $cli $root
      $null = Wait-PageCondition $backendReadyScript 120 $cli $root
    }
    try { $null = Page-Eval 'setTimeout(()=>location.reload(),0); return "yes"' 15000 $cli $root } catch { $null = $_ }
    Start-Sleep -Milliseconds 1500
    $null = Wait-PageCondition $pageReadyScript 45 $cli $root
    $checksAfterRestart = Acceptance-Ipc "acceptance-today-checks-2-$tag" 'GET' '/api/review/today-checks' $null $null @{ limit = '50' } 60000 $cli $root
    $itemsAfterRestart = @(JsProp (JsProp $checksAfterRestart 'json') 'items')
    $mineAfterRestart = @($itemsAfterRestart | Where-Object { [string](JsProp $_ 'scheduleId') -eq $scheduleId })
    $dueAfterRestart = ''
    if ($mineAfterRestart.Count -eq 1) { $dueAfterRestart = [string](JsProp $mineAfterRestart[0] 'dueStatus') }
    $pageRow = ''
    $pageDeadline = (Get-Date).AddSeconds(45)
    while ((Get-Date) -lt $pageDeadline) {
      try {
        $pageRow = Page-Eval '(()=>{const s=document.querySelector("[data-testid=today-check-status][data-due-status=due]");if(!s)return "";const li=s.closest("li");return (li?li.innerText:"").replace(/\s+/g," ").trim()})()' 15000 $cli $root
      } catch { $pageRow = '' }
      if ($pageRow -ne '') { break }
      Start-Sleep -Milliseconds 500
    }
    $deskState = ''
    try {
      $deskState = Page-Eval '(()=>{const e=document.querySelector("[data-testid=today-check-error]");const m=document.querySelector("[data-testid=today-check-empty]");const l=document.querySelector("[data-testid=today-check-list]");return "error=[" + (e?e.innerText.replace(/\s+/g," "):"") + "] empty=[" + (m?m.innerText:"") + "] list=[" + (l?l.innerText.replace(/\s+/g," "):"") + "]"})()' 15000 $cli $root
    } catch { $deskState = '' }
    if ($pageRow -ne '') { [IO.File]::WriteAllText((Join-Path $evidence 'today-check-row.txt'), $pageRow, [Text.UTF8Encoding]::new($false)) }
    Add-BoolCheck 'acceptance-review-due-after-restart' `
      ($checksAfterRestart.status -eq 200 -and $mineAfterRestart.Count -eq 1 -and $dueAfterRestart -eq 'due' -and $pageRow.Contains($sessionTitle)) `
      "auto_started=$autoStartedAfterRestart api_status=$($checksAfterRestart.status) items=$($itemsAfterRestart.Count) mine=$($mineAfterRestart.Count) dueStatus=$dueAfterRestart page_row=[$pageRow] page_shows_title=$($pageRow.Contains($sessionTitle)) desk=$deskState"
  } else {
    Add-Check 'acceptance-review-due-after-restart' 'FAIL' "socket missing after restart exited=$($hostProc.Process.HasExited)"
  }

  $threadCreate = Acceptance-Ipc "acceptance-thread-$tag" 'POST' '/api/study-threads' ([ordered]@{ idempotencyKey = "acceptance-thread-$tag"; title = "Coach two-turn context $tag"; problemStatement = 'Verify two turns keep context' }) $null $null 60000 $cli $root
  $threadId = [string](JsProp (JsProp (JsProp (JsProp $threadCreate 'json') 'bundle') 'thread') 'id')
  $threadRevision = [int](JsProp (JsProp (JsProp (JsProp $threadCreate 'json') 'bundle') 'thread') 'revision')
  $turnOneQuote = 'I think a limit only requires function values to get close, not equal.'
  $turnTwoQuote = 'Correction: continuity requires the limit to exist and equal the function value.'
  $turnTwoSummary = "Following the first turn ($turnOneQuote): continuity adds one more condition."
  $turnOne = $null
  $turnTwo = $null
  $bundle = $null
  if ($threadId -ne '') {
    $turnOne = Acceptance-Ipc "acceptance-turn-1-$tag" 'POST' "/api/study-threads/$threadId/checkpoints" ([ordered]@{ idempotencyKey = "acceptance-turn-1-$tag"; expectedThreadRevision = $threadRevision; entryKind = 'learning_record'; learnerQuote = $turnOneQuote; checkpointSummary = 'First turn: distinguish limit from continuity'; nextAction = 'Give an example with a limit but not continuous' }) $null $null 60000 $cli $root
  }
  $turnOneRevision = 0
  if ($null -ne $turnOne) { $turnOneRevision = [int](JsProp (JsProp (JsProp $turnOne 'json') 'thread') 'revision') }
  if ($threadId -ne '' -and $null -ne $turnOne) {
    $turnTwo = Acceptance-Ipc "acceptance-turn-2-$tag" 'POST' "/api/study-threads/$threadId/checkpoints" ([ordered]@{ idempotencyKey = "acceptance-turn-2-$tag"; expectedThreadRevision = $turnOneRevision; entryKind = 'correction'; learnerQuote = $turnTwoQuote; checkpointSummary = $turnTwoSummary; nextAction = 'Revisit the first turn example and judge continuity' }) $null $null 60000 $cli $root
    $bundle = Acceptance-Ipc "acceptance-thread-read-$tag" 'GET' "/api/study-threads/$threadId" $null $null $null 60000 $cli $root
  }
  $checkpoints = @()
  if ($null -ne $bundle) { $checkpoints = @(JsProp (JsProp $bundle 'json') 'checkpoints') }
  $kindBySequence = @{}
  $secondSummary = ''
  foreach ($point in $checkpoints) {
    $sequence = [string](JsProp $point 'sequence')
    $kindBySequence[$sequence] = [string](JsProp $point 'entryKind')
    if ($sequence -eq '2') { $secondSummary = [string](JsProp $point 'checkpointSummary') }
  }
  $chain = (@('1', '2') | ForEach-Object { "$_`:$($kindBySequence[$_])" }) -join ','
  $checkpointRows = Invoke-DbQuery $root $python "select sequence, entry_kind, learner_quote from study_thread_checkpoints where thread_id = '$threadId' order by sequence"
  $dbChain = (@($checkpointRows.items | ForEach-Object { "$($_.sequence)`:$($_.entry_kind)" })) -join ','
  $contextCarried = ($secondSummary.Length -gt 0) -and ($secondSummary.Contains($turnOneQuote) -or $secondSummary.Contains('Following the first turn'))
  $turnOneStatus = 0
  if ($null -ne $turnOne) { $turnOneStatus = $turnOne.status }
  $turnTwoStatus = 0
  if ($null -ne $turnTwo) { $turnTwoStatus = $turnTwo.status }
  $bundleStatus = 0
  if ($null -ne $bundle) { $bundleStatus = $bundle.status }
  Add-BoolCheck 'acceptance-coach-two-turn-context' `
    ($threadCreate.status -ge 200 -and $threadCreate.status -lt 300 -and $turnOneStatus -eq 200 -and $turnTwoStatus -eq 200 -and $bundleStatus -eq 200 -and $checkpoints.Count -eq 2 -and $chain -eq '1:learning_record,2:correction' -and $contextCarried -and $dbChain -eq '1:learning_record,2:correction') `
    "thread=$threadId revision=$threadRevision->$turnOneRevision->$([int](JsProp (JsProp (JsProp $turnTwo 'json') 'thread') 'revision')) turns: record=$turnOneStatus correction=$turnTwoStatus bundle=$bundleStatus checkpoints=$($checkpoints.Count) chain=$chain db_chain=$dbChain second_summary_carries_first=$contextCarried"

  $challengeRevision = 0
  if ($null -ne $turnTwo) { $challengeRevision = [int](JsProp (JsProp (JsProp $turnTwo 'json') 'thread') 'revision') }
  $promptBody = 'In one sentence, why does convergence of a sequence depend only on its tail?'
  $challenge = $null
  if ($threadId -ne '' -and $challengeRevision -gt 0) {
    $challenge = Acceptance-Ipc "acceptance-challenge-$tag" 'POST' "/api/study-threads/$threadId/challenges" ([ordered]@{ idempotencyKey = "acceptance-challenge-$tag"; expectedThreadRevision = $challengeRevision; mode = 'manual'; promptBody = $promptBody }) $null $null 60000 $cli $root
  }
  $promptId = ''
  if ($null -ne $challenge) { $promptId = [string](JsProp (JsProp (JsProp $challenge 'json') 'challenge') 'promptId') }
  $answerText = 'Finite leading terms do not change whether all later terms lie in the neighborhood.'
  $submission = $null
  $snapshot = $null
  if ($promptId -ne '') {
    $submission = Acceptance-Ipc "acceptance-submit-$tag" 'POST' "/api/study-threads/$threadId/challenges/$promptId/submit" ([ordered]@{ idempotencyKey = "acceptance-submit-$tag"; answerText = $answerText }) $null $null 60000 $cli $root
    $snapshot = Acceptance-Ipc "acceptance-snapshot-$tag" 'GET' "/api/study-threads/$threadId/challenges/$promptId" $null $null $null 60000 $cli $root
  }
  $verdict = $null
  if ($null -ne $submission) { $verdict = JsProp (JsProp (JsProp $submission 'json') 'submission') 'formalJudgement' }
  $verdictReason = ''
  $verdictSource = ''
  $verdictResult = ''
  if ($null -ne $verdict) {
    $verdictReason = [string](JsProp $verdict 'reason')
    $verdictSource = [string](JsProp $verdict 'source')
    $verdictResult = [string](JsProp $verdict 'result')
  }
  $responseRows = Invoke-DbQuery $root $python "select id, body, hint_used, source_type from review_session_responses where session_id = (select id from review_sessions where id = (select review_session_id from study_thread_challenges where thread_id = '$threadId'))"
  $challengeRows = Invoke-DbQuery $root $python "select id, state, prompt_id from study_thread_challenges where thread_id = '$threadId'"
  $resultCheckpoints = Invoke-DbQuery $root $python "select id, entry_kind, review_session_id, response_id from study_thread_checkpoints where thread_id = '$threadId' and entry_kind = 'challenge_result'"
  $answerStored = $false
  foreach ($row in $responseRows.items) { if ([string]$row.body -eq $answerText) { $answerStored = $true } }
  $submitStatus = 0
  if ($null -ne $submission) { $submitStatus = $submission.status }
  $snapshotStatus = 0
  if ($null -ne $snapshot) { $snapshotStatus = $snapshot.status }
  $challengeState = 'none'
  if ($challengeRows.items.Count -eq 1) { $challengeState = [string]$challengeRows.items[0].state }
  $challengeStatus = 0
  if ($null -ne $challenge) { $challengeStatus = $challenge.status }
  $challengeError = ''
  if ($null -ne $challenge) { $challengeError = $challenge.error }
  Add-BoolCheck 'acceptance-practice-manual-verdict' `
    ($challengeStatus -ge 200 -and $challengeStatus -lt 300 -and $promptId -ne '' -and $submitStatus -eq 200 -and $snapshotStatus -eq 200 -and $verdictResult -eq 'unknown' -and $verdictSource -eq 'not_judged' -and $verdictReason -eq 'no_frozen_rubric' -and $answerStored -and $challengeRows.items.Count -eq 1 -and $challengeState -eq 'submitted' -and $resultCheckpoints.items.Count -eq 1) `
    "challenge=$challengeStatus challenge_error=$challengeError prompt=$promptId submit=$submitStatus snapshot=$snapshotStatus verdict=result:$verdictResult/source:$verdictSource/reason:$verdictReason answer_in_db=$answerStored db_responses=$($responseRows.items.Count) challenge_state=$challengeState result_checkpoints=$($resultCheckpoints.items.Count)"

  $previewHtml = @(
    '<!doctype html>',
    '<html lang="zh-CN">',
    '<head>',
    '<meta charset="utf-8">',
    '<title>Study thread diagram</title>',
    '<style>body{margin:0;padding:24px;font-family:serif;color:#1a1a1a}</style>',
    '</head>',
    '<body>',
    '<main class="page">',
    '<h1>Sequence limits</h1>',
    '<p>Every monotone bounded sequence has a limit.</p>',
    '</main>',
    '</body>',
    '</html>'
  ) -join "`n"
  $preview = Page-Call 'Desktop.OpenGeneratedHtmlPreview' @($previewHtml) 60000 $cli $root
  $previewName = [string](JsProp (JsProp $preview 'value') 'fileName')
  $previewBytes = [int](JsProp (JsProp $preview 'value') 'bytes')
  $previewDir = Find-VMPreviewDir $root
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
  $managedAfterFirst = @(Get-ManagedPreviewFiles $previewDir.path)
  $previewOk = [bool](JsProp $preview 'ok')
  Add-BoolCheck 'acceptance-preview-artifact' `
    ($previewOk -and $previewName -ne '' -and $previewBytes -gt 0 -and $nameDigest -ne '' -and $nameDigest -eq $storedHash -and $storedLength -eq $previewBytes -and $managedAfterFirst.Count -eq 1) `
    "binding_ok=$previewOk fileName=$previewName bytes=$previewBytes stored_bytes=$storedLength name_digest=$nameDigest file_sha256_32=$storedHash dir=$($previewDir.path) root=$($previewDir.root) managed_files=$($managedAfterFirst.Count) error=$(JsProp $preview 'error')"

  $storedText = ''
  if ($previewPath -ne '' -and (Test-Path $previewPath)) { $storedText = Read-Utf8 $previewPath }
  $cspOk = $storedText -match '(?s)<head[^>]*>\s*<meta http-equiv="Content-Security-Policy" content="default-src ''none''; style-src ''unsafe-inline''; form-action ''none''; base-uri ''none''" />'
  $noScript = -not ($storedText -match '(?i)<script')
  $noRemote = -not ($storedText -match '(?i)https?://')
  if ($storedText -ne '') { [IO.File]::WriteAllText((Join-Path $evidence 'preview-artifact.html'), $storedText, [Text.UTF8Encoding]::new($false)) }
  Add-BoolCheck 'acceptance-preview-untrusted' `
    ($cspOk -and $noScript -and $noRemote -and $storedText.Length -gt 0) `
    "csp_meta_first=$cspOk has_script=$(-not $noScript) has_remote_url=$(-not $noRemote) bytes=$($storedText.Length)"

  $filesBeforeBounds = @(Get-ManagedPreviewFiles $previewDir.path).Count
  $emptyAnswer = Page-Call 'Desktop.OpenGeneratedHtmlPreview' @('') 60000 $cli $root
  $largeCode = Page-Eval 'return await (async () => { try { await window.mygo.call("Desktop.OpenGeneratedHtmlPreview", "x".repeat(4194305)); return "NO_ERROR"; } catch (e) { return String((e && e.message) || e); } })();' 60000 $cli $root
  $foreignHtml = '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Foreign</title></head><body><main><h1>Foreign script</h1><script>alert(1)</script></main></body></html>'
  $foreignAnswer = Page-Call 'Desktop.OpenGeneratedHtmlPreview' @($foreignHtml) 60000 $cli $root
  $filesAfterBounds = @(Get-ManagedPreviewFiles $previewDir.path).Count
  $seedNames = @()
  if ($previewDir.path -ne '') {
    for ($i = 0; $i -lt 8; $i++) {
      $seedName = 'zhifan-explainer-' + [guid]::NewGuid().ToString('N').Substring(0, 32) + '.html'
      $seedPath = Join-Path $previewDir.path $seedName
      [IO.File]::WriteAllText($seedPath, ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>seed ' + $i + '</title></head><body><main><p>seed</p></main></body></html>'), [Text.UTF8Encoding]::new($false))
      (Get-Item $seedPath).LastWriteTimeUtc = (Get-Date).ToUniversalTime().AddMinutes(-10 + $i)
      $seedNames += $seedName
    }
  }
  $retentionAnswer = Page-Call 'Desktop.OpenGeneratedHtmlPreview' @($previewHtml) 60000 $cli $root
  $filesAfterRetention = @(Get-ManagedPreviewFiles $previewDir.path)
  $retentionNames = @($filesAfterRetention | ForEach-Object { $_.Name })
  $oldestSeed = if ($seedNames.Count -gt 0) { $seedNames[0] } else { '' }
  $oldestGone = ($oldestSeed -ne '') -and ($retentionNames -notcontains $oldestSeed)
  $keptArtifact = $retentionNames -contains $previewName
  $emptyCode = [string](JsProp $emptyAnswer 'error')
  $foreignCode = [string](JsProp $foreignAnswer 'error')
  Add-BoolCheck 'acceptance-preview-bounds' `
    ($emptyCode -match '^EXPLAINER_HTML_EMPTY' -and $largeCode -match '^EXPLAINER_HTML_TOO_LARGE' -and $foreignCode -match '^EXPLAINER_HTML_NOT_GENERATED' -and $filesBeforeBounds -eq $filesAfterBounds -and $filesAfterRetention.Count -eq 8 -and $oldestGone -and $keptArtifact -and [bool](JsProp $retentionAnswer 'ok')) `
    "empty=$($emptyCode.Split(':')[0]) too_large=$($largeCode.Split(':')[0]) foreign=$($foreignCode.Split(':')[0]) refused_wrote_nothing=$($filesBeforeBounds -eq $filesAfterBounds)(count=$filesAfterBounds) retention_managed=$($filesAfterRetention.Count) oldest_seed_pruned=$oldestGone artifact_kept=$keptArtifact"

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
  $cancelRaw = Page-Eval $cancelScript 90000 $cli $root
  $cancelAttempts = @()
  try {
    $parsedCancel = $cancelRaw | ConvertFrom-Json
    if ($null -ne $parsedCancel) {
      if ($parsedCancel -is [System.Array]) {
        foreach ($item in $parsedCancel) { $cancelAttempts += $item }
      } else {
        $cancelAttempts += $parsedCancel
      }
    }
  } catch { $cancelAttempts = @() }
  $cancelled = $null
  foreach ($attempt in $cancelAttempts) {
    $text = [string](JsProp (JsProp $attempt 'outcome') 'error')
    if ($text -like 'IPC_CANCELLED*') { $cancelled = $attempt; break }
  }
  $notInternal = $true
  $notExited = $true
  foreach ($attempt in $cancelAttempts) {
    $text = [string](JsProp (JsProp $attempt 'outcome') 'error')
    if ($text -like '*DESKTOP_INTERNAL*' -or $text -like '*IPC_INTERNAL*') { $notInternal = $false }
    if ($text -like '*BACKEND_EXITED*') { $notExited = $false }
  }
  $cancelDetail = ($cancelAttempts | ForEach-Object { "delay=$($_.delay)($($_.elapsedMs)ms)->$(if ([string](JsProp $_.outcome 'error') -ne '') { [string](JsProp $_.outcome 'error') } else { 'status=' + [string](JsProp $_.outcome 'status') })" }) -join '; '
  $cancelledDelay = 'none'
  if ($null -ne $cancelled) { $cancelledDelay = [string]$cancelled.delay }
  Add-BoolCheck 'acceptance-cancel-inflight-code' `
    ($null -ne $cancelled -and $notInternal -and $notExited) `
    "attempts=$($cancelAttempts.Count) expected_delay=$cancelledDelay outcome=[$cancelDetail] no_internal_code=$notInternal no_backend_exited=$notExited"

  $afterCancel = Acceptance-Ipc "acceptance-after-cancel-$tag" 'GET' '/api/documents' $null $null $null 60000 $cli $root
  $workersAfterCancel = @(Get-WorkerProcesses $hostProc.Pid)
  $providerRows = Invoke-DbQuery $root $python 'select count(*) as n from provider_calls'
  $providerCount = -1
  if ($providerRows.items.Count -eq 1) { $providerCount = [int]$providerRows.items[0].n }
  Add-BoolCheck 'acceptance-cancel-no-residue' `
    ($afterCancel.status -eq 200 -and $workersAfterCancel.Count -ge 1 -and $providerCount -eq 0) `
    "next_call_status=$($afterCancel.status) next_call_error=$($afterCancel.error) workers=$($workersAfterCancel.Count) [$(($workersAfterCancel | ForEach-Object { "$($_.pid):$($_.name)" }) -join ', ')] provider_calls=$providerCount"

  $workers = @(Get-WorkerProcesses $hostProc.Pid)
  $killedPid = 0
  if ($workers.Count -ge 1) {
    $killedPid = [int]$workers[0].pid
    foreach ($worker in $workers) { Stop-Process -Id ([int]$worker.pid) -Force -ErrorAction SilentlyContinue }
  }
  $exitedObserved = $false
  if ($killedPid -ne 0) {
    $deadline = (Get-Date).AddSeconds(30)
    while ((Get-Date) -lt $deadline) {
      $status = Page-Call 'Desktop.GetBackendStatus' $null 30000 $cli $root
      $value = JsProp $status 'value'
      if ([bool](JsProp $status 'ok') -and [bool](JsProp $value 'has_child') -eq $false -and [bool](JsProp $value 'running') -eq $false) { $exitedObserved = $true; break }
      Start-Sleep -Milliseconds 200
    }
  }
  $statusAfterKill = Page-Call 'Desktop.GetBackendStatus' $null 30000 $cli $root
  $statusValue = JsProp $statusAfterKill 'value'
  $callAfterKill = Acceptance-Ipc "acceptance-after-exit-$tag" 'GET' '/api/documents' $null $null $null 60000 $cli $root
  $exitedCode = $callAfterKill.error
  Add-BoolCheck 'acceptance-backend-exit-observed' `
    ($killedPid -ne 0 -and $exitedObserved -and -not $callAfterKill.ok -and $exitedCode -like 'BACKEND_EXITED*') `
    "killed_pid=$killedPid observed_has_child_false=$exitedObserved status=$(JsProp $statusValue 'status') running=$(JsProp $statusValue 'running') has_child=$(JsProp $statusValue 'has_child') healthy=$(JsProp $statusValue 'healthy') call_settled=$($callAfterKill.ok) call_status=$($callAfterKill.status) call_code=[$exitedCode]"

  $restartStart = Page-Call 'Desktop.StartBackend' $null 60000 $cli $root
  $startAloneRecovered = $false
  $startDeadline = (Get-Date).AddSeconds(25)
  while ((Get-Date) -lt $startDeadline) {
    $probe = JsProp (Page-Call 'Desktop.GetBackendStatus' $null 30000 $cli $root) 'value'
    if ([bool](JsProp $probe 'running') -and [bool](JsProp $probe 'healthy')) { $startAloneRecovered = $true; break }
    Start-Sleep -Milliseconds 400
  }
  $startAloneStatus = JsProp (Page-Call 'Desktop.GetBackendStatus' $null 30000 $cli $root) 'value'
  $startAloneWorkers = @(Get-WorkerProcesses $hostProc.Pid)
  Add-BoolCheck 'acceptance-backend-start-after-exit' $startAloneRecovered `
    "StartBackend answered [$(JsProp $restartStart 'value')] $(JsProp $restartStart 'error'); after 25s: status=$(JsProp $startAloneStatus 'status') running=$(JsProp $startAloneStatus 'running') healthy=$(JsProp $startAloneStatus 'healthy') has_child=$(JsProp $startAloneStatus 'has_child') message=$(JsProp $startAloneStatus 'message') workers=[$((($startAloneWorkers | ForEach-Object { $_.pid }) -join ','))]"

  $stopBackend = Page-Call 'Desktop.StopBackend' $null 60000 $cli $root
  $restartAgain = Page-Call 'Desktop.StartBackend' $null 60000 $cli $root
  $healthyAfterRestart = Wait-PageCondition $backendReadyScript 120 $cli $root
  $statusRecovered = JsProp (Page-Call 'Desktop.GetBackendStatus' $null 30000 $cli $root) 'value'
  $workersRecovered = @(Get-WorkerProcesses $hostProc.Pid)
  $readAfterRecovery = Acceptance-Ipc "acceptance-after-recovery-$tag" 'GET' '/api/documents' $null $null $null 60000 $cli $root
  $newPid = 0
  if ($workersRecovered.Count -ge 1) { $newPid = [int]$workersRecovered[0].pid }
  Add-BoolCheck 'acceptance-backend-restart-healthy' `
    ($stopBackend.ok -and $restartAgain.ok -and $healthyAfterRestart -and [bool](JsProp $statusRecovered 'running') -and [bool](JsProp $statusRecovered 'healthy') -and [bool](JsProp $statusRecovered 'has_child') -and $newPid -ne 0 -and $newPid -ne $killedPid -and $readAfterRecovery.status -eq 200) `
    "stop=[$(JsProp $stopBackend 'value')] start=[$(JsProp $restartAgain 'value')] status=$(JsProp $statusRecovered 'status') running=$(JsProp $statusRecovered 'running') healthy=$(JsProp $statusRecovered 'healthy') worker_pid=$killedPid->$newPid business_after=$($readAfterRecovery.status)"

  $runAttempt = Acceptance-Ipc "acceptance-model-run-$tag" 'POST' '/api/agent/runs' ([ordered]@{ input = 'Please explain sequence limits'; runtimeKind = 'dsh' }) $null $null 60000 $cli $root
  $feedbackAttempt = $null
  if ($promptId -ne '') {
    $feedbackAttempt = Acceptance-Ipc "acceptance-model-feedback-$tag" 'POST' "/api/study-threads/$threadId/challenges/$promptId/feedback" $null $null $null 60000 $cli $root
  }
  $revisionAfterSubmit = 0
  if ($null -ne $submission) { $revisionAfterSubmit = [int](JsProp (JsProp (JsProp $submission 'json') 'thread') 'revision') }
  $modelChallenge = $null
  if ($threadId -ne '' -and $revisionAfterSubmit -gt 0) {
    $modelChallenge = Acceptance-Ipc "acceptance-model-challenge-$tag" 'POST' "/api/study-threads/$threadId/challenges" ([ordered]@{ idempotencyKey = "acceptance-model-challenge-$tag"; expectedThreadRevision = $revisionAfterSubmit; mode = 'model' }) $null $null 60000 $cli $root
  }
  $runCode = Get-ErrorCode $runAttempt
  $feedbackCode = ''
  if ($null -ne $feedbackAttempt) { $feedbackCode = Get-ErrorCode $feedbackAttempt }
  $challengeCode = ''
  if ($null -ne $modelChallenge) { $challengeCode = Get-ErrorCode $modelChallenge }
  $feedbackStatus = 0
  if ($null -ne $feedbackAttempt) { $feedbackStatus = $feedbackAttempt.status }
  $modelChallengeStatus = 0
  if ($null -ne $modelChallenge) { $modelChallengeStatus = $modelChallenge.status }
  $modelCodes = Get-ModelRefusalCodes
  $finalProviderRows = Invoke-DbQuery $root $python 'select count(*) as n from provider_calls'
  $finalProvider = -1
  if ($finalProviderRows.items.Count -eq 1) { $finalProvider = [int]$finalProviderRows.items[0].n }
  $allNamed = ($modelCodes -contains $runCode) -and ($modelCodes -contains $feedbackCode) -and ($modelCodes -contains $challengeCode)
  Add-BoolCheck 'acceptance-nomodel-model-gate' `
    ($runAttempt.status -eq 503 -and $feedbackStatus -eq 503 -and $modelChallengeStatus -eq 503 -and $allNamed -and $finalProvider -eq 0) `
    "agent/runs=$($runAttempt.status):${runCode} feedback=${feedbackStatus}:${feedbackCode} model-challenge=${modelChallengeStatus}:${challengeCode} provider_calls=$finalProvider"
  Add-BoolCheck 'acceptance-provider-calls-zero' ($finalProvider -eq 0) `
    "provider_calls=$finalProvider (a model call here would mean the L3 gap was crossed without a decision)"

  $dbPath = Join-Path $root 'data\index\zhifan.sqlite3'
  $repoDb = Join-Path $StageDir 'repo\data\index\zhifan.sqlite3'
  Add-BoolCheck 'acceptance-data-root-isolated' ((Test-Path $dbPath) -and -not (Test-Path $repoDb)) `
    "isolated_db=$dbPath exists=$(Test-Path $dbPath) staged_repo_db=$repoDb exists=$(Test-Path $repoDb)"

  Stop-ProcessTree $hostProc.Pid
  Start-Sleep -Milliseconds 800
  $lastPid = $newPid
  $gone = $true
  if ($lastPid -ne 0) {
    $gone = $false
    for ($i = 0; $i -lt 50; $i++) {
      if ($null -eq (Get-Process -Id $lastPid -ErrorAction SilentlyContinue)) { $gone = $true; break }
      Start-Sleep -Milliseconds 100
    }
  }
  Add-BoolCheck 'acceptance-no-residual-worker' ($lastPid -eq 0 -or $gone) `
    "worker_pid=$lastPid still_running=$(-not $gone)"
}

$script:session = ''
try {
  switch ($Journey) {
    'smoke' { Invoke-Smoke }
    'business' { Invoke-Business }
    'acceptance' { Invoke-Acceptance }
  }
} catch {
  Add-Check 'journey-completed' 'FAIL' ($_.Exception.Message + ' ' + $_.ScriptStackTrace)
} finally {
  Stop-Tracked
}
Write-Result
