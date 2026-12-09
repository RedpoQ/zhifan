#!/bin/sh
# Run the Windows smoke check from WSL.
#
# The Go module and the frontend live in WSL; the window has to be a Windows
# WebView2 window. This wrapper finds PowerShell 7 on the Windows side and hands
# it the path of the script in the WSL file system, which the script maps back.
#
#   desktop/scripts/smoke-windows.sh            # dev mode
#   desktop/scripts/smoke-windows.sh release    # serve frontend/dist
set -eu

mode="${1:-dev}"
here="$(cd "$(dirname "$0")" && pwd)"

pwsh=""
for candidate in "$HOME/.local/bin/pwsh.exe" "/mnt/c/Program Files/PowerShell/7/pwsh.exe"; do
  if [ -x "$candidate" ]; then
    pwsh="$candidate"
    break
  fi
done
if [ -z "$pwsh" ]; then
  echo "smoke-windows: PowerShell 7 not found (install it, or set PWSH)" >&2
  exit 1
fi

# The Windows build of PowerShell needs a Windows path; \\wsl.localhost reaches
# the WSL file system from there.
if command -v wslpath >/dev/null 2>&1; then
  script_win="$(wslpath -w "$here/smoke-windows.ps1")"
else
  script_win="$here/smoke-windows.ps1"
fi

# -ExecutionPolicy Bypass: the script lives on a \\wsl.localhost share, and the
# machine policy refuses unsigned scripts from there.
exec "$pwsh" -NoProfile -ExecutionPolicy Bypass -File "$script_win" -Mode "$mode"
