#Requires -Version 7
<#
.SYNOPSIS
Runs the official dev loop of the desktop host: `go tool mygo dev`.

.DESCRIPTION
One command, and nothing here rebuilds or restarts anything itself: `go tool
mygo dev` owns that loop (docs/../cli.md "mygo dev"). It writes the TypeScript
client, runs `devCommand` from `desktop/mygo.json` (Vite), waits for `devUrl`,
builds the development app and launches it. A change to the Go code, `mygo.json`
or the icon rebuilds and relaunches it; frontend changes are the Vite dev
server's to handle, so the page updates without a reload.

Measured on this machine (Windows amd64 app, Vite in WSL), upper bounds:

    frontend change -> page shows it     110-129 ms   (same page, no reload)
    Go change       -> window back       2.9-3.1 s     (rebuild 1.9-2.0 s + page ready 0.7 s)

The Go toolchain lives in WSL, so this runs the loop there and passes your
terminal through: `r` rebuilds, `c` clears, `q` quits, as the CLI documents.

.PARAMETER SkipDevServer
Do not start `devCommand` (passed as `-skip-dev-command`), for when a Vite dev
server already answers on `devUrl`.

.PARAMETER Background
Start the app, and again after each rebuild, without taking the focus from the
editor (passed as `-background`).

.PARAMETER Lang
Run the app in a language, such as `zh-Hant`, without keeping it (passed as
`-lang`).

.EXAMPLE
pwsh.exe -File desktop/scripts/dev.ps1

.EXAMPLE
pwsh.exe -File desktop/scripts/dev.ps1 -SkipDevServer
#>
[CmdletBinding()]
param(
  [switch]$SkipDevServer,
  [switch]$Background,
  [string]$Lang = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$env:WSL_UTF8 = '1'

# The repository lives in WSL; this PowerShell may run on either side of the
# boundary, so the script dir is mapped back to a WSL path.
$scriptDir = $PSScriptRoot
$unc = [regex]::Match($scriptDir, '^\\\\wsl(?:\.localhost|\$)\\(?<distro>[^\\]+)(?<rest>\\.*)$')
if ($unc.Success) {
  $distro = $unc.Groups['distro'].Value
  $wslDesktop = $unc.Groups['rest'].Value.Replace('\', '/') -replace '/scripts$', ''
} elseif ($scriptDir.StartsWith('/')) {
  $distro = ''
  $wslDesktop = $scriptDir -replace '/scripts$', ''
} else {
  throw "cannot map ${scriptDir} to a WSL path; run this from the repository (pwsh.exe -File <repo>/desktop/scripts/dev.ps1)"
}

$flags = @('tool', 'mygo', 'dev')
if ($SkipDevServer) { $flags += '-skip-dev-command' }
if ($Background) { $flags += '-background' }
if ($Lang -ne '') { $flags += @('-lang', $Lang) }

# A login shell is what finds `go`: the toolchain lives in ~/.local/bin, which
# the profile puts on PATH.
# The dev loop is the one place the host must not treat itself as a packaged
# build: it waits for Vite instead of serving the embedded frontend, and it does
# not autostart a backend the dev script already hosts.
$line = "cd '$wslDesktop' && export ZHIFAN_HOST_MODE=dev && exec go $($flags -join ' ')"
"dev: go $($flags -join ' ') in $wslDesktop"
# stdin stays attached: the CLI reads r/c/q/h from the terminal.
if ($distro -eq '') {
  & bash -lc $line
} else {
  & wsl.exe -d $distro -- bash -lc $line
}
exit $LASTEXITCODE
