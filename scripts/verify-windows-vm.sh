#!/usr/bin/env bash
# Unified Windows VM acceptance entry for Omarchy hosts.
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 scripts/windows_vm_verify.py "$@"
