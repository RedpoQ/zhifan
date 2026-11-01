<#
Windows 原生验收：Tauri 桌面端启动、后端身份与 WebView2 渲染
四个场景全部针对真实的 zhifan-desktop.exe，不 mock 桌面端代码：
  A 占用者不是 zhifan-backend  -> 桌面端必须报错、不启动子进程、不吃掉外来服务
  B 占用者确认为 zhifan-backend -> 桌面端必须复用、不重复启动
  C 端口空闲                  -> 桌面端必须真实 spawn uvicorn，并在退出时清理
  D CDP 驱动真实 WebView2     -> 界面必须加载并渲染、无控制台报错，且启动器界面显示后端日志
#>

$ErrorActionPreference = 'Stop'

# This script lives in <repo>/scripts/desktop-acceptance/, so the repo root is
# two levels up. Nothing here is tied to a particular checkout path.
$Root   = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$OutDir = Join-Path $Root '.logs'
$Exe  = Join-Path $Root 'frontend\src-tauri\target\debug\zhifan-desktop.exe'
# Debug builds are console-subsystem binaries: main.rs applies
# windows_subsystem = "windows" only to release. Launching the exe therefore
# creates a console window, so every Start-Process below passes
# -WindowStyle Hidden. That hides the console only; the Tauri window is
# created later by winit and does not follow STARTUPINFO's show state.
$Log  = Join-Path $Root 'frontend\src-tauri\target\debug\desktop-startup.log'
$Py   = Join-Path $Root 'backend\.venv\Scripts\python.exe'
$Fake = Join-Path $PSScriptRoot 'fake-health.py'
$Out  = Join-Path $OutDir 'win-e2e.log'
$Port = 8010

if (-not (Test-Path $OutDir)) { New-Item -ItemType Directory -Force -Path $OutDir | Out-Null }
if (Test-Path $Out) { Remove-Item $Out -Force }

function W($msg) {
    Write-Output $msg
    Add-Content -Path $Out -Value "$msg"
}

function Test-Port([int]$p, [int]$timeoutMs = 1000) {
    $c = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $c.BeginConnect('127.0.0.1', $p, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne($timeoutMs)) { return $false }
        $c.EndConnect($iar)
        return $true
    } catch {
        return $false
    } finally {
        $c.Close()
    }
}

function Wait-PortState([int]$p, [bool]$up, [int]$sec) {
    $deadline = (Get-Date).AddSeconds($sec)
    while ((Get-Date) -lt $deadline) {
        if ((Test-Port $p 500) -eq $up) { return $true }
        Start-Sleep -Milliseconds 300
    }
    return ((Test-Port $p 500) -eq $up)
}

function Get-Health([int]$p) {
    try {
        return (Invoke-WebRequest -Uri "http://127.0.0.1:$p/health" -TimeoutSec 3 -UseBasicParsing).Content
    } catch {
        return "ERR: $($_.Exception.Message)"
    }
}

function Wait-LogMatch([string]$pattern, [int]$sec) {
    $deadline = (Get-Date).AddSeconds($sec)
    while ((Get-Date) -lt $deadline) {
        if (Test-Path $Log) {
            $t = Get-Content -Path $Log -Raw
            if ($t -and ($t -match $pattern)) { return $true }
        }
        Start-Sleep -Milliseconds 200
    }
    return $false
}

# 只匹配本验收目录启动的 python 进程，避免误伤用户已有的服务
function Get-AcceptancePython {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -like '*zhifan-accept-20261031*' -and $_.CommandLine -match 'uvicorn' } |
        Select-Object ProcessId, ParentProcessId, @{ n = 'Cmd'; e = { $_.CommandLine } }
}

function Get-AcceptanceApp {
    Get-Process -Name 'zhifan-desktop' -ErrorAction SilentlyContinue | Where-Object {
        try { $_.Path -like '*zhifan-accept-20261031*' } catch { $false }
    }
}

