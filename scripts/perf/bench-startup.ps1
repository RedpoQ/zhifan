#Requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PackageZip,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{40}$')][string]$SourceGitSha,
    [Parameter(Mandatory)][string]$WorkDirectory,
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9_-]*$')][string]$Dataset,
    [string]$FixtureDirectory,
    [ValidateSet('warm', 'cold')][string]$Mode = 'warm',
    [ValidateRange(1, 50)][int]$Runs = 5,
    [ValidateRange(5, 180)][int]$TimeoutSeconds = 40
)

$ErrorActionPreference = 'Stop'
if (!$IsWindows) { throw 'Run this benchmark on Windows with PowerShell 7.' }
if ($Mode -eq 'cold' -and $Runs -ne 1) { throw 'Use one run per cold-start session.' }
if ($Dataset -eq 'empty' -and $FixtureDirectory) { throw 'The empty dataset cannot use a fixture.' }
if ($Dataset -ne 'empty' -and (!$FixtureDirectory -or !(Test-Path -LiteralPath (Join-Path $FixtureDirectory 'index/zhifan.sqlite3') -PathType Leaf))) {
    throw 'Provide an isolated fixture directory with index/zhifan.sqlite3.'
}
$archive = (Get-Item -LiteralPath $PackageZip).FullName
if (!(Test-Path -LiteralPath $archive -PathType Leaf)) { throw 'Provide a portable ZIP archive.' }
if (Get-Process zhifan-desktop -ErrorAction SilentlyContinue) { throw 'Close the existing Zhifan desktop instance before measuring.' }

function Read-LogBytes([string]$Path) {
    if (!(Test-Path -LiteralPath $Path -PathType Leaf)) { return ,([byte[]]::new(0)) }
    $share = [IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete
    $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, $share)
    try {
        $memory = [IO.MemoryStream]::new()
        $stream.CopyTo($memory)
        return ,$memory.ToArray()
    } finally {
        $stream.Dispose()
    }
}

function Get-NewLogLines([string]$Path, [byte[]]$Prefix) {
    $bytes = Read-LogBytes $Path
    if ($bytes.Length -lt $Prefix.Length -or
        [Convert]::ToHexString($Prefix) -cne [Convert]::ToHexString($bytes, 0, $Prefix.Length)) {
        throw "Diagnostic log rotated or changed during the sample. Retry in a fresh session: $Path"
    }
    $text = [Text.Encoding]::UTF8.GetString($bytes, $Prefix.Length, $bytes.Length - $Prefix.Length)
    $lines = $text -split "`n"
    $lines | Select-Object -SkipLast 1 | ForEach-Object { $_.TrimEnd("`r") }
}

# The first two segments come from four native events. The third segment adds
# `frontend.settled` (#272), which the startup gate emits once per process after
# the first batch of read requests has been rendered. It is read when present,
# never substituted: `frontend.workspace_visible` is a lower bound on the same
# moment, so it cannot stand in for it.
function Read-StartupSample([string[]]$Lines, [DateTimeOffset]$LaunchedAt) {
    $events = @{}
    $settledOk = $null
    $settledRequests = $null
    foreach ($line in $Lines) {
        if ($line -notmatch '^(\S+) [A-Z]+ (process\.start|setup\.window\.shown|backend\.autostart\.(?:begin|finished)|frontend\.settled)(.*)$') { continue }
        $time = [DateTimeOffset]::Parse($Matches[1], [Globalization.CultureInfo]::InvariantCulture)
        $event = $Matches[2]
        $details = $Matches[3]
        if ($time -lt $LaunchedAt.AddMilliseconds(-1)) { throw 'Diagnostic event predates the launch.' }
        if ($event -eq 'setup.window.shown' -and $details -ne ' ok=true') { continue }
        if ($event -eq 'backend.autostart.finished' -and $details -ne ' ok=true') { throw 'Backend autostart reported a failure.' }
        if ($event -eq 'frontend.settled') {
            if ($details -notmatch '^ ok=(true|false) requests=(\d+)$') { throw "Malformed frontend.settled details: '$details'" }
            $settledOk = $Matches[1] -ceq 'true'
            $settledRequests = [int]$Matches[2]
            if (!$settledOk) { throw "Frontend settled reported a failed first batch: ok=false requests=$settledRequests" }
        }
        if ($events.ContainsKey($event)) { throw "Ambiguous diagnostic event: $event" }
        $events[$event] = $time
    }
    $hasCore = $true
    foreach ($name in 'process.start', 'setup.window.shown', 'backend.autostart.begin', 'backend.autostart.finished') {
        if (!$events.ContainsKey($name)) { $hasCore = $false }
    }
    $hasSettled = $events.ContainsKey('frontend.settled')
    if (!$hasCore) {
        # Partial trace: keep waiting. The caller reports which segment is missing.
        return [pscustomobject]@{ HasCore = $false; HasSettled = $hasSettled }
    }
    $start = $events['process.start']
    $shown = $events['setup.window.shown']
    $begin = $events['backend.autostart.begin']
    $ready = $events['backend.autostart.finished']
    if ($start -gt $shown -or $start -gt $begin -or $begin -gt $ready) { throw 'Diagnostic events are out of order.' }
    $settledMs = $null
    $backendToSettledMs = $null
    $windowToSettledMs = $null
    if ($hasSettled) {
        $settled = $events['frontend.settled']
        if ($settled -lt $ready) { throw 'frontend.settled predates backend readiness.' }
        $settledMs = [int]($settled - $start).TotalMilliseconds
        $backendToSettledMs = [int]($settled - $ready).TotalMilliseconds
        $windowToSettledMs = [int]($settled - $shown).TotalMilliseconds
    }
    [pscustomobject]@{
        HasCore = $true
        HasSettled = $hasSettled
        SettledOk = $settledOk
        SettledRequests = $settledRequests
        WindowVisibleMs = [int]($shown - $start).TotalMilliseconds
        BackendReadyMs = [int]($ready - $begin).TotalMilliseconds
        ProcessToReadyMs = [int]($ready - $start).TotalMilliseconds
        SettledMs = $settledMs
        BackendToSettledMs = $backendToSettledMs
        WindowToSettledMs = $windowToSettledMs
    }
}

