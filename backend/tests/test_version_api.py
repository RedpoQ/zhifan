from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import database
from app.version import get_version

client = TestClient(app)


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)


def test_version_reports_runtime_paths_and_docx_support(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "super-secret-key")
    monkeypatch.setenv("ZHIFAN_LLM_API_KEY", "another-secret")

    response = client.get("/api/version")

    assert response.status_code == 200
    body = response.json()
    version = get_version()
    assert body["backendVersion"] == version["version"]
    assert body["displayVersion"] == version["display_version"]
    assert body["supportsDocx"] is True
    assert body["hasParseDocx"] is True
    assert ".docx" in body["supportedExtensions"]
    assert body["appModulePath"].endswith(str(Path("backend") / "app" / "main.py"))
    assert body["backendCwd"]
    assert Path(body["backendCwd"]).resolve() == Path.cwd().resolve()
    assert body["databasePath"].endswith(str(Path("data") / "index" / "zhifan.sqlite3"))
    assert "super-secret-key" not in response.text
    assert "another-secret" not in response.text
