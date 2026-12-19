#!/usr/bin/env bash
# Build and run the offline coach smoke inside an ephemeral Rootless Podman
# container. The archive is HEAD so the build context matches what CI checks
# out and never includes untracked developer files.
set -euo pipefail
cd "$(dirname "$0")/../../.."
dir=$(mktemp -d)
trap 'rm -rf -- "$dir"' EXIT
mkdir "$dir/build" "$dir/src"
git archive HEAD frontend backend/app VERSION.json | tar -xf - -C "$dir/src"
mkdir "$dir/build/frontend"
cp "$dir/src/frontend/"{package*.json,.npmrc} "$dir/build/frontend/"
mkdir "$dir/build/backend"
cp backend/{pyproject.toml,README.md} "$dir/build/backend/"
cp scripts/ci/coach/Containerfile "$dir/build/"
podman build --layers --iidfile "$dir/id" "$dir/build" >&2
podman run --rm --network none --cap-drop=all --security-opt=no-new-privileges --cpus=2 --memory=3g --shm-size=512m \
 -v "$dir/src:/src:ro" -v "$PWD/scripts/ci/coach/browser.mjs:/work/frontend/browser.mjs:ro" \
 -e ZHIFAN_LLM_ENABLED=0 -e ZHIFAN_IPC_DATA_DIR=/tmp/data "$(cat "$dir/id")" bash -ec '
 cp -r /src/. /work/
 python3 -m uvicorn app.main:app --port 8010 >&2 &
 cd ../frontend
 ./node_modules/.bin/vite >&2 &
 node browser.mjs'