function Stop-AcceptanceApp {
    Get-AcceptanceApp | ForEach-Object {
        try { Stop-Process -Id $_.Id -Force -ErrorAction Stop } catch { W "  (stop app $($_.Id) failed: $($_.Exception.Message))" }
    }
    Start-Sleep -Seconds 2
}

# 递归结束整棵进程树（vite 会派生 esbuild 子进程）
function Stop-Tree([int]$procId) {
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$procId" -ErrorAction SilentlyContinue | ForEach-Object {
        Stop-Tree -procId $_.ProcessId
    }
    try { Stop-Process -Id $procId -Force -ErrorAction Stop } catch { }
}

$results = New-Object System.Collections.ArrayList
function Add-Result($name, [bool]$ok, $detail) {
    [void]$results.Add([pscustomobject]@{
            Scenario = $name
            Result   = $(if ($ok) { 'PASS' } else { 'FAIL' })
            Detail   = $detail
        })
    W ("  -> {0} : {1}" -f $(if ($ok) { 'PASS' } else { 'FAIL' }), $name)
}

W "===== zhifan Windows native acceptance ($(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')) ====="
W "exe : $Exe"
W "log : $Log"
W "py  : $Py"

foreach ($p in @($Exe, $Py, $Fake)) {
    if (-not (Test-Path $p)) { W "PRECONDITION FAILED: missing $p"; exit 2 }
}

# ---------- 预清理 ----------
W "`n--- preflight ---"
Stop-AcceptanceApp
Get-AcceptancePython | ForEach-Object {
    W "  killing leftover acceptance python pid=$($_.ProcessId)"
    try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch { }
}
Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like '*fake-health.py*' } |
    ForEach-Object {
        W "  killing leftover fake-health pid=$($_.ProcessId)"
        try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch { }
    }
$free = Wait-PortState $Port $false 20
W "port $Port free before start: $free"
if (-not $free) { W "PRECONDITION FAILED: port $Port is busy"; exit 2 }

# ---------- A: 外来服务占用端口 ----------
W "`n===== Scenario A: foreign listener on $Port (must refuse, must not spawn) ====="
if (Test-Path $Log) { Remove-Item $Log -Force }
$fakeA = Start-Process -FilePath $Py -ArgumentList @($Fake, "$Port", 'foreign') -PassThru -WindowStyle Hidden
if (-not (Wait-PortState $Port $true 15)) { W "PRECONDITION FAILED: fake server did not listen"; exit 2 }
W "fake health body: $(Get-Health $Port)"

$appA = Start-Process -FilePath $Exe -PassThru -WindowStyle Hidden
W "app pid=$($appA.Id); waiting for bg-thread outcome..."
$seenA = Wait-LogMatch 'bg-thread: backend' 25
Start-Sleep -Seconds 2
$logA = if (Test-Path $Log) { Get-Content -Path $Log -Raw } else { '' }
W "--- desktop-startup.log ---"
W $logA
$uvA = @(Get-AcceptancePython)
W "acceptance uvicorn processes: $($uvA.Count)"
$uvA | ForEach-Object { W "  pid=$($_.ProcessId) ppid=$($_.ParentProcessId)" }
$fakeAliveA = -not $fakeA.HasExited
$healthA = Get-Health $Port
W "foreign listener still answering: $healthA"

Add-Result 'A: bg-thread reported failure' ($seenA -and ($logA -match 'bg-thread: backend start failed')) ''
Add-Result 'A: error names the port conflict' ($logA -match '8010 被其他进程占用或服务异常') ''
Add-Result 'A: log shows failure, not a start' ($logA -notmatch 'bg-thread: backend started') ''
Add-Result 'A: no uvicorn child' ($uvA.Count -eq 0) ''
Add-Result 'A: foreign listener untouched' ($fakeAliveA -and ($healthA -match 'unknown-service')) ''

Stop-AcceptanceApp
try { Stop-Process -Id $fakeA.Id -Force -ErrorAction Stop } catch { }

