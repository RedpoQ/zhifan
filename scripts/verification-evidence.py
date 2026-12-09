#!/usr/bin/env python3
"""Bind local verification stage receipts to a clean worktree and its toolchain."""

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time


ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "VITEST_MAX_WORKERS")
OVERRIDES = ("PYTHONPATH", "PYTEST_ADDOPTS", "NODE_OPTIONS")
TOOLCHAIN_FILES = (
    "backend/.venv/pyvenv.cfg",
    "backend/.venv/bin/python",
    "frontend/node_modules/.package-lock.json",
)
# Which toolchain each shared stage consumes. `verify.sh` only records the four
# stages below; a stage outside this map keeps no receipt at all.
STAGE_TOOLCHAINS = {
    "docs_checks": (),
    "backend_full": ("python",),
    "frontend_full": ("node",),
    "desktop_checks": ("go",),
}
PINNED_TOOLCHAINS = {
    "python": "backend/.python-version",
    "node": ".node-version",
    # The Go module's own directive (`go 1.27.3`) plus its `tool` block, which
    # pins `go tool mygo` to the version the generated client was produced with.
    "go": "desktop/go.mod",
}


def git(root, *args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", "--no-lazy-fetch", "-C", root, *args],
        text=True, stderr=subprocess.DEVNULL,
    ).strip()


def stat(path):
    try:
        entry = path.stat()
    except FileNotFoundError:
        return None
    return entry.st_dev, entry.st_ino, entry.st_size, entry.st_mtime_ns, entry.st_ctime_ns


def fingerprint(root, backend_jobs):
    if Path(git(root, "rev-parse", "--show-toplevel")) != root:
        return None
    if git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        return None
    if any(key in os.environ for key in OVERRIDES):
        return None
    if any(key.startswith(("ZHIFAN_", "VITE_", "TAURI_")) for key in os.environ):
        return None
    # Workstation overrides can affect the run without changing the Git tree.
    # Check their presence only. Never open dotenv files.
    if any(path.is_file() and not path.name.endswith((".example", ".sample"))
           for folder in (root, root / "frontend", root / "backend") for path in folder.glob(".env*")):
        return None
    files = [root / path for path in TOOLCHAIN_FILES]
    files.extend(sorted(root.glob("backend/.venv/lib/python*/site-packages")))
    tools = [shutil.which(name) for name in ("python3", "node", "npm")]
    files.extend(Path(tool) for tool in tools if tool)
    facts = (
        git(root, "rev-parse", "HEAD^{tree}"), str(root), platform.uname(), backend_jobs,
        [(key, os.environ.get(key)) for key in ENV],
        [(str(path), stat(path)) for path in files],
    )
    return hashlib.sha256(json.dumps(facts).encode()).hexdigest()


def last_pass(log_dir, signature, stage):
    suffix = f".{stage}.stamp"
    receipts = sorted(log_dir.glob(f"*.log{suffix}"), key=lambda path: path.stat().st_mtime_ns, reverse=True)
    for receipt in receipts:
        log = receipt.with_name(receipt.name.removesuffix(suffix))
        if not log.is_file():
            continue
        fields = receipt.read_text().split()
        if len(fields) == 2 and fields[0] == signature:
            return log if fields[1] == "0" else None
    return None


SHARED_ROOT = Path.home() / ".cache" / "zf" / "verify-shared"


