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

function Read-StartupSample([string[]]$Lines, [DateTimeOffset]$LaunchedAt) {
    $events = @{}
    foreach ($line in $Lines) {
        if ($line -notmatch '^(\S+) [A-Z]+ (process\.start|setup\.window\.shown|backend\.autostart\.(?:begin|finished))(.*)$') { continue }
        $time = [DateTimeOffset]::Parse($Matches[1], [Globalization.CultureInfo]::InvariantCulture)
        $event = $Matches[2]
        $details = $Matches[3]
        if ($time -lt $LaunchedAt.AddMilliseconds(-1)) { throw 'Diagnostic event predates the launch.' }
        if ($event -eq 'setup.window.shown' -and $details -ne ' ok=true') { continue }
        if ($event -eq 'backend.autostart.finished' -and $details -ne ' ok=true') { throw 'Backend autostart reported a failure.' }
        if ($events.ContainsKey($event)) { throw "Ambiguous diagnostic event: $event" }
        $events[$event] = $time
    }
    if ($events.Count -ne 4) { return }
    $start = $events['process.start']
    $shown = $events['setup.window.shown']
    $begin = $events['backend.autostart.begin']
    $ready = $events['backend.autostart.finished']
    if ($start -gt $shown -or $start -gt $begin -or $begin -gt $ready) { throw 'Diagnostic events are out of order.' }
    [pscustomobject]@{
        WindowVisibleMs = [int]($shown - $start).TotalMilliseconds
        BackendReadyMs = [int]($ready - $begin).TotalMilliseconds
        ProcessToReadyMs = [int]($ready - $start).TotalMilliseconds
    }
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
            if ($sample) { break }
            Start-Sleep -Milliseconds 100
        } while ($clock.Elapsed.TotalSeconds -lt $TimeoutSeconds)
        if (!$sample) { throw "No complete startup trace within $TimeoutSeconds seconds at $log." }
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
    }
    $row | Export-Csv -LiteralPath $report -Delimiter "`t" -NoTypeInformation -UseQuotes AsNeeded -Append
    $row
}
"report=$report"