# ---------- B: 已确认为 zhifan-backend 的复用 ----------
W "`n===== Scenario B: valid zhifan-backend already on $Port (must reuse) ====="
if (Test-Path $Log) { Remove-Item $Log -Force }
$fakeB = Start-Process -FilePath $Py -ArgumentList @($Fake, "$Port", 'zhifan') -PassThru -WindowStyle Hidden
if (-not (Wait-PortState $Port $true 15)) { W "PRECONDITION FAILED: fake server did not listen"; exit 2 }
W "fake health body: $(Get-Health $Port)"

$appB = Start-Process -FilePath $Exe -PassThru -WindowStyle Hidden
W "app pid=$($appB.Id); waiting for bg-thread outcome..."
$seenB = Wait-LogMatch 'bg-thread: backend' 25
Start-Sleep -Seconds 2
$logB = if (Test-Path $Log) { Get-Content -Path $Log -Raw } else { '' }
W "--- desktop-startup.log ---"
W $logB
$uvB = @(Get-AcceptancePython)
W "acceptance uvicorn processes: $($uvB.Count)"
$uvB | ForEach-Object { W "  pid=$($_.ProcessId) ppid=$($_.ParentProcessId)" }
$fakeAliveB = -not $fakeB.HasExited
W "existing backend still answering: $(Get-Health $Port)"

Add-Result 'B: bg-thread reported reuse' ($seenB -and ($logB -match 'bg-thread: backend started: Backend already running on port 8010')) ''
Add-Result 'B: log shows no start failure' ($logB -notmatch 'bg-thread: backend start failed') ''
Add-Result 'B: log shows no spawn attempt' ($logB -notmatch 'Backend starting on port 8010') ''
Add-Result 'B: no uvicorn child' ($uvB.Count -eq 0) ''
Add-Result 'B: existing backend untouched' ($fakeAliveB -and ((Get-Health $Port) -match 'zhifan-backend')) ''

Stop-AcceptanceApp
try { Stop-Process -Id $fakeB.Id -Force -ErrorAction Stop } catch { }
[void](Wait-PortState $Port $false 15)

# ---------- C: 端口空闲，真实 spawn ----------
W "`n===== Scenario C: free port (real spawn + cleanup on exit) ====="
if (Test-Path $Log) { Remove-Item $Log -Force }
$portFreeC = Wait-PortState $Port $false 15
W "port $Port free: $portFreeC"
if (-not $portFreeC) { W "PRECONDITION FAILED: port busy"; exit 2 }

$appC = Start-Process -FilePath $Exe -PassThru -WindowStyle Hidden
W "app pid=$($appC.Id); waiting for bg-thread outcome..."
$seenC = Wait-LogMatch 'bg-thread: backend' 30
Start-Sleep -Seconds 3
$logC = if (Test-Path $Log) { Get-Content -Path $Log -Raw } else { '' }
W "--- desktop-startup.log ---"
W $logC

$healthUp = Wait-PortState $Port $true 30
$healthBody = if ($healthUp) { Get-Health $Port } else { '(port never opened)' }
W "backend /health: $healthBody"

$uvC = @(Get-AcceptancePython)
W "acceptance uvicorn processes: $($uvC.Count)"
$uvC | ForEach-Object { W "  pid=$($_.ProcessId) ppid=$($_.ParentProcessId) cmd=$($_.Cmd.Substring(0, [Math]::Min(180, $_.Cmd.Length)))" }

# 窗口标题只做观察，不再作为断言：Get-Process 的 MainWindowTitle 来自进程快照缓存，
# 上一轮就返回空串。窗口是否真的渲染改由场景 D 通过 CDP 读 document.title 断言。
$appProc = Get-Process -Id $appC.Id -ErrorAction SilentlyContinue
if ($appProc) { $appProc.Refresh() }
$winTitle = if ($appProc) { $appProc.MainWindowTitle } else { '(process exited)' }
W "app window title (observation only): '$winTitle'"