def _version(binary):
    """The version a tool reports, or None when it is not installed here."""
    if not binary:
        return None
    try:
        return subprocess.check_output(
            [binary, "--version"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def tree_signature(root, stage, backend_jobs):
    """Key a stage receipt to the tree, its stage and the pinned toolchains.

    A local checkout and a CI checkout hold the same tree, so both must derive
    the same key when their toolchains agree -- that is the whole point of the
    receipt. Three things had to be true for that, and only the first one was:

    * the key ignores the worktree path (it always did);
    * the key ignores the worker counts (it did not: CI runs BACKEND_JOBS=4 and
      VITEST_MAX_WORKERS=4, a local run defaults to 8/8, so nothing matched);
    * the key only asks for the toolchain this stage uses (it did not: every
      stage required `frontend/node_modules`, and the CI backend job never runs
      `npm ci`, so no backend receipt was ever recorded).

    So the key is now the tree object, the stage, the machine architecture and
    the tracked pins (`backend/.python-version`, `.node-version`) that the stage
    actually consumes. Install artifacts are recorded in the receipt body
    instead of being hashed: `pyvenv.cfg` and the installed node version differ
    per environment even when the pins agree, which is exactly the case a receipt
    has to span.
    """
    tools = STAGE_TOOLCHAINS.get(stage)
    if tools is None:
        return None
    if git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        return None
    if any(key in os.environ for key in OVERRIDES):
        return None
    pins = []
    for tool in tools:
        pinned = root / PINNED_TOOLCHAINS[tool]
        if not pinned.is_file():
            return None
        pins.append((tool, pinned.read_text().strip()))
    facts = (
        git(root, "rev-parse", "HEAD^{tree}"), stage, platform.uname().machine, pins,
    )
    return hashlib.sha256(json.dumps(facts).encode()).hexdigest()


def _installed_toolchain(root, stage):
    """What the run actually used. Recorded for a reader, never keyed."""
    used = {}
    if "python" in STAGE_TOOLCHAINS.get(stage, ()):
        used["python"] = _version(str(root / "backend/.venv/bin/python"))
    if "node" in STAGE_TOOLCHAINS.get(stage, ()):
        used["node"] = _version(shutil.which("node"))
    if "go" in STAGE_TOOLCHAINS.get(stage, ()):
        used["go"] = _version(shutil.which("go"))
    return used


def shared_record(root, stage, backend_jobs):
    signature = tree_signature(root, stage, backend_jobs)
    if not signature:
        return None
    directory = SHARED_ROOT / signature
    directory.mkdir(parents=True, exist_ok=True)
    receipt = directory / f"{stage}.pass"
    receipt.write_text(
        json.dumps({
            "tree": git(root, "rev-parse", "HEAD^{tree}"),
            "commit": git(root, "rev-parse", "HEAD"),
            "stage": stage,
            "backend_jobs": backend_jobs,
            "vitest_max_workers": os.environ.get("VITEST_MAX_WORKERS"),
            "installed": _installed_toolchain(root, stage),
            "origin": "ci" if os.environ.get("CI") else "local",
            "host": platform.node(),
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        })
        + "\n"
    )
    return receipt


def shared_last_pass(root, stage, backend_jobs):
    """Return a human-readable receipt summary only for a CI-recorded pass."""
    signature = tree_signature(root, stage, backend_jobs)
    if not signature:
        return None
    receipt = SHARED_ROOT / signature / f"{stage}.pass"
    if not receipt.is_file():
        return None
    try:
        record = json.loads(receipt.read_text())
    except (OSError, ValueError):
        return None
    if record.get("tree") != git(root, "rev-parse", "HEAD^{tree}"):
        return None
    if record.get("origin") != "ci":
        return None
    installed = record.get("installed") or {}
    used = ", ".join(
        [f"backend_jobs={record.get('backend_jobs', 'unknown')}",
         f"vitest_max_workers={record.get('vitest_max_workers', 'unknown')}"]
        + [f"{name}={value}" for name, value in sorted(installed.items()) if value]
    )
    return (
        f"{record.get('commit', '')[:12]} at {record.get('recorded_at', '')} on {record.get('host', '')}"
        f" ({used})"
    )


def main():
    action, location, *args = sys.argv[1:]
    if action == "fingerprint":
        result = fingerprint(Path(location).resolve(), *args)
    elif action == "last-pass":
        result = last_pass(Path(location), *args)
    elif action == "shared-record":
        result = shared_record(Path(location).resolve(), *args)
    elif action == "shared-last-pass":
        result = shared_last_pass(Path(location).resolve(), *args)
    else:
        raise ValueError(f"Unsupported action {action!r}")
    if result is not None:
        print(result)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError):
        # Missing or unreadable evidence is a cache miss. verify.sh runs the check.
        sys.exit(1)
