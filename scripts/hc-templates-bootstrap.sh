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

# Where a core looks for templates is not the same path on both platforms, and
# the file name is the template name, so the two lists are kept apart on purpose.
#
#   native core (Linux/WSL):  ~/.config/herdr-core/templates
#   Windows core:             %APPDATA%\herdr-core\templates
#
# The Windows core resolves its config directory to Roaming AppData, not to
# `~/.config`; installing into the latter leaves `hc.exe templates` empty with no
# error at all (measured 2026-12-12, and the reason a restart looked necessary
# when it was not: the core re-reads the directory on every call).
targets=()
targets+=("$HOME/.config/herdr-core/templates")
if [ -d /mnt/c/Users ]; then
  for appdata in /mnt/c/Users/*/AppData/Roaming; do
    # `Default` and `Default User` are Windows' profile templates, not a user's.
    case "$appdata" in */Users/Default*) continue ;; esac
    [ -d "$appdata" ] && targets+=("$appdata/herdr-core/templates")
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
echo "no restart needed: a core reads this directory on every call"
