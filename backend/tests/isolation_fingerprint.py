"""Structural fingerprints for the "tests must not touch real user data" guard.

``backend/tests/conftest.py`` narrows every resolution point it can, but the
lesson of 2026-12-06 is that narrowing points is not enough: a module that
bound ``CONFIG_DIR`` by value kept writing the developer's real ``~/.zhifan``
while every redirected path looked clean. So the session also takes a
fingerprint of the two real roots before it runs and refuses to pass if either
changed. This module holds that comparison, and its own tests prove it fails on
a real difference (``backend/tests/test_isolation_guard.py``).

A fingerprint is structural on purpose: directory names plus per-file
``(size, mtime_ns, sha256)``. Directory mtimes are excluded because they change
when nothing was written through them, and an mtime-only comparison would miss
a rewrite that preserves size.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

#: ``(sorted directory names, sorted (relative path, (size, mtime_ns, sha256)))``
Fingerprint = tuple[tuple[str, ...], tuple[tuple[str, tuple[int, int, str]], ...]]


def fingerprint(root: Path) -> Fingerprint:
    root = Path(root)
    dirs: set[str] = set()
    files: dict[str, tuple[int, int, str]] = {}
    if root.exists():
        for dirpath, dirnames, filenames in os.walk(root):
            for name in dirnames:
                dirs.add(str((Path(dirpath) / name).relative_to(root)))
            for name in filenames:
                path = Path(dirpath) / name
                try:
                    stat = path.stat()
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    # A file that vanished or is locked mid-walk is itself a
                    # difference; record it as such instead of raising here.
                    dirs.add(f"{str(path.relative_to(root))}.unreadable")
                    continue
                files[str(path.relative_to(root))] = (stat.st_size, stat.st_mtime_ns, digest)
    return (tuple(sorted(dirs)), tuple(sorted(files.items())))


def diff(before: Fingerprint, after: Fingerprint) -> str:
    lines: list[str] = []
    before_dirs, after_dirs = set(before[0]), set(after[0])
    before_files, after_files = dict(before[1]), dict(after[1])
    for name in sorted(after_files.keys() - before_files.keys()):
        lines.append(f"  + file {name}: {after_files[name]}")
    for name in sorted(before_files.keys() - after_files.keys()):
        lines.append(f"  - file {name}: {before_files[name]}")
    for name in sorted(before_files.keys() & after_files.keys()):
        if before_files[name] != after_files[name]:
            lines.append(f"  ~ file {name}: {before_files[name]} -> {after_files[name]}")
    for name in sorted(before_dirs ^ after_dirs):
        lines.append(f"  {'+' if name in after_dirs else '-'} dir  {name}")
    return "\n".join(lines) if lines else "  (no structural difference)"


def assert_unchanged(
    before: Fingerprint,
    after: Fingerprint,
    root: Path,
    label: str,
) -> None:
    """Fail with a printable diff when a real user-data root moved."""
    if before == after:
        return
    raise AssertionError(
        f"TEST DATA ISOLATION VIOLATION: the real {label} directory ({root}) changed "
        "during the test session.\n"
        + diff(before, after)
        + "\nRefusing to pass the session. These are user-data files: do NOT clean "
        "them up yourself - stop and report, and narrow the resolution point that "
        "wrote them."
    )
