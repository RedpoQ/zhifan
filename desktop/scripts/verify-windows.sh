#!/bin/sh
# Run the Windows desktop verification driver from WSL.
#
# The Go module and the frontend live in WSL; the window has to be a Windows
# WebView2 window driven by the Windows build of `mygo-automation`. This wrapper
# finds PowerShell on the Windows side and hands it this script's Windows path.
#
#   desktop/scripts/verify-windows.sh                       # every journey
#   desktop/scripts/verify-windows.sh shell business        # named journeys, one stage
#   desktop/scripts/verify-windows.sh acceptance            # #660 paths only
#   desktop/scripts/verify-windows.sh all -ReuseBuild       # reuse the exes
#
# On a native Linux Omarchy host there is no pwsh.exe: use the Windows VM entry
# `bash scripts/verify-windows-vm.sh --journey smoke|business` instead.
#
# `VERIFY_WINDOWS_DRYRUN=1` only prints the argv it would hand PowerShell; it
# never starts one. That plan is platform-independent on purpose: the tests that
# pin the argument shape run on the Linux development and CI hosts, which carry
# no PowerShell 7, and a plan those hosts cannot produce is a guard that stops
# running without saying so. A run that actually executes still requires
# PowerShell, and says so by name when it is missing.
set -eu

here="$(cd "$(dirname "$0")" && pwd)"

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

if ! command -v wslpath >/dev/null 2>&1; then
  echo 'BLOCKED: verify-windows.sh is the WSL entry (no wslpath on this host); use bash scripts/verify-windows-vm.sh --journey smoke|business on native Linux' >&2
  exit 3
fi

pwsh=""
if [ -n "${PWSH:-}" ] && [ -x "${PWSH}" ]; then
  pwsh="${PWSH}"
else
  for candidate in "$HOME/.local/bin/pwsh.exe" "/mnt/c/Program Files/PowerShell/7/pwsh.exe"; do
    if [ -x "$candidate" ]; then
      pwsh="$candidate"
      break
    fi
  done
fi
if [ -z "$pwsh" ]; then
  echo 'BLOCKED: PowerShell 7 not found in WSL (set PWSH, install pwsh.exe, or use bash scripts/verify-windows-vm.sh --journey smoke|business on native Linux)' >&2
  exit 1
fi

if [ -n "$journeys" ]; then
  exec "$pwsh" -NoProfile -ExecutionPolicy Bypass -File "$script_win" -Journey "$journeys" "$@"
fi

exec "$pwsh" -NoProfile -ExecutionPolicy Bypass -File "$script_win" "$@"