Add-Result 'C: bg-thread reported spawn' ($seenC -and ($logC -match 'bg-thread: backend started: Backend starting on port 8010')) ''
$supC = @($uvC | Where-Object { $_.Cmd -match '\-u\s+\-c\s' })
$uvCArgs = @($uvC | Where-Object { $_.Cmd -match '\-m\s+uvicorn\s+app\.main:app\b' -and $_.Cmd -match '--app-dir\s+\S*zhifan-accept-20261031\\backend' -and $_.Cmd -match '--host\s+127\.0\.0\.1' -and $_.Cmd -match '--port\s+8010' })
W "supervisor-mode processes: $($supC.Count); uvicorn argv matches: $($uvCArgs.Count)"
Add-Result 'C: spawn used supervisor + expected uvicorn argv' ($supC.Count -ge 1 -and $uvCArgs.Count -ge 1) ''
Add-Result 'C: real backend answers /health' ($healthUp -and ($healthBody -match '"service":"zhifan-backend"')) ''
Add-Result 'C: backend process tree exists' ($uvC.Count -ge 1) ''

W "`n--- killing the desktop app (tests Job Object / supervisor cleanup) ---"
Stop-AcceptanceApp
$killedAt = Get-Date
$uvAfter = @()
$clearedDeadline = (Get-Date).AddSeconds(15)
do {
    Start-Sleep -Milliseconds 500
    $uvAfter = @(Get-AcceptancePython)
} while ($uvAfter.Count -gt 0 -and (Get-Date) -lt $clearedDeadline)
$portAfter = Test-Port $Port 1000
W "leftover uvicorn after app exit: $($uvAfter.Count)"
$uvAfter | ForEach-Object { W "  STILL ALIVE pid=$($_.ProcessId) ppid=$($_.ParentProcessId)" }
W "port $Port still listening after app exit: $portAfter"
W "cleanup observed after $([int]((Get-Date) - $killedAt).TotalSeconds)s"

Add-Result 'C: backend dies with the desktop app' ($uvAfter.Count -eq 0 -and -not $portAfter) ''

# ---------- D: CDP 驱动真实 WebView2 ----------
W "`n===== Scenario D: CDP over real WebView2 (UI render + launcher logs) ====="
$CdpPort = 3199
$VitePort = 5173
$Frontend = Join-Path $Root 'frontend'
$CdpScript = Join-Path $PSScriptRoot 'cdp-check.mjs'
$CdpJson = Join-Path $OutDir 'cdp-d.json'
$NodeExe = (Get-Command node.exe -ErrorAction SilentlyContinue).Source
$ViteBin = Join-Path $Frontend 'node_modules\vite\bin\vite.js'

if (-not (Test-Path $CdpScript)) { W "PRECONDITION FAILED: missing $CdpScript"; exit 2 }
if (-not $NodeExe) { W "PRECONDITION FAILED: node.exe not found"; exit 2 }
if (-not (Test-Path $ViteBin)) { W "PRECONDITION FAILED: missing $ViteBin"; exit 2 }
foreach ($p in @($Port, $CdpPort, $VitePort)) {
    if (-not (Wait-PortState $p $false 15)) { W "PRECONDITION FAILED: port $p is busy"; exit 2 }
}

if (Test-Path $Log) { Remove-Item $Log -Force }
if (Test-Path $CdpJson) { Remove-Item $CdpJson -Force }

$vite = Start-Process -FilePath $NodeExe -ArgumentList @('node_modules/vite/bin/vite.js', '--port', "$VitePort", '--strictPort', '--host', '127.0.0.1') -WorkingDirectory $Frontend -PassThru -WindowStyle Hidden
$viteUp = Wait-PortState $VitePort $true 60
W "vite pid=$($vite.Id) listening on ${VitePort}: $viteUp"
if (-not $viteUp) { W "PRECONDITION FAILED: vite did not listen on $VitePort"; Stop-Tree $vite.Id; exit 2 }

# 预热：先触发 vite 依赖预构建，避免 WebView2 首次加载时还在优化依赖
try {
    [void](Invoke-WebRequest -Uri "http://127.0.0.1:$VitePort/" -TimeoutSec 30 -UseBasicParsing)
    [void](Invoke-WebRequest -Uri "http://127.0.0.1:$VitePort/src/main.tsx" -TimeoutSec 60 -UseBasicParsing)
    W "vite warm-up: ok"
} catch { W "vite warm-up: $($_.Exception.Message)" }

