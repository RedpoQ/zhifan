#!/usr/bin/env bash
# The reference snapshot is byte-identical to the read-only upstream package.
# This script re-copies it or verifies it against the upstream checkout.
#
#   ./scripts/sync-reference.sh            # verify vendored files against upstream
#   ./scripts/sync-reference.sh --write    # re-copy from upstream, then verify
#
# ARI_PLOT_SRC overrides the upstream package path.
set -euo pipefail

upstream="${ARI_PLOT_SRC:-/home/redpoq/code/fusion-external-src/ari/packages/plot}"
root="$(cd "$(dirname "$0")/.." && pwd)"
reference="$root/reference"

files=(
  LICENSE
  language/types.ts
  language/tokenize.ts
  language/expression.ts
  language/parse.ts
  compile/types.ts
  compile/scope.ts
  compile/js.ts
  compile/inline.ts
  compile/derivative.ts
  compile/glsl.ts
)

if [[ "${1:-}" == "--write" ]]; then
  for file in "${files[@]}"; do
    mkdir -p "$reference/$(dirname "$file")"
    cp "$upstream/src/$file" "$reference/$file" 2>/dev/null || cp "$upstream/$file" "$reference/$file"
  done
  echo "copied ${#files[@]} files from $upstream"
fi

status=0
for file in "${files[@]}"; do
  source="$upstream/src/$file"
  [[ "$file" == "LICENSE" ]] && source="$upstream/LICENSE"
  if [[ ! -f "$source" ]]; then
    echo "MISSING upstream $source" >&2
    status=1
    continue
  fi
  if ! cmp -s "$source" "$reference/$file"; then
    echo "DIFF $file" >&2
    status=1
  fi
done
if [[ -d "$upstream/../../../.git" ]]; then
  echo "upstream commit: $(git -C "$upstream" rev-parse HEAD 2>/dev/null || echo unknown)"
fi
if [[ "$status" -eq 0 ]]; then
  echo "reference snapshot: ${#files[@]} files byte-identical to $upstream"
fi
exit "$status"
