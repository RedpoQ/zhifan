"""BA-4: chapter soft-hide and adjacent merge (service + thin routes).

What these tests fix:

* hiding a chapter changes only its ``status``: the row, its ``sourceRefs`` and
  its bound learning work stay, so the user can keep working on it and can still
  see it with ``includeHidden=true`` (traceable, not deleted);
* the navigation projection lists only visible chapters and always reports how
  many were excluded;
* a merge is allowed only for the **previous visible adjacent** chapter of the
  same document, merges refs/summary/key points atomically, and marks the source
  ``merged`` (hidden but traceable);
* a merge is refused - before any write - for a non-adjacent chapter, another
  document, the same chapter, a non-visible target, and a source that already
  owns learning work (questions, review sessions, study threads, ...). The bound
  checks read the owners' JSON fields exactly, so one unit id that merely
  contains another does not match it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import documents as documents_module  # noqa: F401 - router import order
from app.main import app
from app.services import learning_unit_service as service
from app.services import review_session_service, study_thread_service
from app.services.learning_unit_service import (
    GeneratedLearningUnit,
    SourceRef,
    hide_learning_unit,
    merge_learning_units,
    project_learning_units,
    save_learning_units,
)
from app.storage import database, init_database, insert_chunks, insert_document
from app.storage.repositories import get_learning_unit, list_current_learning_units

DOCUMENT_ID = "doc-chapters"


def _seed_document(db_path: Path, document_id: str = DOCUMENT_ID) -> None:
    from datetime import UTC, datetime

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="章节测试资料",
            file_name="chapters.pdf",
            file_path="/tmp/chapters.pdf",
            page_count=4,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{document_id}-chunk-{index:04d}",
                    "document_id": document_id,
                    "page_start": index,
                    "page_end": index,
                    "section": "",
                    "content": f"第 {index} 节的正文内容，用于测试章节的隐藏与合并。",
                    "token_count": 20,
                    "created_at": timestamp,
                }
                for index in range(1, 5)
            ],
        )
        conn.commit()


def _units(document_id: str = DOCUMENT_ID) -> list[GeneratedLearningUnit]:
    """Four chapters whose ids sort in reading order (``unit-a`` … ``unit-c``).

    ``unit-b`` is a **prefix** of ``unit-b2``: that pair is what proves the bound
    checks compare whole ids instead of matching substrings.
    """

    return [
        GeneratedLearningUnit(
            id=f"{document_id}-{suffix}",
            title=f"章节 {suffix}",
            summary=f"章节 {suffix} 的摘要。",
            key_points=[f"要点 {suffix}"],
            difficulties=[f"难点 {suffix}"],
            source_refs=[
                SourceRef(
                    page=index,
                    excerpt=f"第 {index} 节的正文内容",
                    chunkId=f"{document_id}-chunk-{index:04d}",
                )
            ],
        )
        for index, suffix in enumerate(("unit-a", "unit-b", "unit-b2", "unit-c"), start=1)
    ]


def _unit_id(suffix: str) -> str:
    return f"{DOCUMENT_ID}-{suffix}"


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    db_path = tmp_path / "chapters.sqlite3"
    init_database(db_path)
    _seed_document(db_path)
    save_learning_units(DOCUMENT_ID, _units(), db_path=db_path)
    return db_path


def _rows(db_path: Path) -> list:
    with database.get_readonly_connection(db_path) as conn:
        return list_current_learning_units(conn, DOCUMENT_ID, include_inactive=True)


def _row(db_path: Path, unit_id: str):
    with database.get_readonly_connection(db_path) as conn:
        return get_learning_unit(conn, unit_id)


def _statuses(db_path: Path) -> dict[str, str]:
    return {row["id"]: row["status"] for row in _rows(db_path)}


# ---------------------------------------------------------------------------
# Projection: the navigation tree excludes hidden chapters and says how many
# ---------------------------------------------------------------------------


def test_navigation_projection_lists_only_visible_chapters(db: Path) -> None:
    hide_learning_unit(_unit_id("unit-b"), db_path=db)

    listing = project_learning_units(_rows(db), document_id=DOCUMENT_ID)

    assert [unit["id"] for unit in listing["units"]] == [
        _unit_id("unit-a"),
        _unit_id("unit-b2"),
        _unit_id("unit-c"),
    ]
    assert listing["total"] == 3
    assert listing["visibleTotal"] == 3
    assert listing["hiddenCount"] == 1
    assert listing["includeHidden"] is False


def test_hidden_chapters_stay_traceable_with_include_hidden(db: Path) -> None:
    hide_learning_unit(_unit_id("unit-b"), db_path=db)

    listing = project_learning_units(
        _rows(db), document_id=DOCUMENT_ID, include_hidden=True
    )

    assert listing["total"] == 4
    by_id = {unit["id"]: unit for unit in listing["units"]}
    assert by_id[_unit_id("unit-b")]["status"] == service.UNIT_STATUS_HIDDEN
    # The data is not deleted: refs and text are still there.
    assert by_id[_unit_id("unit-b")]["sourceRefs"]
    assert by_id[_unit_id("unit-b")]["summary"]


# ---------------------------------------------------------------------------
# Soft hide
# ---------------------------------------------------------------------------


def test_hide_changes_status_only_and_keeps_the_row(db: Path) -> None:
    unit_id = _unit_id("unit-b")
    before = dict(_row(db, unit_id))

    result = hide_learning_unit(unit_id, db_path=db)

    after = dict(_row(db, unit_id))
    assert result["status"] == service.UNIT_STATUS_HIDDEN
    assert result["changed"] is True
    assert result["hiddenAt"]
    assert after["status"] == service.UNIT_STATUS_HIDDEN
    # Everything that makes the chapter traceable is untouched.
    for column in (
        "title",
        "summary",
        "key_points_json",
        "difficulties_json",
        "source_refs_json",
        "document_id",
        "content_revision_id",
        "created_at",
    ):
        assert after[column] == before[column]


def test_hide_is_idempotent(db: Path) -> None:
    unit_id = _unit_id("unit-b")

    first = hide_learning_unit(unit_id, db_path=db)
    second = hide_learning_unit(unit_id, db_path=db)

    assert first["changed"] is True
    assert second["changed"] is False
    assert second["status"] == service.UNIT_STATUS_HIDDEN
    assert second["hiddenAt"] is None


def test_hide_unknown_unit_is_a_404(db: Path) -> None:
    with pytest.raises(service.LearningUnitError) as raised:
        hide_learning_unit("unit-nope", db_path=db)
    assert raised.value.code == "LEARNING_UNIT_NOT_FOUND"
    assert raised.value.status == 404


def test_hide_of_a_superseded_revision_is_refused(db: Path) -> None:
    with database.get_connection(db) as conn:
        conn.execute(
            "UPDATE documents SET current_content_revision_id = ? WHERE id = ?;",
            ("revision_new", DOCUMENT_ID),
        )
        conn.commit()

    with pytest.raises(service.LearningUnitError) as raised:
        hide_learning_unit(_unit_id("unit-b"), db_path=db)
    assert raised.value.code == "SUPERSEDED_SCOPE"
    assert raised.value.status == 409
    assert _row(db, _unit_id("unit-b"))["status"] == service.UNIT_STATUS_ACTIVE


def test_hiding_does_not_stop_work_on_the_chapter(db: Path) -> None:
    """Hiding is a navigation choice, not a state change of the chapter's work."""

    unit_id = _unit_id("unit-b")
    hide_learning_unit(unit_id, db_path=db)

    # The chapter is still addressable by its owners: a review session and a
    # study thread can still be created on it, and its rows are still read.
    session = review_session_service.create_session(
        scope_kind="resource_section",
        scope={"documentId": DOCUMENT_ID, "unitId": unit_id},
        db_path=db,
    )["session"]
    assert session["scope"]["unitId"] == unit_id

    thread = study_thread_service.create_thread(
        problem_statement="继续讲清第二节",
        source={"documentId": DOCUMENT_ID, "learningUnitId": unit_id},
        idempotency_key="thread-on-hidden-unit",
        db_path=db,
    )["bundle"]["thread"]
    assert thread["sourceRef"]["learningUnitId"] == unit_id

    with database.get_readonly_connection(db) as conn:
        # Hidden rows are no longer in the default listing; the data is still there.
        rows = list_current_learning_units(conn, DOCUMENT_ID, include_inactive=True)
        assert [row["id"] for row in rows][1] == unit_id