function Get-Median([object[]]$Values) {
    $sorted = @($Values | Sort-Object)
    if ($sorted.Count -eq 0) { return $null }
    $middle = [int][math]::Floor($sorted.Count / 2)
    if ($sorted.Count % 2 -eq 1) { return [double]$sorted[$middle] }
    return ([double]$sorted[$middle - 1] + [double]$sorted[$middle]) / 2
}

function Format-Milliseconds([object]$Value) {
    if ($null -eq $Value) { return 'NA' }
    if ([double]$Value -eq [math]::Floor([double]$Value)) { return [string][int]$Value }
    return [string][math]::Round([double]$Value, 1)
}

# Medians and ranges for every segment, plus the end-to-end span the user feels:
# window on screen -> first-batch data rendered (`window_to_settled_ms`).
function Show-SegmentSummary([object[]]$Rows, [string]$Path) {
    $segments = [ordered]@{
        window_visible_ms = 'process.start -> setup.window.shown'
        backend_ready_ms = 'backend.autostart.begin -> backend.autostart.finished'
        process_to_ready_ms = 'process.start -> backend.autostart.finished'
        settled_ms = 'process.start -> frontend.settled'
        backend_to_settled_ms = 'backend.autostart.finished -> frontend.settled'
        window_to_settled_ms = 'setup.window.shown -> frontend.settled (end-to-end)'
    }
    $lines = @("n=$($Rows.Count)", 'segment`tmedian_ms`tmin_ms`tmax_ms`tsamples`twindow')
    foreach ($name in $segments.Keys) {
        $values = @($Rows | ForEach-Object { $_.$name } | Where-Object { $null -ne $_ } | ForEach-Object { [double]$_ })
        if ($values.Count -eq 0) {
            $lines += "$name`tNA`tNA`tNA`t0`t$($segments[$name])"
            continue
        }
        $stats = $values | Measure-Object -Minimum -Maximum
        $lines += (
            '{0}`t{1}`t{2}`t{3}`t{4}`t{5}' -f
            $name,
            (Format-Milliseconds (Get-Median $values)),
            (Format-Milliseconds $stats.Minimum),
            (Format-Milliseconds $stats.Maximum),
            $values.Count,
            $segments[$name]
        )
    }
    $okValues = @($Rows | ForEach-Object { $_.settled_ok } | Where-Object { $null -ne $_ })
    $requestValues = @($Rows | ForEach-Object { $_.settled_requests } | Where-Object { $null -ne $_ } | ForEach-Object { [int]$_ })
    $lines += "settled_ok=`ttrue=$(@($okValues | Where-Object { $_ }).Count) false=$(@($okValues | Where-Object { !$_ }).Count)"
    if ($requestValues.Count) {
        $lines += "settled_requests=`tmedian=$(Format-Milliseconds (Get-Median $requestValues)) range=$(($requestValues | Measure-Object -Minimum).Minimum)-$(($requestValues | Measure-Object -Maximum).Maximum)"
    } else {
        $lines += 'settled_requests=NA'
    }
    $text = $lines -join "`n"
    Set-Content -LiteralPath $Path -Value $text -Encoding utf8NoBOM
    $text
}