$d = $null; $cdpUp = $false; $dExit = -1
$env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = "--remote-debugging-port=$CdpPort"
try {
    $appD = Start-Process -FilePath $Exe -PassThru -WindowStyle Hidden
    W "app pid=$($appD.Id); webview2 args=$($env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS)"
    $cdpUp = Wait-PortState $CdpPort $true 40
    W "cdp endpoint on ${CdpPort}: $cdpUp"
    $healthUpD = Wait-PortState $Port $true 40
    W "backend port $Port up: $healthUpD"
    & $NodeExe $CdpScript "$CdpPort" 'localhost:5173' $CdpJson
    $dExit = $LASTEXITCODE
} catch { W "scenario D error: $($_.Exception.Message)" }
finally { Remove-Item Env:\WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS -ErrorAction SilentlyContinue }
W "cdp-check exit code: $dExit"
if (Test-Path $CdpJson) {
    try { $d = Get-Content -Path $CdpJson -Raw -Encoding utf8 | ConvertFrom-Json } catch { W "parse cdp json failed: $($_.Exception.Message)" }
}
if ($d) {
    W "cdp: pageUrl=$($d.pageUrl) readyState=$($d.readyState) title=$($d.title)"
    W "cdp: rootChildren=$($d.rootChildCount) logLines=$($d.logLineCount) has8010=$($d.bodyTextHas8010) hasMsg=$($d.bodyTextHasBackendMsg)"
    W "cdp: launcherReached=$($d.launcherReached) consoleErrors=$(@($d.consoleErrors).Count) exceptions=$(@($d.exceptions).Count) error=$($d.error)"
    foreach ($l in @($d.backendLogSample)) { W "  ui-log: $l" }
} else { W "cdp: no result json" }

$logD = if (Test-Path $Log) { Get-Content -Path $Log -Raw } else { '' }
W "--- desktop-startup.log (scenario D) ---"
W $logD
$logReachedD = $logD -match 'bg-thread: backend started: Backend starting on port 8010'

$dUrl   = $d -and [bool]$d.urlMatches
$dReady = $d -and ($d.readyState -eq 'complete')
$dRoot  = $d -and ([int]$d.rootChildCount -gt 0)
$dTitle = $d -and ($d.title -eq '知返 - Zhifan Professional Learning')
$dClean = $d -and (@($d.consoleErrors).Count -eq 0) -and (@($d.exceptions).Count -eq 0)
$dMsg   = $d -and [bool]$d.bodyTextHasBackendMsg

Add-Result 'D: webview loaded the app page' ($cdpUp -and $dUrl -and $dReady) ''
Add-Result 'D: react mounted in the webview' ([bool]$dRoot) ''
Add-Result 'D: document title is the app title' ([bool]$dTitle) ''
Add-Result 'D: no console errors or uncaught exceptions' ([bool]$dClean) ''
Add-Result 'D: backend startup log visible in launcher UI' ([bool]($dMsg -and $logReachedD)) ''

W "`n--- scenario D teardown ---"
Stop-AcceptanceApp
Get-AcceptancePython | ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch { } }
Stop-Tree $vite.Id
Start-Sleep -Seconds 1
$freeD810 = Wait-PortState $Port $false 15
$freeDcdp = Wait-PortState $CdpPort $false 15
$freeDvite = Wait-PortState $VitePort $false 15
W "after D: 8010 free=$freeD810 3199 free=$freeDcdp 5173 free=$freeDvite"

# ---------- 汇总 ----------
W "`n===== summary ====="
$fail = 0
foreach ($r in $results) {
    W ("{0,-5} {1}" -f $r.Result, $r.Scenario)
    if ($r.Result -eq 'FAIL') { $fail++ }
}
W "FAILED CHECKS: $fail / $($results.Count)"

Stop-AcceptanceApp
Get-AcceptancePython | ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch { } }

exit $fail
