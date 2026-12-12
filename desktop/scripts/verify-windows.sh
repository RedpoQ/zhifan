#!/bin/sh
# Run the Windows desktop verification driver from WSL.
#
# The Go module and the frontend live in WSL; the window has to be a Windows
# WebView2 window driven by the Windows build of `mygo-automation`. This wrapper
# finds PowerShell 7 on the Windows side and hands it this script's Windows path,
# which the driver maps back to a WSL path for the build.
#
#   desktop/scripts/verify-windows.sh                       # every journey
#   desktop/scripts/verify-windows.sh shell business        # named journeys, one stage
#   desktop/scripts/verify-windows.sh acceptance            # #660 paths only
#   desktop/scripts/verify-windows.sh all -ReuseBuild       # reuse the exes
#
# Several journeys in one call run inside one driver invocation, so they share a
# stage, a data root and one app process: `business acceptance` imports material
# and then answers questions on the same database. Anything after the journey
# names is passed to the driver unchanged.
set -eu

here="$(cd "$(dirname "$0")" && pwd)"

pwsh=""
for candidate in "$HOME/.local/bin/pwsh.exe" "/mnt/c/Program Files/PowerShell/7/pwsh.exe"; do
  if [ -x "$candidate" ]; then
    pwsh="$candidate"
    break
  fi
done
if [ -z "$pwsh" ]; then
  echo "verify-windows: PowerShell 7 not found (install it, or set PWSH)" >&2
  exit 1
fi

if command -v wslpath >/dev/null 2>&1; then
  script_win="$(wslpath -w "$here/verify-windows.ps1")"
else
  script_win="$here/verify-windows.ps1"
fi

# Journey names come first; the first `-Switch` ends them and everything from
# there on belongs to the driver unchanged (`-RuntimeFrom 'C:\...\runtime'` is a
# switch *and its value*, so guessing mid-list would eat the path as a journey).
journeys=""
while [ $# -gt 0 ]; do
  case "$1" in
    -*) break ;;
    *) journeys="${journeys:+$journeys,}$1"; shift ;;
  esac
done

if [ "${VERIFY_WINDOWS_DRYRUN:-}" = "1" ]; then
  printf '%s\n' -NoProfile -ExecutionPolicy Bypass -File "$script_win"
  if [ -n "$journeys" ]; then printf '%s\n' -Journey "$journeys"; fi
  for arg in "$@"; do printf '%s\n' "$arg"; done
  exit 0
fi

if [ -n "$journeys" ]; then
  exec "$pwsh" -NoProfile -ExecutionPolicy Bypass -File "$script_win" -Journey "$journeys" "$@"
fi

exec "$pwsh" -NoProfile -ExecutionPolicy Bypass -File "$script_win" "$@"
