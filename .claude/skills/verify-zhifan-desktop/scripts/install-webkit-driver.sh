#!/usr/bin/env bash
# Fetch WebKitWebDriver without root, into this repo's toolchain cache.
#
# The desktop verification path needs the WebKitGTK WebDriver server that matches
# the installed libwebkit2gtk. Ubuntu ships it in `webkitgtk-webdriver`, which
# normally needs apt + root. `apt-get download` + `dpkg -x` needs neither, so an
# agent on a machine it does not administer can still get the driver.
#
# Not a silent installer: it prints what it did and exits non-zero with an
# explanation when the distro cannot provide the package.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
CACHE_DIR="$REPO_ROOT/.logs/verify-desktop/toolchain"
DRIVER="$CACHE_DIR/usr/bin/WebKitWebDriver"

if [ -x "$DRIVER" ] && "$DRIVER" --help >/dev/null 2>&1; then
  echo "PASS WebKitWebDriver already available: $DRIVER"
  exit 0
fi

if command -v WebKitWebDriver >/dev/null 2>&1; then
  echo "PASS WebKitWebDriver on PATH: $(command -v WebKitWebDriver)"
  exit 0
fi

if ! command -v apt-get >/dev/null 2>&1 || ! command -v dpkg-deb >/dev/null 2>&1; then
  echo "BLOCKED this helper only knows apt-get + dpkg-deb (Debian/Ubuntu)." >&2
  echo "        Install the WebKitGTK WebDriver for your distro, or set WEBKIT_WEBDRIVER." >&2
  exit 3
fi

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

# Match the driver to the installed WebKitGTK: a mismatched pair fails at session
# creation with a protocol error that reads like an app bug.
LIB_VERSION="$(dpkg-query -W -f='${Version}' libwebkit2gtk-4.1-0 2>/dev/null || true)"
cd "$WORK_DIR"
if [ -n "$LIB_VERSION" ] && apt-get download "webkitgtk-webdriver=$LIB_VERSION" 2>/dev/null; then
  echo "using webkitgtk-webdriver=$LIB_VERSION (installed libwebkit2gtk version)"
elif apt-get download webkitgtk-webdriver 2>/dev/null; then
  echo "using the distro's current webkitgtk-webdriver (no exact match for libwebkit2gtk-4.1-0=$LIB_VERSION)"
else
  echo "BLOCKED apt-get download webkitgtk-webdriver failed; the package index may be unavailable offline." >&2
  exit 3
fi

DEB="$(ls -1 webkitgtk-webdriver_*.deb | head -1)"
mkdir -p "$CACHE_DIR"
dpkg-deb -x "$DEB" "$CACHE_DIR"

if [ ! -x "$DRIVER" ]; then
  echo "BLOCKED extracted package has no usr/bin/WebKitWebDriver: $DEB" >&2
  exit 3
fi
if ! "$DRIVER" --help >/dev/null 2>&1; then
  echo "BLOCKED $DRIVER cannot run on this host (missing shared libraries?)" >&2
  exit 3
fi

echo "PASS installed WebKitWebDriver: $DRIVER (from $DEB)"
