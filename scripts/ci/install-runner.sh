#!/usr/bin/env bash
# Install one GitHub Actions self-hosted runner for a single repository.
#
# The registration token is read from stdin so it never reaches the shell history
# or a log file. Registration tokens expire after one hour and register at most
# one runner:
#
#   gh api -X POST repos/OWNER/REPO/actions/runners/registration-token --jq .token |
#     sudo bash scripts/ci/install-runner.sh --repo OWNER/REPO --labels zhifan-ci-standard
#
# Re-running is safe. An existing unprivileged user, install tree and systemd unit
# are reused, and a re-registration uses `config.sh --replace`, so the runner name
# is replaced instead of duplicated. `--force` is the only way to reconfigure an
# already registered runner.
#
# The runner user never gets sudo. Provision system build dependencies on the
# host before routing jobs to this runner. See docs/CI_SELF_HOSTED_RUNNERS.md.
set -euo pipefail

RUNNER_VERSION="2.338.2"
# Published in the actions/runner release notes; verified before extraction.
SHA256_X86_64="baebf204307bac6193480852732f0aba2ae97b6c5597c244f4d5558390147c40"
SHA256_AARCH64="670adb2f268fe21dcbb58b3db0e0aa9d5b3bddfe2c651481336e561ff86de945"

REPO=""
RUNNER_NAME="$(hostname -s)"
LABELS="zhifan-ci-standard"
RUNNER_USER="ghrunner"
INSTALL_DIR="/opt/actions-runner"
TOKEN=""
FORCE=0
CLEANUP_TIMER=1
PURGE_ACTIONS_CACHE=0
LOCAL_TARBALL=""
DISABLE_UPDATE=0
CLEANUP_SERVICE="/etc/systemd/system/gh-runner-workspace-cleanup.service"
CLEANUP_TIMER_UNIT="/etc/systemd/system/gh-runner-workspace-cleanup.timer"
CLEANUP_PROGRAM="/usr/local/libexec/zhifan-cleanup-workspaces"

usage() {
  cat >&2 <<'EOF'
USAGE: install-runner.sh --repo <owner/name> [options] < registration-token

  --repo <owner/name>     repository to register against (required)
  --name <name>           runner name, default: this hostname
  --labels <a,b>          extra labels, default: zhifan-ci-standard
  --user <name>           unprivileged service user, default: ghrunner
  --dir <path>            install tree, default: /opt/actions-runner
  --version <x.y.z>       runner release, default: 2.338.2
  --tarball <path>        install from a local tarball instead of downloading
                          (for hosts that cannot reach the GitHub release CDN)
  --disable-update        do not let the runner self-update; update by hand
  --force                 reconfigure even when already registered
  --no-cleanup-timer      do not install the workspace cleanup timer
  --purge-actions-cache   cleanup timer also drops _work/_actions
  -h, --help              this text
EOF
}

log() { printf '[install-runner] %s\n' "$*"; }
die() { printf '[install-runner] ERROR: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --repo) [ $# -ge 2 ] || die "--repo needs a value"; REPO="$2"; shift 2 ;;
    --name) [ $# -ge 2 ] || die "--name needs a value"; RUNNER_NAME="$2"; shift 2 ;;
    --labels) [ $# -ge 2 ] || die "--labels needs a value"; LABELS="$2"; shift 2 ;;
    --user) [ $# -ge 2 ] || die "--user needs a value"; RUNNER_USER="$2"; shift 2 ;;
    --dir) [ $# -ge 2 ] || die "--dir needs a value"; INSTALL_DIR="$2"; shift 2 ;;
    --version) [ $# -ge 2 ] || die "--version needs a value"; RUNNER_VERSION="$2"; shift 2 ;;
    --tarball) [ $# -ge 2 ] || die "--tarball needs a value"; LOCAL_TARBALL="$2"; shift 2 ;;
    --disable-update) DISABLE_UPDATE=1; shift ;;
    --force) FORCE=1; shift ;;
    --no-cleanup-timer) CLEANUP_TIMER=0; shift ;;
    --purge-actions-cache) PURGE_ACTIONS_CACHE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage; die "unknown argument: $1" ;;
  esac
done

