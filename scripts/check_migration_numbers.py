#!/usr/bin/env python3
"""Reject migration numbers reused by branches based on an older main."""

import argparse
import os
import re
import subprocess

MIGRATIONS = "backend/app/storage/migrations"
NUMBER = re.compile(r"m([0-9]{4})_[a-z0-9_]+\.py$")
BASE = "refs/remotes/origin/main"


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def paths(output: bytes) -> set[str]:
    return {os.fsdecode(path) for path in output.split(b"\0") if path}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--head", help="check a committed revision instead of the worktree")
    args = parser.parse_args()
    try:
        os.chdir(os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\n")))
        base = git("rev-parse", "--verify", f"{BASE}^{{commit}}").decode().strip()
        fork = git("merge-base", base, args.head or "HEAD").decode().strip()
        existing = paths(git("ls-tree", "-r", "-z", "--name-only", base, "--", MIGRATIONS))
        additions = paths(git(
            "diff", "--name-only", "-z", "--no-renames", "--diff-filter=A",
            fork, *([args.head] if args.head else []), "--", MIGRATIONS,
        ))
        if not args.head:
            additions |= paths(git("ls-files", "--others", "--exclude-standard", "-z", "--", MIGRATIONS))
    except subprocess.CalledProcessError:
        parser.exit(2, "BLOCKED: cannot compare migration numbers. Fetch origin/main and verify the branch history.\n")

    occupied: dict[str, list[str]] = {}
    for path in sorted(existing):
        number = NUMBER.fullmatch(os.path.basename(path))
        if number:
            occupied.setdefault(number[1], []).append(f"origin/main:{path}")

    collisions = 0
    for path in sorted(additions):
        number = NUMBER.fullmatch(os.path.basename(path))
        if not number:
            continue
        others = occupied.setdefault(number[1], [])
        for other in others:
            print(f"FAIL: migration m{number[1]}: {path} conflicts with {other}")
            collisions += 1
        others.append(path)
    if collisions:
        print("Assign the unpublished migration its issue-based number (ARCHITECTURE_CONTRACT.md §6.1). "
              "Rename the file and update its version and registry import together.")
        return 1
    print("PASS: no migration number collisions against origin/main")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
