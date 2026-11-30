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


ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "VITEST_MAX_WORKERS")
OVERRIDES = ("PYTHONPATH", "PYTEST_ADDOPTS", "NODE_OPTIONS")
TOOLCHAIN_FILES = (
    "backend/.venv/pyvenv.cfg",
    "backend/.venv/bin/python",
    "frontend/node_modules/.package-lock.json",
)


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


def main():
    action, location, *args = sys.argv[1:]
    if action == "fingerprint":
        result = fingerprint(Path(location).resolve(), *args)
    elif action == "last-pass":
        result = last_pass(Path(location), *args)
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
