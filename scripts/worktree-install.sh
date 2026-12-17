#!/usr/bin/env bash
# Install dependencies into one worktree using private snapshots of shared caches.
set -euo pipefail

blocked() {
  echo "BLOCKED: $*" >&2
  exit 1
}

[[ $# -le 1 ]] || blocked "usage: bash scripts/worktree-install.sh [worktree]"
root="$(git -C "${1:-.}" rev-parse --show-toplevel)"
# 钩子目录属于仓库共享配置，一次设置覆盖所有 worktree；只在这里装，别处不重复。
git -C "$root" config core.hooksPath .githooks
for dependency_dir in backend/.venv frontend/node_modules; do
  [[ ! -L "$root/$dependency_dir" ]] || blocked "$root/$dependency_dir is a symlink; detach it before installing"
done

uv_bin="$(command -v uv || true)"
[[ -n "$uv_bin" ]] || uv_bin="$HOME/.local/bin/uv"
[[ -x "$uv_bin" ]] || blocked "uv is required"
python_version="$(<"$root/backend/.python-version")"
python_bin="$("$uv_bin" python find --no-python-downloads "$python_version")" \
  || blocked "install Python $python_version before setting up the worktree"
uv_seed="$("$uv_bin" cache dir)"
npm_seed="$(bash "$root/scripts/frontend-node.sh" npm --logs-max=0 config get cache)"

mkdir -p "$root/.logs"
cache="$(mktemp -d "$root/.logs/worktree-install.XXXXXX")"
trap 'rm -rf -- "$cache"' EXIT
mkdir -p "$cache/uv" "$cache/npm"
# Package managers may update their caches even when all packages are cached.
# Reflink where supported and use ordinary copies on other filesystems.
if [[ -d "$uv_seed" ]]; then
  cp -a --reflink=auto -- "$uv_seed/." "$cache/uv/"
fi
if [[ -d "$npm_seed/_cacache" ]]; then
  mkdir -p "$cache/npm/_cacache"
  for entry in content-v2 index-v5; do
    if [[ -d "$npm_seed/_cacache/$entry" ]]; then
      cp -a --reflink=auto -- "$npm_seed/_cacache/$entry" "$cache/npm/_cacache/"
    fi
  done
fi

uv_link_mode="copy"
if [[ "$(stat -f -c %T "$root" 2>/dev/null || true)" == "btrfs" ]]; then
  uv_link_mode="clone"
fi
export UV_CACHE_DIR="$cache/uv" UV_LINK_MODE="$uv_link_mode"
if [[ ! -x "$root/backend/.venv/bin/python" ]]; then
  "$uv_bin" venv --python "$python_bin" "$root/backend/.venv"
fi
bash "$root/scripts/backend-python.sh" -c pass
"$uv_bin" pip install --python "$root/backend/.venv/bin/python" -e "$root/backend[dev]"

bash "$root/scripts/frontend-node.sh" npm ci \
  --cache "$cache/npm" --prefer-offline --no-audit --no-fund
