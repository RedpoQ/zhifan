# One-time bootstrap for the Windows VM verification launcher.
# Run once in an interactive Windows session (no administrator rights needed).
param(
  [string]$SourceDir = '\\host.lan\Data\zhifan-verify\bootstrap',
  [string]$InstallRoot = 'C:\zf\verify'
)

$ErrorActionPreference = 'Stop'
$logPath = Join-Path $SourceDir 'bootstrap.log'
try {
if (-not (Test-Path (Join-Path $SourceDir 'launcher.ps1')) -or -not (Test-Path (Join-Path $SourceDir 'verify-windows-vm-journey.ps1'))) {
  $fallback = '\\172.30.0.1\Data\zhifan-verify\bootstrap'
  if ((Test-Path (Join-Path $fallback 'launcher.ps1')) -and (Test-Path (Join-Path $fallback 'verify-windows-vm-journey.ps1'))) { $SourceDir = $fallback; $logPath = Join-Path $SourceDir 'bootstrap.log' }
}
New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
Copy-Item -Path (Join-Path $SourceDir 'launcher.ps1') -Destination (Join-Path $InstallRoot 'launcher.ps1') -Force
Copy-Item -Path (Join-Path $SourceDir 'verify-windows-vm-journey.ps1') -Destination (Join-Path $InstallRoot 'verify-windows-vm-journey.ps1') -Force

$startup = [Environment]::GetFolderPath('Startup')
$shortcut = Join-Path $startup 'Zhifan Verify Launcher.lnk'
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($shortcut)
$link.TargetPath = 'powershell.exe'
$link.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "C:\zf\verify\launcher.ps1"'
$link.WorkingDirectory = $InstallRoot
$link.WindowStyle = 7
$link.Save()

Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine -match 'C:\\zf\\verify\\launcher\.ps1' } | ForEach-Object {
  try { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } catch { $null = $_ }
}
Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', 'C:\zf\verify\launcher.ps1') -WindowStyle Hidden
Add-Content -Path $logPath -Value ("installed " + (Get-Date -Format o)) -Encoding UTF8
Write-Output ("launcher installed at " + $InstallRoot + "; startup shortcut " + $shortcut)
} catch {
  try { Add-Content -Path $logPath -Value ("ERROR " + $_.Exception.Message + " " + $_.ScriptStackTrace) -Encoding UTF8 } catch { $null = $_ }
  throw
}