[ -n "$REPO" ] || { usage; die "--repo is required"; }
[[ "$REPO" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || die "--repo must look like owner/name"
[[ "$RUNNER_NAME" =~ ^[A-Za-z0-9._-]+$ ]] || die "--name contains unsupported characters"
[[ "$LABELS" =~ ^[A-Za-z0-9._,-]+$ ]] || die "--labels contains unsupported characters"
[[ "$RUNNER_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] || die "--user must be a plain local account name"
[[ "$RUNNER_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "--version must look like x.y.z"

[ "$(id -u)" -eq 0 ] || die "run this as root; it creates a service user and a systemd unit"
[ -d /run/systemd/system ] || die "systemd is not running on this host"

case "$(uname -m)" in
  x86_64) ARCH_TAG="x64"; RUNNER_ARCH_LABEL="X64"; EXPECTED_SHA="$SHA256_X86_64" ;;
  aarch64|arm64) ARCH_TAG="arm64"; RUNNER_ARCH_LABEL="ARM64"; EXPECTED_SHA="$SHA256_AARCH64" ;;
  *) die "unsupported architecture: $(uname -m)" ;;
esac

[ "$RUNNER_VERSION" = "2.338.2" ] \
  || die "no pinned checksum for $RUNNER_VERSION; add it to this script first"

# --- preflight: read-only facts, printed so the caller can size the host ------

mem_kb=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)
swap_kb=$(awk '/^SwapTotal:/ {print $2}' /proc/meminfo)
disk_kb=$(df -Pk "$(dirname "$INSTALL_DIR")" | awk 'NR==2 {print $4}')
log "host=$(hostname -s) arch=$(uname -m) cpus=$(nproc) mem=${mem_kb}kB swap=${swap_kb}kB free_disk=${disk_kb}kB"
[ "$disk_kb" -ge 5242880 ] || die "less than 5 GiB free on $(dirname "$INSTALL_DIR"); a frontend job will not fit"
[ "$mem_kb" -ge 1572864 ] || log "WARNING: under 1.5 GiB RAM; only light labels are safe on this host"

# --- service user ------------------------------------------------------------

if id -u "$RUNNER_USER" >/dev/null 2>&1; then
  log "user $RUNNER_USER already exists"
else
  useradd --create-home --shell /bin/bash --comment "GitHub Actions runner" "$RUNNER_USER"
  log "created user $RUNNER_USER"
fi
[ "$(id -u "$RUNNER_USER")" -ne 0 ] || die "the runner user must not be root"
if id -nG "$RUNNER_USER" | tr ' ' '\n' | grep -qxE 'sudo|wheel|docker|adm'; then
  die "$RUNNER_USER belongs to a privileged group (sudo/wheel/docker/adm); remove it first"
fi
if sudo -n -l -U "$RUNNER_USER" 2>/dev/null | grep -q 'may run'; then
  die "$RUNNER_USER has sudoers rights outside group membership; remove that rule first"
fi

# --- install tree, verified download ----------------------------------------

install -d -m 0755 "$INSTALL_DIR"
stamp="$INSTALL_DIR/.zhifan-runner-version"
if [ -f "$stamp" ] && [ "$(cat "$stamp")" = "$RUNNER_VERSION" ] && [ -x "$INSTALL_DIR/config.sh" ]; then
  log "runner $RUNNER_VERSION already unpacked in $INSTALL_DIR"
else
  tarball="actions-runner-linux-${ARCH_TAG}-${RUNNER_VERSION}.tar.gz"
  url="https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/${tarball}"
  stage=$(mktemp -d)
  trap 'rm -rf "$stage"' EXIT
  if [ -n "$LOCAL_TARBALL" ]; then
    [ -f "$LOCAL_TARBALL" ] || die "--tarball file not found: $LOCAL_TARBALL"
    log "using local tarball $LOCAL_TARBALL"
    cp "$LOCAL_TARBALL" "$stage/$tarball"
  else
    log "downloading $url"
    curl -fsSL --retry 5 --retry-delay 3 --connect-timeout 20 -o "$stage/$tarball" "$url" \
      || die "download failed: $url (use --tarball to install from a local file)"
  fi
  echo "${EXPECTED_SHA}  $stage/$tarball" | sha256sum -c - >/dev/null \
    || die "checksum mismatch for $tarball; refusing to install"
  log "checksum verified"
  tar -xzf "$stage/$tarball" -C "$INSTALL_DIR" || die "extraction failed"
  printf '%s\n' "$RUNNER_VERSION" > "$stamp"
  rm -rf "$stage"
  trap - EXIT
fi
chown -R "$RUNNER_USER:$RUNNER_USER" "$INSTALL_DIR"

# --- registration ------------------------------------------------------------

if [ -f "$INSTALL_DIR/.runner" ] && [ "$FORCE" -eq 0 ]; then
  log "already registered; leaving configuration alone (--force to re-register)"
else
  [ -t 0 ] && die "no registration token on stdin"
  TOKEN=$(head -n1)
  [ -n "$TOKEN" ] || die "no registration token on stdin"
  [ ${#TOKEN} -gt 20 ] || die "registration token looks too short"
  log "registering $RUNNER_NAME for $REPO with labels $LABELS"
  # config.sh only accepts the token as an argument. The process is short lived
  # and the token is single use, but it is visible in `ps` for its duration.
  runuser -u "$RUNNER_USER" -- "$INSTALL_DIR/config.sh" \
    --unattended --replace \
    --url "https://github.com/$REPO" \
    --token "$TOKEN" \
    --name "$RUNNER_NAME" \
    --labels "$LABELS" \
    --work "_work" \
    $([ "$DISABLE_UPDATE" -eq 1 ] && echo --disableupdate)
  TOKEN=""
fi

if [ -f "$INSTALL_DIR/.credentials" ]; then
  cred_mode=$(stat -c '%a' "$INSTALL_DIR/.credentials")
  if [ "$cred_mode" != "600" ]; then
    log "tightening .credentials from $cred_mode to 600"
    chmod 600 "$INSTALL_DIR/.credentials"
  fi
else
  log "WARNING: no .credentials file; the runner did not register cleanly"
fi

# --- systemd service ---------------------------------------------------------

unit_file="$INSTALL_DIR/.service"
if [ -f "$unit_file" ]; then
  log "systemd unit already installed: $(cat "$unit_file")"
else
  ( cd "$INSTALL_DIR" && ./svc.sh install "$RUNNER_USER" ) || die "svc.sh install failed"
fi
unit_name=$(cat "$unit_file")
systemctl enable "$unit_name" >/dev/null
if systemctl is-active --quiet "$unit_name"; then
  log "service $unit_name already active"
else
  ( cd "$INSTALL_DIR" && ./svc.sh start ) || die "svc.sh start failed"
fi

# --- workspace cleanup timer -------------------------------------------------

if [ "$CLEANUP_TIMER" -eq 1 ]; then
  purge_flag=""
  [ "$PURGE_ACTIONS_CACHE" -eq 1 ] && purge_flag="--purge-actions-cache"
  source_script="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)/cleanup-workspaces.sh"
  [ -f "$source_script" ] || die "cleanup-workspaces.sh is missing next to this script"
  install -D -o root -g root -m 0755 -- "$source_script" "$CLEANUP_PROGRAM"
  {
    printf '[Unit]\nDescription=Remove stale GitHub Actions runner workspaces\n\n'
    printf '[Service]\nType=oneshot\nUser=%s\nNoNewPrivileges=yes\n' "$RUNNER_USER"
    printf 'ExecStart=%s --work-dir "%s/_work" --user %s --unit %s --prune-pip-cache %s\n' \
      "$CLEANUP_PROGRAM" "$INSTALL_DIR" "$RUNNER_USER" "$unit_name" "$purge_flag"
  } > "$CLEANUP_SERVICE"
  cat > "$CLEANUP_TIMER_UNIT" <<'EOF'
[Unit]
Description=Daily GitHub Actions runner workspace cleanup

[Timer]
OnBootSec=30min
OnUnitActiveSec=24h
Persistent=true

[Install]
WantedBy=timers.target
EOF
  systemctl daemon-reload
  systemctl enable --now gh-runner-workspace-cleanup.timer >/dev/null
  log "workspace cleanup timer installed"
fi

# --- report ------------------------------------------------------------------

systemctl is-active --quiet "$unit_name" || die "service $unit_name is not active"
log "done: unit=$unit_name user=$RUNNER_USER dir=$INSTALL_DIR labels=self-hosted,Linux,$RUNNER_ARCH_LABEL,$LABELS"
log "verify: gh api repos/$REPO/actions/runners --jq '.runners[] | \"\\(.name) \\(.status) \\(.labels|map(.name)|join(\",\"))\"'"