# ---------------------------------------------------------------------------
# Adjacent merge
# ---------------------------------------------------------------------------


def test_merge_folds_the_next_visible_chapter_into_the_previous_one(db: Path) -> None:
    target_id, source_id = _unit_id("unit-a"), _unit_id("unit-b")
    target_before = dict(_row(db, target_id))

    result = merge_learning_units(target_id, source_id, db_path=db)

    target_after = dict(_row(db, target_id))
    source_after = dict(_row(db, source_id))
    assert result["targetStatus"] == service.UNIT_STATUS_ACTIVE
    assert result["sourceStatus"] == service.UNIT_STATUS_MERGED
    assert result["documentId"] == DOCUMENT_ID
    assert result["mergedSourceRefs"] == 1
    assert result["summaryTruncated"] is False

    # The target keeps its identity and title; text and refs are unioned.
    assert target_after["title"] == target_before["title"]
    assert target_before["summary"] in target_after["summary"]
    assert "章节 unit-b 的摘要。" in target_after["summary"]
    refs = json.loads(target_after["source_refs_json"])
    assert [ref["chunkId"] for ref in refs] == [
        f"{DOCUMENT_ID}-chunk-0001",
        f"{DOCUMENT_ID}-chunk-0002",
    ]
    key_points = json.loads(target_after["key_points_json"])
    assert key_points == ["要点 unit-a", "要点 unit-b"]
    assert target_after["updated_at"] >= target_before["updated_at"]

    # The source is hidden, not deleted, and keeps its own refs.
    assert source_after["status"] == service.UNIT_STATUS_MERGED
    assert json.loads(source_after["source_refs_json"]) == [
        {
            "page": 2,
            "excerpt": "第 2 节的正文内容",
            "chunkId": f"{DOCUMENT_ID}-chunk-0002",
        }
    ]


