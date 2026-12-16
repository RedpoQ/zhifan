"""Manifest source-anchor drift check shared by the backup verifiers."""
from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any


def _is_link(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(flag and (getattr(info, "st_file_attributes", 0) & flag))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_anchor_drift(
    manifest: Mapping[str, Any],
    artifact: Path,
    *,
    rejected: Iterable[str] = (),
) -> list[str]:
    """Paths whose archived bytes disagree with the manifest's recorded anchor.

    Accepts both the mapping written by the online backup and the list of
    ``{path, sha256}`` entries written by the offline backup. Entries whose path
    escapes the artifact or is a link are skipped; the manifest verifier refuses
    those separately.
    """
    raw_anchor = manifest.get("sourceAnchor")
    entries: dict[str, str] = {}
    if isinstance(raw_anchor, Mapping):
        for path, digest in raw_anchor.items():
            if isinstance(path, str) and isinstance(digest, str):
                entries[path] = digest
    elif isinstance(raw_anchor, list):
        for item in raw_anchor:
            if not isinstance(item, Mapping):
                continue
            path = item.get("path")
            digest = item.get("sha256")
            if isinstance(path, str) and isinstance(digest, str):
                entries[path] = digest
    skipped = set(rejected)
    resolved_artifact = artifact.resolve()
    drifted: list[str] = []
    for path, digest in sorted(entries.items()):
        if path in skipped:
            continue
        candidate = artifact / path
        if _is_link(candidate) or not candidate.is_file():
            continue
        if not candidate.resolve().is_relative_to(resolved_artifact):
            continue
        if _sha256_file(candidate) != digest:
            drifted.append(path)
    return drifted
