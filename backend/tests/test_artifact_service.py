"""Application layer for teaching artifacts (contract §6.1 / §6.3).

The properties these tests protect:

* a created artifact is readable by id with every field intact — the frontend
  ``decodeOpenUIArtifact`` reads these exact names, so a renamed key is a broken
  renderer, not a cosmetic change;
* the component tree is opaque: whatever JSON the producer stored is what the
  reader gets back, including a tree the backend thinks is nonsense. Validity is
  the frontend decoder's decision (§6.1), so "stored without validation" is a
  feature that has to be asserted, not assumed;
* a missing id is the frozen ``RESOURCE_NOT_FOUND`` (404), not a new code;
* reading never writes: the read path opens the read-only connection, which is
  checked by making the writable connection unavailable rather than by trusting
  the connection kind mentioned in a docstring;
* malformed creation input is refused *before* anything is stored, and
  ``revision`` can only ever be the value the store accepts (>= 1).
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest

from app.services import artifact_service
from app.storage import database, init_database
from app.storage.artifact_repository import insert_artifact

ARTIFACT_ID = re.compile(r"^art_[0-9a-f]{32}$")

DOCUMENT = {
    "components": [
        {"id": "intro", "component": "markdown", "props": {"text": "先看正文"}},
    ]
}

VIEW_FIELDS = {
    "artifactId",
    "kind",
    "title",
    "rendererKind",
    "schemaVersion",
    "catalogVersion",
    "raw",
    "document",
    "sources",
    "ephemeral",
    "revision",
    "runId",
    # 0018: the optional practice binding is part of the stored envelope now.
    "practiceQuestionId",
    # 0019: the verified option binding of a practice card (never the answer).
    "practiceChoice",
    "createdAt",
    "updatedAt",
}


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


def _create(db_path: Path, **overrides) -> dict:
    arguments: dict = {
        "kind": "openui",
        "title": "教我二分查找",
        "document": DOCUMENT,
        "raw": '{"components":[{"id":"intro","component":"markdown"}]}',
        "sources": [{"kind": "document", "id": "doc_1"}],
        "catalog_version": 1,
        "schema_version": 1,
        "db_path": db_path,
    }
    arguments.update(overrides)
    return artifact_service.create_artifact(**arguments)


def _row_count(db_path: Path) -> int:
    with database.readonly_connection(db_path) as conn:
        return conn.execute("SELECT COUNT(*) FROM artifacts;").fetchone()[0]


def test_create_then_read_returns_every_contract_field(db_path: Path) -> None:
    created = _create(db_path, run_id="run_1", ephemeral=True)

    assert set(created) == VIEW_FIELDS
    assert ARTIFACT_ID.match(created["artifactId"]), created["artifactId"]
    assert created["revision"] == 1
    assert created["kind"] == "openui"
    assert created["rendererKind"] == "openui"
    assert created["title"] == "教我二分查找"
    assert created["schemaVersion"] == 1
    assert created["catalogVersion"] == 1
    assert created["ephemeral"] is True
    assert created["runId"] == "run_1"
    assert created["sources"] == [{"kind": "document", "id": "doc_1"}]
    assert created["createdAt"] == created["updatedAt"]

    read_back = artifact_service.get_artifact(created["artifactId"], db_path=db_path)

    assert read_back == created


def test_optional_fields_have_honest_defaults(db_path: Path) -> None:
    created = _create(db_path, sources=[], run_id=None)

    assert created["ephemeral"] is False
    assert created["runId"] is None
    assert created["sources"] == []


@pytest.mark.parametrize(
    "kind",
    ["lesson"],
)
def test_lesson_kind_is_stored_with_its_own_renderer(db_path: Path, kind: str) -> None:
    created = _create(db_path, kind=kind)

    assert created["kind"] == kind
    assert created["rendererKind"] == "lesson"


def test_document_is_stored_verbatim_and_never_validated(db_path: Path) -> None:
    # Semantically invalid as an OpenUI tree, and deeper than anything the
    # backend should understand: it must come back byte-for-byte equal anyway.
    document = {
        "root": {
            "components": [],
            "meta": {"nested": [1, 2.5, None, True, {"deep": "值"}]},
        }
    }

    created = _create(db_path, document=document)

    assert created["document"] == document
    assert artifact_service.get_artifact(created["artifactId"], db_path=db_path)["document"] == document


def test_raw_text_is_preserved(db_path: Path) -> None:
    raw = "模型原文：\n  保留空白与换行\n"

    created = _create(db_path, raw=raw)

    stored = artifact_service.get_artifact(created["artifactId"], db_path=db_path)
    assert stored["raw"] == raw


def test_missing_id_is_the_frozen_resource_not_found(db_path: Path) -> None:
    with pytest.raises(artifact_service.ArtifactError) as excinfo:
        artifact_service.get_artifact("art_" + "0" * 32, db_path=db_path)

    assert excinfo.value.code == "RESOURCE_NOT_FOUND"
    assert excinfo.value.status == 404


def test_malformed_id_is_a_lookup_miss_not_a_new_error(db_path: Path) -> None:
    for candidate in ["", "   ", "notes/note_1", "art_" + "0" * 300]:
        with pytest.raises(artifact_service.ArtifactError) as excinfo:
            artifact_service.get_artifact(candidate, db_path=db_path)
        assert excinfo.value.code == "RESOURCE_NOT_FOUND"


def test_read_never_opens_a_writable_connection(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = _create(db_path)
    before = db_path.read_bytes()

    def _refuse(*args, **kwargs):  # pragma: no cover - called only on failure
        raise AssertionError("读取路径不得打开可写连接")

    monkeypatch.setattr(database, "get_connection", _refuse)

    read_back = artifact_service.get_artifact(created["artifactId"], db_path=db_path)

    assert read_back == created
    assert db_path.read_bytes() == before


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "quiz"},
        {"kind": ""},
        {"kind": None},
        {"title": "   "},
        {"title": None},
        {"raw": None},
        {"sources": [{"kind": "document", "id": "doc_1"}, "not-an-object"]},
        {"sources": "document:doc_1"},
        {"schema_version": 0},
        {"schema_version": True},
        {"catalog_version": 0},
        {"ephemeral": "yes"},
        {"run_id": 7},
    ],
)
def test_malformed_creation_input_is_refused_before_any_write(
    db_path: Path, overrides: dict
) -> None:
    with pytest.raises(ValueError):
        _create(db_path, **overrides)

    assert _row_count(db_path) == 0


def test_revision_can_only_be_stored_from_one_upwards(db_path: Path) -> None:
    # This slice has no update path, so creation always writes revision 1. The
    # table — not a hopeful comment — is what keeps a 0 out.
    created = _create(db_path)
    assert created["revision"] == 1

    with database.connection(db_path) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            insert_artifact(
                conn,
                artifact_id="art_" + "1" * 32,
                kind="openui",
                title="坏 revision",
                renderer_kind="openui",
                schema_version=1,
                catalog_version=1,
                raw="{}",
                document_json=json.dumps(DOCUMENT),
                sources_json="[]",
                ephemeral=False,
                revision=0,
                run_id=None,
                created_at="2026-11-06T01:00:00+00:00",
                updated_at="2026-11-06T01:00:00+00:00",
            )

    assert _row_count(db_path) == 1