def test_merged_source_disappears_from_navigation_and_stays_traceable(db: Path) -> None:
    merge_learning_units(_unit_id("unit-a"), _unit_id("unit-b"), db_path=db)

    visible = project_learning_units(_rows(db), document_id=DOCUMENT_ID)
    everything = project_learning_units(
        _rows(db), document_id=DOCUMENT_ID, include_hidden=True
    )

    # Real adjacency in the visible list: the merged chapter sits where it was,
    # the source is gone, and the next visible chapter follows immediately.
    assert [unit["id"] for unit in visible["units"]] == [
        _unit_id("unit-a"),
        _unit_id("unit-b2"),
        _unit_id("unit-c"),
    ]
    assert visible["hiddenCount"] == 1
    statuses = {unit["id"]: unit["status"] for unit in everything["units"]}
    assert statuses[_unit_id("unit-b")] == service.UNIT_STATUS_MERGED


def test_merge_deduplicates_identical_source_refs(db: Path) -> None:
    with database.get_connection(db) as conn:
        conn.execute(
            "UPDATE learning_units SET source_refs_json = ? WHERE id IN (?, ?);",
            (
                json.dumps(
                    [{"page": 1, "excerpt": "同一段原文", "chunkId": "chunk-shared"}],
                    ensure_ascii=False,
                ),
                _unit_id("unit-a"),
                _unit_id("unit-b"),
            ),
        )
        conn.commit()

    result = merge_learning_units(_unit_id("unit-a"), _unit_id("unit-b"), db_path=db)

    refs = json.loads(_row(db, _unit_id("unit-a"))["source_refs_json"])
    assert [ref["chunkId"] for ref in refs] == ["chunk-shared"]
    assert result["mergedSourceRefs"] == 0


