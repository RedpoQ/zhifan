from __future__ import annotations

import json
from pathlib import Path
from typing import TypedDict


class VersionInfo(TypedDict):
    version: str
    channel: str
    display_version: str


VERSION_FILE = Path(__file__).resolve().parents[2] / "VERSION.json"
_REQUIRED_FIELDS = ("schemaVersion", "version", "channel", "displayVersion")


def get_version() -> VersionInfo:
    """Load the application version from the repository version manifest."""
    if not VERSION_FILE.is_file():
        raise RuntimeError(f"VERSION.json not found: {VERSION_FILE}")

    try:
        manifest = json.loads(VERSION_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"VERSION.json is not valid JSON: {exc.msg}") from exc

    if not isinstance(manifest, dict):
        raise RuntimeError("VERSION.json root must be an object")

    for field in _REQUIRED_FIELDS:
        if field not in manifest:
            raise RuntimeError(f"VERSION.json missing field: {field}")

    return {
        "version": str(manifest["version"]),
        "channel": str(manifest["channel"]),
        "display_version": str(manifest["displayVersion"]),
    }
