# Fixed Windows-side launcher for Zhifan verification requests.
# It runs as the signed-in user without elevation and accepts only the
# whitelisted journey script from a staged, SHA-checked candidate package.
param(
  [string]$Share = '\\host.lan\Data\zhifan-verify',
  [string]$InstallRoot = 'C:\zf\verify'
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch {}

if ($env:ZHIFAN_VM_LAUNCHER_MUTEX -ne 'off') {
  $created = $false
  $mutex = New-Object System.Threading.Mutex($true, 'Local\ZhifanVerifyLauncher', [ref]$created)
  if (-not $created) { Write-Output 'launcher already running'; exit 0 }
}

if (-not (Test-Path $Share)) {
  $fallback = '\\172.30.0.1\Data\zhifan-verify'
  if (Test-Path $fallback) { $Share = $fallback }
}

$requestsDir = Join-Path $Share 'requests'
$resultsDir = Join-Path $Share 'results'
$stagesDir = Join-Path $Share 'stages'
$workRoot = Join-Path $InstallRoot 'work'
$handledRoot = Join-Path $InstallRoot 'handled'
$heartbeatPath = Join-Path $Share 'launcher.ready'

foreach ($dir in @($requestsDir, $resultsDir, $stagesDir, $workRoot, $handledRoot)) {
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
}

function Find-Python {
  $candidates = @()
  if ($env:ZHIFAN_WIN_PYTHON) { $candidates += $env:ZHIFAN_WIN_PYTHON }
  $candidates += @(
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

function Find-WebView2 {
  $keys = @(
    'HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}',
    'HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}',
    'HKCU:\SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
  )
  foreach ($key in $keys) {
    try {
      $item = Get-ItemProperty -Path $key -ErrorAction Stop
      if ($item.pv -and $item.pv -ne '0.0.0.0') { return $item.pv }
    } catch { $null = $_ }
  }
  $dirs = @(
    'C:\Program Files (x86)\Microsoft\EdgeWebView\Application',
    'C:\Program Files\Microsoft\EdgeWebView\Application'
  )
  foreach ($dir in $dirs) {
    if (Test-Path $dir) {
      $child = Get-ChildItem -Path $dir -Directory -ErrorAction SilentlyContinue | Select-Object -First 1
      if ($child) { return $child.Name }
    }
  }
  return $null
}

$python = Find-Python
$webview2 = Find-WebView2

function Write-AtomicText([string]$Path, [string]$Text) {
  $tmp = "$Path.tmp-$PID"
  [IO.File]::WriteAllText($tmp, $Text, [Text.UTF8Encoding]::new($false))
  if (Test-Path $Path) { Remove-Item -Path $Path -Force -ErrorAction SilentlyContinue }
  Move-Item -Path $tmp -Destination $Path -Force
}

function Write-Heartbeat {
  $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
  $payload = [ordered]@{
    version    = 1
    pid        = $PID
    heartbeatAt = $stamp
    hostname   = $env:COMPUTERNAME
    user       = [Environment]::UserName
    python     = $python
    webview2   = $webview2
    launcher   = $PSCommandPath
    share      = $Share
  }
  try {
    $text = ($payload | ConvertTo-Json -Compress)
    $local = Join-Path $InstallRoot 'heartbeat.json'
    Write-AtomicText $local $text
    $tmp = Join-Path $InstallRoot 'launcher.ready.tmp'
    [IO.File]::WriteAllText($tmp, $text, [Text.UTF8Encoding]::new($false))
    Copy-Item -Path $tmp -Destination $heartbeatPath -Force
    Remove-Item -Path $tmp -Force -ErrorAction SilentlyContinue
  } catch { $null = $_ }
}

function Write-Result([string]$RunId, [string]$Json) {
  $dir = Join-Path $resultsDir $RunId
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  $target = Join-Path $dir 'result.json'
  $tmp = Join-Path $dir "result.tmp-$PID"
  [IO.File]::WriteAllText($tmp, $Json, [Text.UTF8Encoding]::new($false))
  Move-Item -Path $tmp -Destination $target -Force
}

function Blocked-Result($Request, [string]$Reason) {
  $runId = if ($Request -and $Request.runId) { [string]$Request.runId } else { 'invalid-request' }
  if ($runId -notmatch '^[A-Za-z0-9_-]{1,64}$') { $runId = 'invalid-request' }
  $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
  $payload = [ordered]@{
    version   = 1
    runId     = $runId
    sha       = if ($Request) { [string]$Request.sha } else { '' }
    journey   = if ($Request) { [string]$Request.journey } else { '' }
    nonce     = if ($Request) { [string]$Request.nonce } else { '' }
    status    = 'BLOCKED'
    exitCode  = 3
    startedAt = $stamp
    finishedAt = $stamp
    host      = $env:COMPUTERNAME
    user      = [Environment]::UserName
    checks    = @([ordered]@{ name = 'request-validation'; status = 'BLOCKED'; detail = $Reason })
  }
  Write-Result $runId ($payload | ConvertTo-Json -Depth 8)
}

function Test-Request($Request, [string]$Name) {
  if (-not $Request) { return 'request is not valid JSON' }
  if ([int]$Request.version -ne 1) { return 'unsupported request version' }
  if ($Name -ne ($Request.runId + '.json')) { return 'file name must equal runId.json' }
  if ([string]$Request.runId -notmatch '^[A-Za-z0-9_-]{1,64}$') { return 'invalid runId' }
  if ([string]$Request.sha -notmatch '^[0-9a-f]{40}$') { return 'invalid sha' }
  if (@('smoke', 'business', 'acceptance') -notcontains [string]$Request.journey) { return 'journey not whitelisted' }
  if ([string]$Request.nonce -notmatch '^[0-9a-f]{16,64}$') { return 'invalid nonce' }
  if ([string]$Request.payload -ne ('stages/' + $Request.runId + '.zip')) { return 'payload must be stages/<runId>.zip' }
  if ([string]$Request.payloadSha256 -notmatch '^[0-9a-f]{64}$') { return 'invalid payload hash' }
  $timeout = 0
  if (-not [int]::TryParse([string]$Request.timeoutSeconds, [ref]$timeout)) { return 'invalid timeoutSeconds' }
  if ($timeout -lt 30 -or $timeout -gt 3600) { return 'timeoutSeconds must be between 30 and 3600' }
  return ''
}

function Stop-Tree([int]$ProcessId) {
  try { & taskkill.exe /PID $ProcessId /T /F 2>&1 | Out-Null } catch { $null = $_ }
}

function Invoke-Request([string]$RequestFile, $Request) {
  $runId = [string]$Request.runId
  $name = [IO.Path]::GetFileName($RequestFile)
  $reason = Test-Request $Request ($name)
  if ($reason -ne '') {
    Blocked-Result $Request $reason
    return
  }
  $zip = Join-Path $Share ([string]$Request.payload)
  if (-not (Test-Path $zip)) {
    Blocked-Result $Request 'payload zip missing'
    return
  }
  $hash = (Get-FileHash -Path $zip -Algorithm SHA256).Hash.ToLower()
  if ($hash -ne ([string]$Request.payloadSha256).ToLower()) {
    Blocked-Result $Request 'payload hash mismatch'
    return
  }
  $work = Join-Path $workRoot $runId
  $resultLocal = Join-Path $workRoot "$runId-result.json"
  $logOut = Join-Path $workRoot "$runId-stdout.txt"
  $logErr = Join-Path $workRoot "$runId-stderr.txt"
  $released = $false
  try {
    if (Test-Path $work) { Remove-Item -Recurse -Force $work }
    New-Item -ItemType Directory -Force -Path $work | Out-Null
    Expand-Archive -Path $zip -DestinationPath $work -Force
    $manifestPath = Join-Path $work 'manifest.json'
    if (-not (Test-Path $manifestPath)) { Blocked-Result $Request 'manifest.json missing'; return }
    $manifest = Get-Content -Path $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ([string]$manifest.version -ne '1' -or [string]$manifest.runId -ne $runId -or [string]$manifest.sha -ne [string]$Request.sha -or [string]$manifest.journey -ne [string]$Request.journey -or [string]$manifest.nonce -ne [string]$Request.nonce) {
      Blocked-Result $Request 'manifest does not match request'
      return
    }
    # The journey script is installed locally by bootstrap; packages in the
    # shared folder never choose which script runs.
    $script = Join-Path $InstallRoot 'verify-windows-vm-journey.ps1'
    if (-not (Test-Path $script)) { Blocked-Result $Request 'fixed journey script missing from C:\zf\verify'; return }
    $stageDir = $work
    $start = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
    $startedAt = Get-Date
    Add-Content -Path (Join-Path $resultsDir 'launcher.log') -Value ("start " + $runId + " " + $start) -Encoding UTF8 -ErrorAction SilentlyContinue
    $timeoutSeconds = [int]$Request.timeoutSeconds
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $script, '-Journey', [string]$Request.journey, '-StageDir', $stageDir, '-WorkDir', (Join-Path $work 'run'), '-ResultPath', $resultLocal, '-Nonce', [string]$Request.nonce)
    $proc = Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -PassThru -WindowStyle Hidden -RedirectStandardOutput $logOut -RedirectStandardError $logErr
    if (-not $proc.WaitForExit($timeoutSeconds * 1000)) {
      Stop-Tree $proc.Id
      Blocked-Result $Request ('journey timed out after ' + $timeoutSeconds + 's')
      return
    }
    $exitCode = $proc.ExitCode
    if ($null -eq $exitCode) { $exitCode = -1 }
    if (-not (Test-Path $resultLocal)) {
      $detail = 'journey produced no result.json (exit ' + $exitCode + ')'
      Blocked-Result $Request $detail
      return
    }
    $result = Get-Content -Path $resultLocal -Raw -Encoding UTF8 | ConvertFrom-Json
    if ([string]$result.nonce -ne [string]$Request.nonce) { Blocked-Result $Request 'result nonce mismatch'; return }
    if ([string]$result.journey -ne [string]$Request.journey) { Blocked-Result $Request 'result journey mismatch'; return }
    $result | Add-Member -NotePropertyName runId -NotePropertyValue $runId -Force
    $result | Add-Member -NotePropertyName sha -NotePropertyValue ([string]$Request.sha) -Force
    $result | Add-Member -NotePropertyName host -NotePropertyValue $env:COMPUTERNAME -Force
    $result | Add-Member -NotePropertyName user -NotePropertyValue ([Environment]::UserName) -Force
    $result | Add-Member -NotePropertyName launcherPid -NotePropertyValue $PID -Force
    if (-not ($result.PSObject.Properties.Name -contains 'exitCode')) {
      $result | Add-Member -NotePropertyName exitCode -NotePropertyValue $exitCode -Force
    }
    $resultJson = $result | ConvertTo-Json -Depth 10
    $resultDir = Join-Path $resultsDir $runId
    New-Item -ItemType Directory -Force -Path $resultDir | Out-Null
    $evidenceSource = Join-Path $work 'run\evidence'
    if (Test-Path $evidenceSource) {
      Copy-Item -Path (Join-Path $evidenceSource '*') -Destination $resultDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    foreach ($log in @($logOut, $logErr)) {
      if (Test-Path $log) { Copy-Item -Path $log -Destination $resultDir -Force }
    }
    $tmp = Join-Path $resultDir 'result.tmp'
    [IO.File]::WriteAllText($tmp, $resultJson, [Text.UTF8Encoding]::new($false))
    Move-Item -Path $tmp -Destination (Join-Path $resultDir 'result.json') -Force
    $released = $true
    $finish = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
    Add-Content -Path (Join-Path $resultsDir 'launcher.log') -Value ("done " + $runId + " status=" + $result.status + " " + $finish) -Encoding UTF8 -ErrorAction SilentlyContinue
  } catch {
    try { Blocked-Result $Request ('launcher error: ' + $_.Exception.Message) } catch { $null = $_ }
  } finally {
    if ($released) {
      foreach ($target in @($work, $resultLocal, $logOut, $logErr)) {
        try { if (Test-Path $target) { Remove-Item -Recurse -Force -Path $target -ErrorAction SilentlyContinue } } catch { $null = $_ }
      }
    }
  }
}

New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
Set-Location $InstallRoot
Write-Heartbeat
while ($true) {
  try {
    # A unique create/delete through SMB breaks cached SMB3 directory leases,
    # so requests written on the Linux side appear without a multi-minute wait.
    try {
      $touchPath = Join-Path $requestsDir ('.touch-' + $PID + '-' + [DateTime]::UtcNow.Ticks)
      [IO.File]::WriteAllText($touchPath, [DateTime]::UtcNow.ToString('o'), [Text.UTF8Encoding]::new($false))
      [IO.File]::Delete($touchPath)
    } catch { $null = $_ }
    $paths = @()
    try {
      $paths = @([IO.Directory]::GetFiles($requestsDir, '*.json') | Sort-Object)
    } catch { $null = $_ }
    foreach ($path in $paths) {
      try {
        $runId = [IO.Path]::GetFileNameWithoutExtension($path)
        if ($runId -notmatch '^[A-Za-z0-9_-]{1,64}$') { continue }
        if (-not [IO.File]::Exists($path)) { continue }
        $request = $null
        try { $request = [IO.File]::ReadAllText($path, [Text.Encoding]::UTF8) | ConvertFrom-Json } catch { $request = $null }
        if (-not $request) {
          if (-not [IO.File]::Exists($path)) { continue }
          $stamp = [string][IO.File]::GetLastWriteTimeUtc($path).Ticks
          $doneMarker = Join-Path $handledRoot $runId
          if ((Test-Path $doneMarker) -and ([string](Get-Content -Path $doneMarker -Raw -ErrorAction SilentlyContinue).Trim() -eq ('invalid:' + $stamp))) {
            $existingInvalid = Join-Path $resultsDir (Join-Path $runId 'result.json')
            if (Test-Path $existingInvalid) { continue }
          }
          [IO.File]::WriteAllText($doneMarker, ('invalid:' + $stamp), [Text.UTF8Encoding]::new($false))
          Blocked-Result ([pscustomobject]@{ runId = $runId; sha = ''; journey = ''; nonce = '' }) 'request is not valid JSON'
          continue
        }
        $signature = [string]$request.nonce + ':' + [string]$request.payloadSha256
        $doneMarker = Join-Path $handledRoot $runId
        if (Test-Path $doneMarker) {
          $prior = ''
          try { $prior = [string](Get-Content -Path $doneMarker -Raw -ErrorAction SilentlyContinue).Trim() } catch { $prior = '' }
          if ($prior -eq $signature) { continue }
          Remove-Item -Path $doneMarker -Force -ErrorAction SilentlyContinue
        }
        $already = Join-Path $resultsDir (Join-Path $runId 'result.json')
        if (Test-Path $already) {
          $existing = $null
          try { $existing = Get-Content -Path $already -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $existing = $null }
          if ($existing -and [string]$existing.nonce -eq [string]$request.nonce) {
            [IO.File]::WriteAllText($doneMarker, $signature, [Text.UTF8Encoding]::new($false))
            continue
          }
          Remove-Item -Path (Join-Path $resultsDir $runId) -Recurse -Force -ErrorAction SilentlyContinue
        }
        [IO.File]::WriteAllText($doneMarker, $signature, [Text.UTF8Encoding]::new($false))
        Invoke-Request $path $request
      } catch {
        try { Add-Content -Path (Join-Path $resultsDir 'launcher.log') -Value ("request-error " + $runId + " " + (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss') + " " + $_.Exception.Message) -Encoding UTF8 -ErrorAction SilentlyContinue } catch { $null = $_ }
        continue
      }
    }
  } catch {
    try { Add-Content -Path (Join-Path $resultsDir 'launcher.log') -Value ("loop-error " + (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss') + " " + $_.Exception.Message) -Encoding UTF8 -ErrorAction SilentlyContinue } catch { $null = $_ }
  }
  Write-Heartbeat
  Start-Sleep -Milliseconds 1500
}