def test_merge_across_a_hidden_chapter_uses_the_visible_order(db: Path) -> None:
    """Hidden chapters are not chapters the reader sees, so they do not split it."""

    hide_learning_unit(_unit_id("unit-b2"), db_path=db)

    result = merge_learning_units(_unit_id("unit-b"), _unit_id("unit-c"), db_path=db)

    assert result["sourceStatus"] == service.UNIT_STATUS_MERGED
    visible = project_learning_units(_rows(db), document_id=DOCUMENT_ID)
    assert [unit["id"] for unit in visible["units"]] == [
        _unit_id("unit-a"),
        _unit_id("unit-b"),
    ]


def test_merge_refuses_a_visible_gap(db: Path) -> None:
    before = _statuses(db)

    with pytest.raises(service.LearningUnitError) as raised:
        merge_learning_units(_unit_id("unit-a"), _unit_id("unit-c"), db_path=db)

    assert raised.value.code == "MERGE_NOT_ADJACENT"
    assert raised.value.status == 409
    assert raised.value.details["targetIndex"] == 0
    assert raised.value.details["sourceIndex"] == 3
    assert _statuses(db) == before


def test_merge_refuses_the_same_chapter(db: Path) -> None:
    with pytest.raises(service.LearningUnitError) as raised:
        merge_learning_units(_unit_id("unit-a"), _unit_id("unit-a"), db_path=db)
    assert raised.value.code == "MERGE_SAME_UNIT"
    assert raised.value.status == 422


def test_merge_refuses_another_document(db: Path) -> None:
    _seed_document(db, document_id="doc-other")
    save_learning_units(
        "doc-other",
        [
            GeneratedLearningUnit(
                id="doc-other-unit",
                title="别的资料章节",
                summary="别的资料摘要。",
                key_points=[],
                difficulties=[],
                source_refs=[],
            )
        ],
        db_path=db,
    )

    with pytest.raises(service.LearningUnitError) as raised:
        merge_learning_units(_unit_id("unit-a"), "doc-other-unit", db_path=db)
    assert raised.value.code == "MERGE_DOCUMENT_MISMATCH"
    assert raised.value.status == 409


def test_merge_refuses_a_hidden_target(db: Path) -> None:
    hide_learning_unit(_unit_id("unit-a"), db_path=db)

    with pytest.raises(service.LearningUnitError) as raised:
        merge_learning_units(_unit_id("unit-a"), _unit_id("unit-b"), db_path=db)
    assert raised.value.code == "LEARNING_UNIT_NOT_ACTIVE"
    assert raised.value.details["targetStatus"] == service.UNIT_STATUS_HIDDEN


def test_merge_refuses_an_already_merged_source(db: Path) -> None:
    merge_learning_units(_unit_id("unit-a"), _unit_id("unit-b"), db_path=db)

    with pytest.raises(service.LearningUnitError) as raised:
        merge_learning_units(_unit_id("unit-a"), _unit_id("unit-b"), db_path=db)
    assert raised.value.code == "LEARNING_UNIT_NOT_ACTIVE"
    assert raised.value.details["sourceStatus"] == service.UNIT_STATUS_MERGED


def test_merge_refuses_a_source_bound_to_a_review_session(db: Path) -> None:
    review_session_service.create_session(
        scope_kind="resource_section",
        scope={"documentId": DOCUMENT_ID, "unitId": _unit_id("unit-b")},
        db_path=db,
    )
    before = dict(_row(db, _unit_id("unit-a")))

    with pytest.raises(service.LearningUnitError) as raised:
        merge_learning_units(_unit_id("unit-a"), _unit_id("unit-b"), db_path=db)

    assert raised.value.code == "MERGE_SOURCE_HAS_LEARNING_DATA"
    assert raised.value.details["boundData"]["reviewSessions"] == 1
    # Nothing was written: the refusal happens before the first UPDATE.
    assert dict(_row(db, _unit_id("unit-a"))) == before
    assert _statuses(db)[_unit_id("unit-b")] == service.UNIT_STATUS_ACTIVE


