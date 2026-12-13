#!/usr/bin/env bash
# Install this repo's Herdr role templates into the cores this machine runs.
#
# Herdr resolves a template by name at `hc run <template> <task>`: frontmatter has
# `name`, `description`, `command`, and the body is the role's instructions.
#
# A core re-reads its template directory on every call, so **no restart is
# needed** and a running core picks new templates up immediately (measured
# 2026-12-12 on both cores).
#
#   bash scripts/hc-templates-bootstrap.sh            # this machine's cores
#   bash scripts/hc-templates-bootstrap.sh --dry-run  # print the plan
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
src="$repo_root/herdr/templates"
dry_run=0
case "${1:-}" in
  "") [ "$#" -eq 0 ] || { echo "hc-templates: empty argument" >&2; exit 2; } ;;
  --dry-run) dry_run=1 ;;
  *) echo "hc-templates: unknown argument '$1' (only --dry-run exists)" >&2; exit 2 ;;
esac
[ "$#" -le 1 ] || { echo "hc-templates: too many arguments" >&2; exit 2; }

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
win_targets=0
if [ -d /mnt/c/Users ]; then
  for appdata in /mnt/c/Users/*/AppData/Roaming; do
    # `Default` and `Default User` are Windows' profile templates, not a user's.
    case "$appdata" in */Users/Default*) continue ;; esac
    [ -d "$appdata" ] || continue
    targets+=("$appdata/herdr-core/templates")
    win_targets=$((win_targets + 1))
  done
fi
if [ -d /mnt/c/Users ] && [ "$win_targets" -eq 0 ]; then
  # Writing only the WSL copy and exiting 0 would look exactly like success to a
  # caller while `hc.exe templates` stays empty — the false green this script
  # exists to remove.
  echo "hc-templates: no Windows profile found under /mnt/c/Users; the Windows core is NOT covered" >&2
fi

echo "hc-templates: source $src"
for target in "${targets[@]}"; do
  if [ "$dry_run" = 1 ]; then
    echo "would install into $target"
    for file in "$src"/*.md; do
      name="$(basename "$file")"
      if [ ! -e "$target/$name" ]; then
        echo "  + $name"
      elif cmp -s "$file" "$target/$name"; then
        echo "  = $name"
      else
        echo "  ~ $name (would be replaced; the current file is kept as a backup)"
      fi
    done
    continue
  fi
  mkdir -p "$target"
  for file in "$src"/*.md; do
    name="$(basename "$file")"
    if cmp -s "$file" "$target/$name"; then
      echo "  = $name"
    elif [ -f "$target/$name" ]; then
      # Someone edited this one. Keep their copy, and never overwrite an earlier
      # backup: a second replacement must not erase the first edit.
      backup="$target/$name.bak"
      n=1
      while [ -e "$backup" ]; do backup="$target/$name.bak.$n"; n=$((n + 1)); done
      cp "$target/$name" "$backup"
      cp "$file" "$target/$name"
      echo "  ~ $name (replaced; previous kept as $(basename "$backup"))"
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
echo "the script cannot see the cores: confirm with hc templates (Windows: hc.exe templates)"
