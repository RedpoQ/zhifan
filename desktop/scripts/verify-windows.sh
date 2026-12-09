#!/bin/sh
# Run the Windows desktop verification driver from WSL.
#
# The Go module and the frontend live in WSL; the window has to be a Windows
# WebView2 window driven by the Windows build of `mygo-automation`. This wrapper
# finds PowerShell 7 on the Windows side and hands it this script's Windows path,
# which the driver maps back to a WSL path for the build.
#
#   desktop/scripts/verify-windows.sh                       # every journey
#   desktop/scripts/verify-windows.sh shell business        # named journeys
#   desktop/scripts/verify-windows.sh acceptance            # #660 paths only
#   desktop/scripts/verify-windows.sh all -ReuseBuild       # reuse the exes
#
# Anything after the journey names is passed to the driver unchanged.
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

# Split the journey names from the driver switches: a bare word is a journey, a
# `-Switch` belongs to the driver. `PowerShell` needs one `-Journey` per run.
journeys=""
rest=""
for arg in "$@"; do
  case "$arg" in
    -*) rest="$rest $arg" ;;
    *)
      if [ -z "$journeys" ]; then
        journeys="$arg"
      else
        journeys="$journeys,$arg"
      fi
      ;;
  esac
done

set -- -NoProfile -ExecutionPolicy Bypass -File "$script_win"
if [ -n "$journeys" ]; then
  # PowerShell parses the unquoted comma as an array literal, which is what the
  # [string[]] parameter takes.
  set -- "$@" -Journey "$journeys"
fi
# shellcheck disable=SC2086
exec "$pwsh" "$@" $rest