def test_merge_refuses_a_source_bound_to_a_study_thread(db: Path) -> None:
    study_thread_service.create_thread(
        problem_statement="讲清第二节的结论",
        source={"documentId": DOCUMENT_ID, "learningUnitId": _unit_id("unit-b")},
        idempotency_key="thread-bound-to-unit-b",
        db_path=db,
    )

    with pytest.raises(service.LearningUnitError) as raised:
        merge_learning_units(_unit_id("unit-a"), _unit_id("unit-b"), db_path=db)

    assert raised.value.code == "MERGE_SOURCE_HAS_LEARNING_DATA"
    assert raised.value.details["boundData"]["studyThreads"] == 1
    assert _statuses(db)[_unit_id("unit-b")] == service.UNIT_STATUS_ACTIVE


def test_merge_refuses_a_source_bound_to_an_fsrs_card(db: Path) -> None:
    """A scheduled FSRS card is learning work: the chapter may not vanish under it."""

    from app.services import fsrs_card_service

    fsrs_card_service.create_card(
        _unit_id("unit-b"), db_path=db, card_id="card-bound-to-unit-b"
    )

    with pytest.raises(service.LearningUnitError) as raised:
        merge_learning_units(_unit_id("unit-a"), _unit_id("unit-b"), db_path=db)

    assert raised.value.code == "MERGE_SOURCE_HAS_LEARNING_DATA"
    assert raised.value.details["boundData"]["fsrsCards"] == 1
    assert _statuses(db)[_unit_id("unit-b")] == service.UNIT_STATUS_ACTIVE


def test_bound_checks_compare_whole_ids_not_substrings(db: Path) -> None:
    """A session bound to ``unit-b2`` must not block merging ``unit-b``.

    ``unit-b`` is a prefix of ``unit-b2``; a substring/LIKE match would refuse a
    merge that touches no work at all.
    """

    review_session_service.create_session(
        scope_kind="resource_section",
        scope={"documentId": DOCUMENT_ID, "unitId": _unit_id("unit-b2")},
        db_path=db,
    )

    result = merge_learning_units(_unit_id("unit-a"), _unit_id("unit-b"), db_path=db)

    assert result["sourceStatus"] == service.UNIT_STATUS_MERGED
    assert _statuses(db)[_unit_id("unit-b2")] == service.UNIT_STATUS_ACTIVE


def test_merge_truncates_an_oversized_merged_summary(db: Path) -> None:
    long_summary = "很长的摘要" * 200
    with database.get_connection(db) as conn:
        conn.execute(
            "UPDATE learning_units SET summary = ? WHERE id = ?;",
            (long_summary, _unit_id("unit-b")),
        )
        conn.commit()

    result = merge_learning_units(_unit_id("unit-a"), _unit_id("unit-b"), db_path=db)

    summary = _row(db, _unit_id("unit-a"))["summary"]
    assert result["summaryTruncated"] is True
    assert len(summary) <= service.MAX_MERGED_SUMMARY_CHARS + len(
        service.MERGE_TRUNCATION_MARK
    )
    assert summary.endswith(service.MERGE_TRUNCATION_MARK)


# ---------------------------------------------------------------------------
# Thin routes
# ---------------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)
    _seed_document(db_path)
    save_learning_units(DOCUMENT_ID, _units(), db_path=db_path)
    return TestClient(app)


def test_get_learning_units_excludes_hidden_by_default(client: TestClient) -> None:
    hidden = client.post(f"/api/learning-units/{_unit_id('unit-b')}/hide")
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["status"] == service.UNIT_STATUS_HIDDEN

    listed = client.get(f"/api/documents/{DOCUMENT_ID}/learning-units")
    assert listed.status_code == 200
    body = listed.json()
    assert [unit["id"] for unit in body["units"]] == [
        _unit_id("unit-a"),
        _unit_id("unit-b2"),
        _unit_id("unit-c"),
    ]
    assert body["hiddenCount"] == 1
    assert body["total"] == 3
    assert body["includeHidden"] is False

    everything = client.get(
        f"/api/documents/{DOCUMENT_ID}/learning-units", params={"includeHidden": True}
    )
    assert everything.status_code == 200
    by_id = {unit["id"]: unit for unit in everything.json()["units"]}
    assert by_id[_unit_id("unit-b")]["status"] == service.UNIT_STATUS_HIDDEN
    assert by_id[_unit_id("unit-b")]["contentRevisionId"] is not None


