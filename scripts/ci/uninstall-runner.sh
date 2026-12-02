#!/usr/bin/env bash
# Remove one self-hosted runner installed by install-runner.sh.
#
# The removal token is read from stdin, exactly like the registration token:
#
#   gh api -X POST repos/OWNER/REPO/actions/runners/remove-token --jq .token |
#     sudo bash scripts/ci/uninstall-runner.sh --repo OWNER/REPO
#
# The service is stopped before the runner deregisters so no job is interrupted
# in the middle of a partially removed registration. Files, the tool cache and
# the service user survive unless --purge is given, which keeps a failed
# deregistration retryable.
set -euo pipefail

REPO=""
RUNNER_USER="ghrunner"
INSTALL_DIR="/opt/actions-runner"
PURGE=0
TOKEN=""

usage() {
  cat >&2 <<'EOF'
USAGE: uninstall-runner.sh --repo <owner/name> [options] < removal-token

  --repo <owner/name>   repository the runner is registered against (required)
  --user <name>         service user, default: ghrunner
  --dir <path>          install tree, default: /opt/actions-runner
  --purge               also delete the install tree, logs and the service user
  -h, --help            this text
EOF
}

log() { printf '[uninstall-runner] %s\n' "$*"; }
die() { printf '[uninstall-runner] ERROR: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --repo) [ $# -ge 2 ] || die "--repo needs a value"; REPO="$2"; shift 2 ;;
    --user) [ $# -ge 2 ] || die "--user needs a value"; RUNNER_USER="$2"; shift 2 ;;
    --dir) [ $# -ge 2 ] || die "--dir needs a value"; INSTALL_DIR="$2"; shift 2 ;;
    --purge) PURGE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage; die "unknown argument: $1" ;;
  esac
done

[ -n "$REPO" ] || { usage; die "--repo is required"; }
[[ "$REPO" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || die "--repo must look like owner/name"
[ "$(id -u)" -eq 0 ] || die "run this as root"
[ -x "$INSTALL_DIR/config.sh" ] || die "no runner install tree at $INSTALL_DIR"

unit_file="$INSTALL_DIR/.service"
if [ -f "$unit_file" ]; then
  unit_name=$(cat "$unit_file")
  log "stopping $unit_name"
  systemctl stop "$unit_name" || true
  systemctl disable "$unit_name" || true
fi

if [ -f "$INSTALL_DIR/.runner" ]; then
  [ -t 0 ] && die "no removal token on stdin"
  TOKEN=$(head -n1)
  [ -n "$TOKEN" ] || die "no removal token on stdin"
  log "deregistering from $REPO"
  ( cd "$INSTALL_DIR" && runuser -u "$RUNNER_USER" -- ./config.sh remove --token "$TOKEN" ) \
    || die "deregistration failed; the runner may still be listed in the repository"
  TOKEN=""
else
  log "no .runner file: already deregistered locally"
fi

if [ -f "$unit_file" ]; then
  ( cd "$INSTALL_DIR" && ./svc.sh uninstall ) || log "svc.sh uninstall failed; remove the unit by hand"
fi

systemctl disable --now gh-runner-workspace-cleanup.timer 2>/dev/null || true
rm -f /etc/systemd/system/gh-runner-workspace-cleanup.service \
      /etc/systemd/system/gh-runner-workspace-cleanup.timer \
      /usr/local/libexec/zhifan-cleanup-workspaces
systemctl daemon-reload

if [ "$PURGE" -eq 1 ]; then
  log "purging $INSTALL_DIR and user $RUNNER_USER"
  rm -rf "$INSTALL_DIR"
  if id -u "$RUNNER_USER" >/dev/null 2>&1; then
    userdel --remove "$RUNNER_USER" 2>/dev/null || userdel "$RUNNER_USER" || log "userdel failed; remove by hand"
  fi
else
  log "kept $INSTALL_DIR and user $RUNNER_USER; rerun with --purge to delete them"
fi

log "done"
