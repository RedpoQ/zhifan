from __future__ import annotations

import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "VERSION.json"
REQUIRED_FIELDS = ("schemaVersion", "version", "channel", "displayVersion")
SEMVER_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\."
    r"(0|[1-9]\d*)\."
    r"(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)


def load_manifest(path: Path = VERSION_FILE) -> dict[str, object]:
    if not path.is_file():
        raise ValueError(f"VERSION.json not found: {path}")

    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"VERSION.json is not valid JSON: {exc.msg}") from exc

    if not isinstance(manifest, dict):
        raise ValueError("VERSION.json root must be an object")

    for field in REQUIRED_FIELDS:
        if field not in manifest:
            raise ValueError(f"VERSION.json missing field: {field}")

    version = manifest["version"]
    if not isinstance(version, str) or SEMVER_PATTERN.fullmatch(version) is None:
        raise ValueError(f"VERSION.json version is not valid SemVer: {version}")

    return manifest


def main() -> int:
    try:
        manifest = load_manifest()
    except (OSError, ValueError) as exc:
        print(f"Version check failed: {exc}", file=sys.stderr)
        return 1

    print("Version check passed")
    print(f"version: {manifest['version']}")
    print(f"displayVersion: {manifest['displayVersion']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