def test_hide_route_is_idempotent_and_maps_404(client: TestClient) -> None:
    first = client.post(f"/api/learning-units/{_unit_id('unit-b')}/hide")
    second = client.post(f"/api/learning-units/{_unit_id('unit-b')}/hide")

    assert first.json()["changed"] is True
    assert second.json()["changed"] is False

    missing = client.post("/api/learning-units/unit-nope/hide")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "LEARNING_UNIT_NOT_FOUND"


def test_merge_route_merges_and_maps_conflicts(client: TestClient) -> None:
    merged = client.post(
        "/api/learning-units/merge",
        json={"targetUnitId": _unit_id("unit-a"), "sourceUnitId": _unit_id("unit-b")},
    )
    assert merged.status_code == 200, merged.text
    body = merged.json()
    assert body["targetUnitId"] == _unit_id("unit-a")
    assert body["sourceStatus"] == service.UNIT_STATUS_MERGED
    assert body["target"]["id"] == _unit_id("unit-a")

    gap = client.post(
        "/api/learning-units/merge",
        json={"targetUnitId": _unit_id("unit-b"), "sourceUnitId": _unit_id("unit-c")},
    )
    # ``unit-b`` is merged now, so the refusal names the non-active chapter.
    assert gap.status_code == 409
    assert gap.json()["detail"]["code"] == "LEARNING_UNIT_NOT_ACTIVE"

    invalid = client.post(
        "/api/learning-units/merge",
        json={"targetUnitId": "", "sourceUnitId": _unit_id("unit-c")},
    )
    assert invalid.status_code == 422


# ---------------------------------------------------------------------------
# BA-3: due-review projection on the chapter list (one batched owner read)
# ---------------------------------------------------------------------------

from app.services.fsrs_card_service import RATING_MAP_VERSION  # noqa: E402
from app.services.fsrs_inference import FSRS7_PARAMETERS, MODEL_VERSION  # noqa: E402

DUE_AT = "2020-01-01T00:00:00+00:00"
FUTURE_AT = "2999-01-01T00:00:00+00:00"
LATER_AT = "2999-02-01T00:00:00+00:00"
CREATED_AT = "2026-01-01T00:00:00+00:00"


