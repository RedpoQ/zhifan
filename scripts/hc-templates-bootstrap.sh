#!/usr/bin/env bash
# Install this repo's Herdr role templates into the cores this machine runs.
#
# Herdr resolves a template by name at `hc run <template> <task>`: files live in
# `<core home>/.config/herdr-core/templates/<name>.md`, frontmatter has `name`,
# `description`, `command`, and the body is the role's instructions. A core reads
# that directory when it starts, so a running core keeps the old list until it is
# restarted (`hc server restart` parks kept terminals and adopts them again).
#
#   bash scripts/hc-templates-bootstrap.sh            # this machine's cores
#   bash scripts/hc-templates-bootstrap.sh --dry-run  # print the plan
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
src="$repo_root/herdr/templates"
dry_run=0
[ "${1:-}" = "--dry-run" ] && dry_run=1

[ -d "$src" ] || { echo "hc-templates: no templates at $src" >&2; exit 1; }

targets=()
# WSL core: native hc reads this machine's home.
targets+=("$HOME/.config/herdr-core/templates")
# Windows core: only present when this machine can see the Windows profile.
if [ -d /mnt/c/Users ]; then
  for profile in /mnt/c/Users/*/.config; do
    [ -d "$profile" ] && targets+=("$profile/herdr-core/templates")
  done
fi

echo "hc-templates: source $src"
for target in "${targets[@]}"; do
  if [ "$dry_run" = 1 ]; then
    echo "would install into $target"
    continue
  fi
  mkdir -p "$target"
  for file in "$src"/*.md; do
    name="$(basename "$file")"
    if cmp -s "$file" "$target/$name"; then
      echo "  = $name"
    else
      cp "$file" "$target/$name"
      echo "  + $name"
    fi
  done
  echo "  -> $target"
done

echo
echo "check with: hc templates   (Windows core: hc.exe templates)"
echo "a core that was already running keeps its old list until: hc server restart"