$root = [IO.Path]::GetFullPath($WorkDirectory)
$session = Join-Path $root ('startup-' + [Guid]::NewGuid().ToString('N'))
$local = Join-Path $session 'profile/AppData/Local'
$roaming = Join-Path $session 'profile/AppData/Roaming'
$archiveRoot = Join-Path $session 'package'
New-Item -ItemType Directory -Path $local, $roaming, $archiveRoot -Force | Out-Null
$sha256 = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
"package_sha256=$sha256 source_git_sha=$SourceGitSha session=$session"
[IO.Compression.ZipFile]::ExtractToDirectory($archive, $archiveRoot)
$executables = @(
    Get-Item -LiteralPath (Join-Path $archiveRoot 'zhifan-desktop.exe') -ErrorAction SilentlyContinue
    foreach ($directory in Get-ChildItem -LiteralPath $archiveRoot -Directory) {
        Get-Item -LiteralPath (Join-Path $directory.FullName 'zhifan-desktop.exe') -ErrorAction SilentlyContinue
    }
)
if ($executables.Count -ne 1) { throw 'Expected exactly one packaged zhifan-desktop.exe.' }
$exe = $executables[0]
$log = Join-Path $local 'com.zhifan.desktop/logs/zhifan-desktop.log'
$report = Join-Path $session 'startup.tsv'
$rows = @()

for ($iteration = 1; $iteration -le $Runs; $iteration++) {
    if (Get-Process zhifan-desktop -ErrorAction SilentlyContinue) { throw 'Another Zhifan instance is running.' }
    $data = Join-Path $session "data-$iteration"
    if ($FixtureDirectory) {
        Copy-Item -LiteralPath (Get-Item -LiteralPath $FixtureDirectory).FullName -Destination $data -Recurse
    } else {
        New-Item -ItemType Directory -Path $data | Out-Null
    }
    $psi = [Diagnostics.ProcessStartInfo]::new($exe.FullName)
    $psi.WorkingDirectory = $exe.DirectoryName
    foreach ($key in @($psi.Environment.Keys)) {
        if ($key -like 'ZHIFAN_*' -or $key -like 'WEBVIEW2_*') { [void]$psi.Environment.Remove($key) }
    }
    $psi.Environment['USERPROFILE'] = Join-Path $session 'profile'
    $psi.Environment['LOCALAPPDATA'] = $local
    $psi.Environment['APPDATA'] = $roaming
    $psi.Environment['WEBVIEW2_USER_DATA_FOLDER'] = Join-Path $session 'webview'
    $psi.Environment['ZHIFAN_IPC_DATA_DIR'] = $data
    if ($Dataset -eq 'empty') { $psi.Environment['ZHIFAN_ALLOW_EMPTY_DATA'] = '1' }

    $prefix = Read-LogBytes $log
    $launchedAt = [DateTimeOffset]::UtcNow
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $child = [Diagnostics.Process]::Start($psi)
    try {
        $sample = $null
        do {
            if ($child.HasExited) { throw "Desktop exited before readiness with code $($child.ExitCode)." }
            $lines = @(Get-NewLogLines $log $prefix)
            $sample = Read-StartupSample $lines $launchedAt
            if ($sample.HasCore -and $sample.HasSettled) { break }
            Start-Sleep -Milliseconds 100
        } while ($clock.Elapsed.TotalSeconds -lt $TimeoutSeconds)
        if (!$sample -or !$sample.HasCore) { throw "No complete startup trace within $TimeoutSeconds seconds at $log." }
        # A trace with the first two segments but no third one is a failure, not a
        # zero: `frontend.workspace_visible` must never stand in for it.
        if (!$sample.HasSettled) { throw "Startup trace reached backend readiness but no frontend.settled event within $TimeoutSeconds seconds at $log." }
    } finally {
        if (!$child.HasExited -and (!$child.CloseMainWindow() -or !$child.WaitForExit(8000))) {
            $child.Kill($true)
            if (!$child.WaitForExit(5000)) { throw 'The launched desktop process did not exit.' }
        }
        $child.Dispose()
    }
    $row = [pscustomobject]@{
        package_sha256 = $sha256
        source_git_sha = $SourceGitSha.ToLowerInvariant()
        timestamp = $launchedAt.ToString('o')
        mode = $Mode
        dataset = $Dataset
        iteration = $iteration
        window_visible_ms = $sample.WindowVisibleMs
        backend_ready_ms = $sample.BackendReadyMs
        process_to_ready_ms = $sample.ProcessToReadyMs
        settled_ms = $sample.SettledMs
        backend_to_settled_ms = $sample.BackendToSettledMs
        window_to_settled_ms = $sample.WindowToSettledMs
        settled_ok = $sample.SettledOk
        settled_requests = $sample.SettledRequests
    }
    $row | Export-Csv -LiteralPath $report -Delimiter "`t" -NoTypeInformation -UseQuotes AsNeeded -Append
    $rows += $row
    $row
}
Show-SegmentSummary -Rows $rows -Path (Join-Path $session 'startup-summary.tsv')
"report=$report"
