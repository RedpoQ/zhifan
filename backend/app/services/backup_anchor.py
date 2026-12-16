"""Manifest source-anchor checks shared by the backup verifiers."""
from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

#: First manifest format version where ``sourceAnchor`` is mandatory. Version 1
#: artifacts predate the field and stay readable without it.
ANCHOR_REQUIRED_FROM_VERSION = 2
_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")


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


def _parse_entries(raw_anchor: Any, invalid: list[str]) -> dict[str, str | None]:
    entries: dict[str, str | None] = {}
    if isinstance(raw_anchor, Mapping):
        for path, digest in sorted(raw_anchor.items(), key=lambda item: str(item[0])):
            if not isinstance(path, str) or not path.strip():
                invalid.append("sourceAnchor entry path must be a non-empty string")
                continue
            if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                invalid.append(f"sourceAnchor[{path}] missing or invalid sha256")
                continue
            entries[path] = digest
        return entries
    if isinstance(raw_anchor, list):
        for index, item in enumerate(raw_anchor):
            if not isinstance(item, Mapping):
                invalid.append(f"sourceAnchor[{index}] must be an object")
                continue
            path = item.get("path")
            if not isinstance(path, str) or not path.strip():
                invalid.append(f"sourceAnchor[{index}] missing path")
                continue
            if "sha256" not in item:
                invalid.append(f"sourceAnchor[{path}] missing sha256")
                continue
            digest = item.get("sha256")
            if digest is None:
                entries[path] = None
                continue
            if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                invalid.append(f"sourceAnchor[{path}] invalid sha256")
                continue
            entries[path] = digest
        return entries
    invalid.append("sourceAnchor must be an object or list")
    return entries


def source_anchor_report(
    manifest: Mapping[str, Any],
    artifact: Path,
    *,
    rejected: Iterable[str] = (),
    required_paths: Iterable[str] = (),
) -> dict[str, list[str]]:
    """Compare the manifest anchor with the archived files.

    Accepts both the mapping written by the online backup and the list of
    ``{path, sha256}`` entries written by the offline backup. A missing or
    malformed anchor is reported as invalid rather than silently treated as
    empty; only legacy manifests that predate the field may omit it.
    """
    invalid: list[str] = []
    drifted: list[str] = []
    missing: list[str] = []
    unanchored: list[str] = []
    version = manifest.get("formatVersion")
    requires_anchor = (
        isinstance(version, int)
        and not isinstance(version, bool)
        and version >= ANCHOR_REQUIRED_FROM_VERSION
    )
    entries: dict[str, str | None] = {}
    if "sourceAnchor" not in manifest:
        if requires_anchor:
            invalid.append("sourceAnchor missing")
    else:
        entries = _parse_entries(manifest.get("sourceAnchor"), invalid)
    if requires_anchor:
        expected = sorted(
            {path for path in required_paths if isinstance(path, str) and path}
        )
        unanchored = [path for path in expected if path not in entries]
    skipped = set(rejected)
    resolved_artifact = artifact.resolve()
    for path, digest in sorted(entries.items()):
        if path in skipped:
            continue
        candidate = artifact / path
        if _is_link(candidate):
            continue
        resolved_candidate = candidate.resolve()
        if not resolved_candidate.is_relative_to(resolved_artifact):
            continue
        if not resolved_candidate.is_file():
            missing.append(path)
            continue
        if digest is None:
            if requires_anchor:
                missing.append(path)
            continue
        if _sha256_file(resolved_candidate) != digest.lower():
            drifted.append(path)
    return {
        "invalid": invalid,
        "drifted": sorted(set(drifted)),
        "missing": sorted(set(missing)),
        "unanchored": sorted(set(unanchored)),
    }


def _anchor_paths(report: Mapping[str, list[str]]) -> list[str]:
    return sorted(
        set(report["drifted"]) | set(report["missing"]) | set(report["unanchored"])
    )


def source_anchor_problems(
    manifest: Mapping[str, Any],
    artifact: Path,
    *,
    rejected: Iterable[str] = (),
    required_paths: Iterable[str] = (),
) -> list[dict[str, Any]]:
    report = source_anchor_report(
        manifest,
        artifact,
        rejected=rejected,
        required_paths=required_paths,
    )
    problems: list[dict[str, Any]] = [
        {"code": "BACKUP_DRIFT", "path": path} for path in _anchor_paths(report)
    ]
    problems += [
        {"code": "BACKUP_ANCHOR_INVALID", "reason": reason}
        for reason in report["invalid"]
    ]
    return problems


def source_anchor_mismatches(
    manifest: Mapping[str, Any],
    artifact: Path,
    *,
    rejected: Iterable[str] = (),
    required_paths: Iterable[str] = (),
) -> list[str]:
    report = source_anchor_report(
        manifest,
        artifact,
        rejected=rejected,
        required_paths=required_paths,
    )
    mismatches = [f"drifted:{path}" for path in _anchor_paths(report)]
    mismatches += [
        f"invalid-anchor:{reason}" for reason in report["invalid"]
    ]
    return mismatches


def source_anchor_drift(
    manifest: Mapping[str, Any],
    artifact: Path,
    *,
    rejected: Iterable[str] = (),
) -> list[str]:
    """Paths whose archived bytes disagree with or are missing from the anchor."""
    report = source_anchor_report(manifest, artifact, rejected=rejected)
    return _anchor_paths(report)
