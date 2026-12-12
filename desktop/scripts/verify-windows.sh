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

# Split the journey names from the driver switches: a bare word is a journey, a
# `-Switch` belongs to the driver.
journeys=""
journey_count=0
rest=""
for arg in "$@"; do
  case "$arg" in
    -*) rest="$rest $arg" ;;
    *)
      journey_count=$((journey_count + 1))
      if [ -z "$journeys" ]; then
        journeys="$arg"
      else
        journeys="$journeys,$arg"
      fi
      ;;
  esac
done

if [ "$journey_count" -ge 2 ]; then
  case " $journeys " in
    *" all,"* | *",all "*)
      echo "verify-windows: 'all' already means every journey; do not list it with others" >&2
      exit 2
      ;;
  esac
  # `-File` hands PowerShell a literal argv: `-Journey business,acceptance` arrives
  # as one string and ValidateSet rejects it, while `-Journey a -Journey b` is
  # "parameter specified more than once". `-Command` parses the comma into the
  # string array the parameter takes, and one invocation keeps every journey on
  # one stage, one data root and one app.
  set -- -NoProfile -ExecutionPolicy Bypass -Command "& '$script_win' -Journey $journeys $rest"
else
  set -- -NoProfile -ExecutionPolicy Bypass -File "$script_win"
  if [ -n "$journeys" ]; then
    set -- "$@" -Journey "$journeys"
  fi
  # shellcheck disable=SC2086
  set -- "$@" $rest
fi

if [ "${VERIFY_WINDOWS_DRYRUN:-}" = "1" ]; then
  for arg in "$@"; do printf '%s\n' "$arg"; done
  exit 0
fi

# shellcheck disable=SC2086
exec "$pwsh" "$@"
