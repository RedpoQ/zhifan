#!/usr/bin/env bash
# Copy the fixed Windows VM bootstrap files into the host share directory.
# Run this on Linux before the one-time bootstrap command inside Windows.
set -euo pipefail
cd "$(dirname "$0")/.."

share_root="${ZHIFAN_WINDOWS_VM_SHARE:-$HOME/Windows}"
target="$share_root/zhifan-verify"
mkdir -p "$target/bootstrap" "$target/requests" "$target/results" "$target/stages"
cp desktop/scripts/windows-vm/bootstrap.ps1 "$target/bootstrap/bootstrap.ps1"
cp desktop/scripts/windows-vm/launcher.ps1 "$target/bootstrap/launcher.ps1"
cp desktop/scripts/verify-windows-vm-journey.ps1 "$target/bootstrap/verify-windows-vm-journey.ps1"
printf '%s\n' "prepared $target/bootstrap (bootstrap.ps1, launcher.ps1, verify-windows-vm-journey.ps1)"
