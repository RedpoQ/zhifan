from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import version as version_module


def _write_manifest(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "version": "0.1.1",
                "channel": "alpha",
                "displayVersion": "v0.1-alpha.1",
            }
        ),
        encoding="utf-8", newline="\n",
    )


def test_get_version_reads_manifest(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    manifest_path = tmp_path / "VERSION.json"
    _write_manifest(manifest_path)
    monkeypatch.setattr(version_module, "VERSION_FILE", manifest_path)

    assert version_module.get_version() == {
        "version": "0.1.1",
        "channel": "alpha",
        "display_version": "v0.1-alpha.1",
    }


def test_get_version_fails_when_manifest_is_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(version_module, "VERSION_FILE", tmp_path / "VERSION.json")

    with pytest.raises(RuntimeError, match="VERSION.json not found"):
        version_module.get_version()


def test_get_version_fails_when_manifest_is_invalid_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    manifest_path = tmp_path / "VERSION.json"
    manifest_path.write_text("{invalid", encoding="utf-8", newline="\n")
    monkeypatch.setattr(version_module, "VERSION_FILE", manifest_path)

    with pytest.raises(RuntimeError, match="VERSION.json is not valid JSON"):
        version_module.get_version()


@pytest.mark.parametrize(
    "missing_field",
    ["schemaVersion", "version", "channel", "displayVersion"],
)
def test_get_version_fails_when_required_field_is_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, missing_field: str
) -> None:
    manifest = {
        "schemaVersion": 1,
        "version": "0.1.1",
        "channel": "alpha",
        "displayVersion": "v0.1-alpha.1",
    }
    del manifest[missing_field]
    manifest_path = tmp_path / "VERSION.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8", newline="\n")
    monkeypatch.setattr(version_module, "VERSION_FILE", manifest_path)

    with pytest.raises(RuntimeError, match=f"VERSION.json missing field: {missing_field}"):
        version_module.get_version()
