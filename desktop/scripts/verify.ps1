#Requires -Version 7
<#
.SYNOPSIS
Runs every gate this surface owns, in order, and prints what each one answered.

.DESCRIPTION
One command for "is the desktop host still good". It runs, from the repository:

  1. `go tool mygo generate` twice, and fails when the second run changes the
     checked-in client: the generator is the only authority over `mygo.ts`;
  2. `npx tsc -b` in `frontend/`;
  3. `npm run build` in `frontend/` (the release frontend, and the type check of
     the build itself);
  4. `npx vitest run src/lib/desktop-client` (the command-name → binding →
     failure table, including the protocol codes);
  5. `desktop/scripts/smoke-windows.ps1 -Mode dev` (real WebView2 window on the
     Vite dev server, HMR probe, automation attached);
  6. `desktop/scripts/smoke-windows.ps1 -Mode release` (the built frontend, and
     the assertion that the shipped build has no automation plugin).

Steps 1-4 run in WSL, where Go and Node live. Steps 5-6 are this same file's
sibling and open real Windows windows, so they need WebView2 (every current
Windows 10/11 has it).

Nothing here is a release build: no packaging, no `mygo build`.

.PARAMETER Mode
`both` (default) runs both smoke modes; `dev` or `release` runs one.

.PARAMETER SkipSmoke
Runs only steps 1-4: the cheap gates, without a window.

.PARAMETER ReuseBuild
Hands `-ReuseBuild` to the smoke script, which then reuses `desktop/build`
instead of compiling. Two smoke runs at once need it.

.EXAMPLE
pwsh.exe -File desktop/scripts/verify.ps1

.EXAMPLE
pwsh.exe -File desktop/scripts/verify.ps1 -Mode dev -SkipSmoke
#>
[CmdletBinding()]
param(
  [ValidateSet('both', 'dev', 'release')]
  [string]$Mode = 'both',
  [switch]$SkipSmoke,
  [switch]$ReuseBuild
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$env:WSL_UTF8 = '1'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new()

$scriptDir = $PSScriptRoot
$unc = [regex]::Match($scriptDir, '^\\\\wsl(?:\.localhost|\$)\\(?<distro>[^\\]+)(?<rest>\\.*)$')
if (-not $unc.Success) {
  throw "run this from WSL side of the repository (pwsh.exe -File <repo>/desktop/scripts/verify.ps1): $scriptDir is not a WSL path"
}
$distro = $unc.Groups['distro'].Value
$wslScripts = $unc.Groups['rest'].Value.Replace('\', '/')
$wslDesktop = $wslScripts -replace '/scripts$', ''
$wslRepo = $wslDesktop -replace '/desktop$', ''

function Invoke-Wsl {
  param([Parameter(Mandatory)][string]$Script)
  # base64: the script holds quotes, pipes and parentheses, and wsl.exe would
  # lose them on the way.
  $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Script))
  $out = & wsl.exe -d $distro -- bash -c "echo $encoded | base64 -d | bash" 2>&1 | Out-String
  return @{ exit = $LASTEXITCODE; out = $out.Trim() }
}

$results = [System.Collections.Generic.List[string]]::new()
$failed = [System.Collections.Generic.List[string]]::new()

function Report([string]$name, [int]$exit, [string]$out) {
  $state = if ($exit -eq 0) { 'pass' } else { 'FAIL' }
  if ($exit -ne 0) { $failed.Add($name) }
  $results.Add(('{0,-34} {1}' -f $name, $state))
  if ($out -ne '') {
    $lines = @($out -split "`n")
    $show = if ($exit -eq 0) { $lines | Select-Object -Last 4 } else { $lines | Select-Object -Last 15 }
    foreach ($line in $show) { $results.Add('    ' + $line.TrimEnd()) }
  }
}

# A non-login shell has no `go` or `node`; the toolchains live in ~/.local/bin.
$path = 'export PATH="$HOME/.local/bin:$PATH"'

"verify: bindings, types, build and the client's tests in $wslRepo"

# 1. The generator is the only authority: a second run must change nothing.
$gen = Invoke-Wsl "$path; cd '$wslDesktop' && go tool mygo generate && go tool mygo generate"
Report 'mygo generate x2 (no drift)' $gen.exit $gen.out
# What must be stable is the file relative to the generator: read its checksum,
# generate again, read it again. A diff against HEAD is expected while the change
# is uncommitted and says nothing about the generator.
$genAgain = Invoke-Wsl "$path; cd '$wslDesktop' && sha256sum ../frontend/src/lib/desktop-client/mygo.ts && go tool mygo generate >/dev/null 2>&1 && sha256sum ../frontend/src/lib/desktop-client/mygo.ts"
$sums = @($genAgain.out -split "`n" | ForEach-Object { ($_ -split '\s+')[0] } | Where-Object { $_ -ne '' })
$stable = $sums.Count -eq 2 -and $sums[0] -eq $sums[1]
Report 'mygo.ts stable across generate' ([int](-not $stable)) ($sums -join ' ')

# 2. Types.
$tsc = Invoke-Wsl "$path; cd '$wslRepo/frontend' && npx tsc -b"
Report 'npx tsc -b' $tsc.exit $tsc.out

# 3. The frontend the release host serves.
$build = Invoke-Wsl "$path; cd '$wslRepo/frontend' && npm run build"
Report 'npm run build' $build.exit $build.out

# 4. The command-name → binding → failure table.
$tests = Invoke-Wsl "$path; cd '$wslRepo/frontend' && npx vitest run src/lib/desktop-client"
Report 'vitest desktop-client' $tests.exit $tests.out

# 5./6. The real window.
if ($SkipSmoke) {
  $results.Add('{0,-34} {1}' -f 'smoke windows', 'skipped (-SkipSmoke)')
} else {
  $modes = if ($Mode -eq 'both') { @('dev', 'release') } else { @($Mode) }
  foreach ($m in $modes) {
    "verify: smoke-windows.ps1 -Mode $m"
    $smokeArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $scriptDir 'smoke-windows.ps1'), '-Mode', $m)
    if ($ReuseBuild) { $smokeArgs += '-ReuseBuild' }
    $out = & (Join-Path $PSHOME 'pwsh.exe') @smokeArgs 2>&1 | Out-String
    $facts = @($out -split "`n" | Where-Object { $_ -match '^(host_exit|window_visible_ms|hmr|bindings|release_automation|release_host_exit)\s' })
    Report "smoke windows ($m)" $LASTEXITCODE (($facts + @("exit=$LASTEXITCODE")) -join "`n")
  }
}

""
"verify: results"
$results
""
if ($failed.Count -gt 0) {
  "verify: FAILED ($($failed -join ', '))"
  exit 1
}
"verify: all gates pass"
