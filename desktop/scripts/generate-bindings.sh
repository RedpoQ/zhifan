#!/bin/sh
# Regenerate the typed TypeScript client of the desktop bindings.
#
# `go tool mygo generate` is the only authority over the file: it builds the Go
# host, runs it with MYGO_GENERATE set (App.Run then writes the client and
# returns without opening a window), and writes it to `bindings` of
# `desktop/mygo.json` — `frontend/src/lib/desktop-client/mygo.ts`. The output
# imports `mygo-runtime`, which `frontend/package.json` depends on, so nothing
# rewrites a byte of it: a second run must leave the worktree clean.
#
# Run it after any change to desktop/service*.go, desktop/types.go or the
# `bindings` path:
#
#   desktop/scripts/generate-bindings.sh
#
# and check for drift before committing:
#
#   git diff --exit-code -- frontend/src/lib/desktop-client/mygo.ts
set -eu

cd "$(dirname "$0")/.."

exec "${GO:-go}" tool mygo generate "$@"
