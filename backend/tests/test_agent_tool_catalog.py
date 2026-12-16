"""Tool catalog: read tools work, write tools refuse with a stated dependency."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services.agent.tools import (
    ToolContext,
    ToolNotAllowed,
    build_default_catalog,
)
from app.storage import database
from app.storage.repositories import insert_chunks, insert_chunks_fts, insert_document


def _seed(db_path: Path) -> None:
    database.init_database(db_path)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as connection:
        insert_document(
            connection,
            id="doc-1",
            title="d41d8cd98f00b204e9800998ecf8427e",  # legacy hex title
            file_name="binary-search.md",
            file_path=str(db_path.parent / "binary-search.md"),
            page_count=2,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        chunks = [
                {
                    "id": "chunk-1",
                    "document_id": "doc-1",
                    "page_start": 1,
                    "page_end": 1,
                    "section": "二分查找",
                    "content": "binary search halves the interval each step 二分查找",
                    "token_count": 12,
                    "created_at": timestamp,
                }
        ]
        insert_chunks(connection, chunks)
        insert_chunks_fts(connection, chunks)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    _seed(path)
    return path


def test_read_tools_are_available() -> None:
    catalog = build_default_catalog()

    available = {spec.name for spec in catalog.all() if spec.available}
    assert available == {
        "attempt.detail",
        "attempt.search",
        "document.list",
        "document.read_unit",
        "document.chunk_sources",
        "document.search",
        "review.queue",
        "review.task",
        "study_thread.suggest_practice",
        # W2 wired the first write tool; its declaration is covered by
        # tests/test_agent_artifact_tool.py.
        "artifact.create",
        # Contracts §7 batch; covered by tests/test_agent_note_activity_tools.py.
        "note.create",
        "note.patch",
        "activity.record_external",
        # Contracts §9 goal tools; covered by tests/test_goal_plan_tools.py.
        "goal.create",
        "plan.propose",
        "plan.apply",
    }


def test_write_tools_are_declared_but_unavailable_with_their_dependency() -> None:
    catalog = build_default_catalog()

    for name, dependency in (
        # §7.4: links are derived from the body by one writer, so this stays a
        # declaration even though the note tools around it are wired.
        ("note.link", "W4-04"),
        ("review.record_attempt", "W6-02"),
    ):
        spec = catalog.get(name)
        assert spec is not None, name
        assert spec.available is False
        assert spec.depends_on == dependency
        assert spec.unavailable_reason
        view = spec.public_view()
        assert view["available"] is False
        assert view["dependsOn"] == dependency


def test_calling_an_unavailable_write_tool_refuses_instead_of_faking_success() -> None:
    catalog = build_default_catalog()
    spec = catalog.get("note.link")
    assert spec is not None and spec.handler is not None

    with pytest.raises(ToolNotAllowed) as excinfo:
        spec.handler(
            ToolContext(db_path="unused"),
            {"fromNoteId": "note-a", "toNoteId": "note-b"},
        )

    assert excinfo.value.detail["reason"] == "dependency_not_ready"
    assert excinfo.value.detail["dependsOn"] == "W4-04"
    with pytest.raises(ToolNotAllowed):
        catalog.require("note.link")


def test_require_agrees_with_the_available_predicate_for_every_spec() -> None:
    # ``ToolSpec.available`` is the one definition of "callable". ``catalog.require``
    # must not re-derive it: a spec the snapshot calls unavailable must be refused,
    # and a spec it calls available must be returned.
    catalog = build_default_catalog()

    for spec in catalog.all():
        if spec.available:
            assert catalog.require(spec.name) is spec
        else:
            with pytest.raises(ToolNotAllowed):
                catalog.require(spec.name)


def test_document_list_tool_reads_real_rows(db_path: Path) -> None:
    catalog = build_default_catalog()
    spec = catalog.require("document.list")

    result = spec.handler(ToolContext(db_path=db_path), {})

    documents = result.payload["documents"]
    assert len(documents) == 1
    # The legacy hex title falls back to the file stem, same rule as the API.
    assert documents[0]["title"] == "binary-search"
    assert documents[0]["chunkCount"] == 1
    assert result.resource_ids == ()


def test_document_search_tool_uses_the_local_index(db_path: Path) -> None:
    catalog = build_default_catalog()
    spec = catalog.require("document.search")

    result = spec.handler(ToolContext(db_path=db_path), {"query": "binary", "topK": 3})

    assert result.payload["total"] >= 1
    assert result.payload["results"][0]["documentId"] == "doc-1"


def test_read_unit_tool_delegates_and_reports_a_missing_unit(db_path: Path) -> None:
    catalog = build_default_catalog()
    spec = catalog.require("document.read_unit")

    with pytest.raises(LookupError):
        spec.handler(ToolContext(db_path=db_path), {"documentId": "doc-1", "unitId": "nope"})


def test_tool_arguments_are_validated_before_any_read() -> None:
    catalog = build_default_catalog()
    spec = catalog.require("document.read_unit")

    with pytest.raises(ToolNotAllowed) as excinfo:
        spec.handler(ToolContext(db_path="unused"), {"documentId": "doc-1"})
    assert excinfo.value.detail["reason"] == "invalid_arguments"


def test_registry_rejects_a_duplicate_definition() -> None:
    catalog = build_default_catalog()
    with pytest.raises(ValueError):
        catalog.register(catalog.require("document.list"))