def _seed_fsrs_card(
    db_path: Path,
    *,
    card_id: str,
    unit_id: str,
    state: str = "review",
    due_at: str | None = None,
    last_review_at: str | None = None,
) -> None:
    """One FSRS card, written as the card owner would (schema-faithful)."""

    if state == "review" and last_review_at is None:
        last_review_at = "2019-12-01T00:00:00+00:00"
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if state == "new":
            conn.execute(
                """
                INSERT INTO fsrs_cards
                  (id, learning_unit_id, model_version, params_hash,
                   rating_map_version, difficulty, stability, stability_fast,
                   state, due_at, last_review_at, review_count, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, 'new', NULL, NULL, 0, ?, ?)
                """,
                (
                    card_id,
                    unit_id,
                    MODEL_VERSION,
                    FSRS7_PARAMETERS.sha256,
                    RATING_MAP_VERSION,
                    CREATED_AT,
                    CREATED_AT,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO fsrs_cards
                  (id, learning_unit_id, model_version, params_hash,
                   rating_map_version, difficulty, stability, stability_fast,
                   state, due_at, last_review_at, review_count, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 3.0, 1.0, 1.0, 'review', ?, ?, 1, ?, ?)
                """,
                (
                    card_id,
                    unit_id,
                    MODEL_VERSION,
                    FSRS7_PARAMETERS.sha256,
                    RATING_MAP_VERSION,
                    due_at,
                    last_review_at,
                    CREATED_AT,
                    CREATED_AT,
                ),
            )
        conn.commit()


def _due_for_all_units(db_path: Path) -> dict:
    with database.get_readonly_connection(db_path) as conn:
        rows = list_current_learning_units(conn, DOCUMENT_ID, include_inactive=True)
        return service.due_reviews_for_units(conn, [str(row["id"]) for row in rows])


def test_due_reviews_are_batched_into_the_visible_projection(db: Path) -> None:
    """One due chapter, one future-only chapter, one empty, one hidden."""

    _seed_fsrs_card(
        db, card_id="card-due-a", unit_id=_unit_id("unit-a"), due_at=DUE_AT
    )
    _seed_fsrs_card(
        db, card_id="card-future-a", unit_id=_unit_id("unit-a"), due_at=FUTURE_AT
    )
    _seed_fsrs_card(
        db, card_id="card-future-b", unit_id=_unit_id("unit-b"), due_at=LATER_AT
    )
    # A hidden chapter's cards must not appear in the navigation list.
    hide_learning_unit(_unit_id("unit-c"), db_path=db)
    _seed_fsrs_card(
        db, card_id="card-due-c", unit_id=_unit_id("unit-c"), due_at=DUE_AT
    )

    with database.get_readonly_connection(db) as conn:
        rows = list_current_learning_units(conn, DOCUMENT_ID, include_inactive=True)
    due = _due_for_all_units(db)
    listing = project_learning_units(
        rows, document_id=DOCUMENT_ID, due_reviews=due
    )
    by_id = {unit["id"]: unit for unit in listing["units"]}

    assert [unit["id"] for unit in listing["units"]] == [
        _unit_id("unit-a"),
        _unit_id("unit-b"),
        _unit_id("unit-b2"),
    ]

    # Due chapter: one card is due, the earliest future card is the next date.
    due_a = by_id[_unit_id("unit-a")]
    assert due_a["dueReviewCount"] == 1
    assert [item["cardId"] for item in due_a["dueItems"]] == ["card-due-a"]
    item = due_a["dueItems"][0]
    assert item["learningUnitId"] == _unit_id("unit-a")
    assert item["state"] == "review"
    assert item["dueAt"] == DUE_AT
    assert item["questionId"] is None
    assert due_a["nextDueAt"] == FUTURE_AT

    # Future-only chapter: nothing due, but the next date is real.
    future_b = by_id[_unit_id("unit-b")]
    assert future_b["dueReviewCount"] == 0
    assert future_b["dueItems"] == []
    assert future_b["nextDueAt"] == LATER_AT

    # Empty chapter: 0 / [] / None, never a fabricated date.
    empty = by_id[_unit_id("unit-b2")]
    assert (empty["dueReviewCount"], empty["dueItems"], empty["nextDueAt"]) == (
        0,
        [],
        None,
    )

    # Hidden chapters are not listed, but stay traceable with their due facts.
    assert _unit_id("unit-c") not in by_id
    everything = project_learning_units(
        rows, document_id=DOCUMENT_ID, include_hidden=True, due_reviews=due
    )
    hidden = {unit["id"]: unit for unit in everything["units"]}[_unit_id("unit-c")]
    assert hidden["dueReviewCount"] == 1
    assert hidden["dueItems"][0]["cardId"] == "card-due-c"


def test_projection_defaults_are_zero_without_a_due_read(db: Path) -> None:
    """The generate/merge responses have no list read: 0 / [] / None."""

    listing = project_learning_units(_rows(db), document_id=DOCUMENT_ID)

    for unit in listing["units"]:
        assert unit["dueReviewCount"] == 0
        assert unit["dueItems"] == []
        assert unit["nextDueAt"] is None


def test_a_new_card_is_due_without_a_next_date(db: Path) -> None:
    _seed_fsrs_card(db, card_id="card-new-b2", unit_id=_unit_id("unit-b2"), state="new")

    due = _due_for_all_units(db)

    assert due[_unit_id("unit-b2")]["dueReviewCount"] == 1
    assert due[_unit_id("unit-b2")]["dueItems"][0]["state"] == "new"
    assert due[_unit_id("unit-b2")]["dueItems"][0]["dueAt"] is None
    assert due[_unit_id("unit-b2")]["nextDueAt"] is None
    # Every requested unit is present, even without cards.
    assert due[_unit_id("unit-a")] == {
        "dueReviewCount": 0,
        "dueItems": [],
        "nextDueAt": None,
    }
    with database.get_readonly_connection(db) as conn:
        assert service.due_reviews_for_units(conn, []) == {}


def test_list_route_carries_due_review_fields(client: TestClient) -> None:
    db_path = database.get_default_database_path()
    _seed_fsrs_card(
        db_path, card_id="card-due-a", unit_id=_unit_id("unit-a"), due_at=DUE_AT
    )
    _seed_fsrs_card(
        db_path, card_id="card-future-a", unit_id=_unit_id("unit-a"), due_at=FUTURE_AT
    )

    response = client.get(f"/api/documents/{DOCUMENT_ID}/learning-units")

    assert response.status_code == 200, response.text
    by_id = {unit["id"]: unit for unit in response.json()["units"]}
    due_a = by_id[_unit_id("unit-a")]
    assert due_a["dueReviewCount"] == 1
    # ``dueCount`` is the same fact serialized under the name the sidebar reads.
    assert due_a["dueCount"] == 1
    assert set(due_a["dueItems"][0]) == {
        "cardId",
        "questionId",
        "practiceQuestionId",
        "learningUnitId",
        "state",
        "dueAt",
    }
    assert due_a["dueItems"][0]["cardId"] == "card-due-a"
    assert due_a["nextDueAt"] == FUTURE_AT
    empty = by_id[_unit_id("unit-b2")]
    assert (
        empty["dueReviewCount"],
        empty["dueCount"],
        empty["dueItems"],
        empty["nextDueAt"],
    ) == (0, 0, [], None)


def test_generate_response_keeps_the_zero_due_defaults(
    client: TestClient,
) -> None:
    db_path = database.get_default_database_path()
    _seed_fsrs_card(
        db_path, card_id="card-due-a", unit_id=_unit_id("unit-a"), due_at=DUE_AT
    )

    generated = client.post(f"/api/documents/{DOCUMENT_ID}/generate-learning-units")
    assert generated.status_code == 200, generated.text
    for unit in generated.json()["units"]:
        assert (
            unit["dueReviewCount"],
            unit["dueCount"],
            unit["dueItems"],
            unit["nextDueAt"],
        ) == (0, 0, [], None)


def test_merge_route_returns_the_target_current_due_schedule(
    client: TestClient,
) -> None:
    """The sidebar replaces its target row with this response, so the merged
    target must carry its real schedule - not the 0/[]/None defaults."""

    db_path = database.get_default_database_path()
    _seed_fsrs_card(
        db_path, card_id="card-due-a", unit_id=_unit_id("unit-a"), due_at=DUE_AT
    )
    _seed_fsrs_card(
        db_path, card_id="card-future-a", unit_id=_unit_id("unit-a"), due_at=FUTURE_AT
    )

    merged = client.post(
        "/api/learning-units/merge",
        json={"targetUnitId": _unit_id("unit-a"), "sourceUnitId": _unit_id("unit-b")},
    )

    assert merged.status_code == 200, merged.text
    target = merged.json()["target"]
    assert target["id"] == _unit_id("unit-a")
    assert target["dueReviewCount"] == 1
    assert target["dueCount"] == 1
    assert [item["cardId"] for item in target["dueItems"]] == ["card-due-a"]
    assert target["nextDueAt"] == FUTURE_AT

    # The list read agrees with the merge response: one fact, one source.
    listed = client.get(f"/api/documents/{DOCUMENT_ID}/learning-units")
    assert listed.status_code == 200, listed.text
    listed_target = {unit["id"]: unit for unit in listed.json()["units"]}[
        _unit_id("unit-a")
    ]
    assert listed_target["dueCount"] == target["dueCount"]
    assert listed_target["dueReviewCount"] == target["dueReviewCount"]
    assert listed_target["nextDueAt"] == target["nextDueAt"]
