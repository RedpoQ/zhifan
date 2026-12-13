"""The snapshot a coach run carries: the open question and the real due (#743).

``resolve_learning_state`` never decides a fact. It projects what an existing owner
decides, and the two facts this module is about already have owners:

* *whether a review is due* — the study-thread due owner
  (``study_thread_due_review.due_review_for_thread``), which the thread bundle
  already carries. The snapshot must pass that answer through; a second calendar
  inside the Agent layer would be the second owner #148 forbids.
* *which question is open right now* — the study-thread challenge owner
  (``find_active_challenge`` via ``challenge_dict``), again already in the bundle.
  The card travels **answer-free**: the correct options live on the question row,
  so the marker below exists only in the answer fields and must never appear in
  the projected snapshot.

Both tests read the coach path (``resolve_learning_context`` with only a
``studyThreadId``), so they also prove the wiring from the bundle into the
projection.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services import fsrs_card_service, study_thread_bundle, study_thread_service
from app.services.agent import learning_context
from app.services.study_thread_due_review import due_review_for_thread
from app.storage import (
    database,
    init_database,
    insert_chunks,
    insert_document,
    insert_learning_unit,
)
from app.storage.repositories import insert_question
from app.storage.study_thread_repository import get_thread

AS_OF = "2026-01-02T00:00:00+00:00"
DOCUMENT_ID = "doc-coach-current"
UNIT_ID = "doc-coach-current-unit-001"
QUESTION_ID = "question-coach-current"
STEM = "两台主机都用 /24 掩码，192.168.1.200 与 192.168.1.20 在同一网段吗？"
OPTIONS = [
    {"key": "A", "text": "在同一网段"},
    {"key": "B", "text": "不在同一网段"},
]
CORRECT = ["A"]
ANSWER_MARKER = "ANSWER-ONLY-7Q4"
DUE_CARD = "card-coach-due"
NEXT_CARD = "card-coach-next"
PAST_DUE = "2000-01-01T00:00:00+00:00"
FUTURE_DUE = "2999-01-01T00:00:00+00:00"


def _timestamp() -> str:
    return "2026-01-01T00:00:00+00:00"


@pytest.fixture(autouse=True)
def _material_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    """The same readable unit the real reader would return for this document.

    Material resolution is not what this file is about; parsing a PDF here would
    only make the coach path unrunnable.
    """

    def fake_reading(
        document_id: str, unit_id: str, *, db_path: object
    ) -> dict[str, object]:
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": "rev-1",
            "documentTitle": "子网掩码笔记",
            "unitTitle": "子网划分",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": "/24 的块大小是 256。", "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )


def _seed_document(db_path: Path) -> None:
    timestamp = _timestamp()
    with database.connection(db_path) as conn:
        insert_document(
            conn,
            id=DOCUMENT_ID,
            title="子网掩码笔记",
            file_name="subnet.pdf",
            file_path="/tmp/subnet.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{DOCUMENT_ID}-chunk-0001",
                    "document_id": DOCUMENT_ID,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": "/24 的块大小是 256。",
                    "token_count": 20,
                    "created_at": timestamp,
                }
            ],
        )
        insert_learning_unit(
            conn,
            id=UNIT_ID,
            document_id=DOCUMENT_ID,
            title="子网划分",
            summary="按掩码求网络地址。",
            key_points_json=json.dumps(["块大小"], ensure_ascii=False),
            difficulties_json="[]",
            source_refs_json=json.dumps([{"chunkId": f"{DOCUMENT_ID}-chunk-0001"}]),
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_question(
            conn,
            id=QUESTION_ID,
            learning_unit_id=UNIT_ID,
            type="single_choice",
            interaction_mode="single_choice",
            stem=STEM,
            answer=f"{ANSWER_MARKER}：在同一网段",
            explanation=f"{ANSWER_MARKER} 的解释：块大小决定网络地址。",
            options_json=json.dumps(OPTIONS, ensure_ascii=False),
            correct_answers_json=json.dumps(CORRECT),
            source_refs_json="[]",
            difficulty="L2",
            created_at=timestamp,
        )


def _seed_due_cards(db_path: Path) -> None:
    """One card overdue and one still ahead, rated through the FSRS card service.

    The card's state transition belongs to that service (its schema refuses a
    hand-written ``review`` row), so only the resulting ``due_at`` is moved here.
    """

    rated_at = datetime(2026, 1, 1, tzinfo=UTC)
    for card_id in (DUE_CARD, NEXT_CARD):
        fsrs_card_service.create_card(UNIT_ID, db_path=db_path, card_id=card_id)
        fsrs_card_service.record_rating(card_id, 3, db_path=db_path, now=rated_at)
    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE fsrs_cards SET due_at = ? WHERE id = ?", (PAST_DUE, DUE_CARD)
        )
        conn.execute(
            "UPDATE fsrs_cards SET due_at = ? WHERE id = ?", (FUTURE_DUE, NEXT_CARD)
        )


def _thread(db_path: Path, *, key: str = "coach-current-thread") -> dict:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清子网掩码如何改变同网判断",
        idempotency_key=key,
        source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
    )
    return created["bundle"]["thread"]


def _state(db_path: Path, thread_id: str) -> dict:
    context = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=AS_OF
    )
    assert context.learning_state is not None
    return context.learning_state


def _owner_due(db_path: Path, thread_id: str) -> dict:
    with database.get_connection(db_path) as conn:
        thread = get_thread(conn, thread_id)
        assert thread is not None
        return due_review_for_thread(conn, thread, now=AS_OF)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    _seed_document(path)
    return path


def test_review_due_is_the_thread_owners_own_answer(db_path: Path) -> None:
    thread = _thread(db_path)
    _seed_due_cards(db_path)

    due = _state(db_path, thread["id"])["observed"]["review"]["due"]
    owner = _owner_due(db_path, thread["id"])

    assert due["dueReviewCount"] == owner["dueReviewCount"] == 1
    assert due["earliestDueAt"] == owner["dueItems"][0]["dueAt"] == PAST_DUE
    assert due["nextDueAt"] == owner["nextDueAt"] == FUTURE_DUE
    assert due["source"] == study_thread_bundle.__name__ + " (due_review_for_thread)"


def test_review_due_follows_the_owner_instead_of_a_second_calendar(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path, key="coach-current-delegation")
    seen: list[str] = []

    def fake_owner(conn: object, thread_row: object, *, now: str | None = None) -> dict:
        seen.append(str(now))
        return {
            "dueReviewCount": 7,
            "dueItems": [{"dueAt": "2001-01-01T00:00:00+00:00"}],
            "nextDueAt": "2002-01-01T00:00:00+00:00",
        }

    monkeypatch.setattr(study_thread_bundle, "due_review_for_thread", fake_owner)

    due = _state(db_path, thread["id"])["observed"]["review"]["due"]

    assert seen, "the snapshot must ask the due owner, not recompute a calendar"
    assert due["dueReviewCount"] == 7
    assert due["earliestDueAt"] == "2001-01-01T00:00:00+00:00"
    assert due["nextDueAt"] == "2002-01-01T00:00:00+00:00"


def test_due_is_not_provided_for_a_context_without_a_thread(db_path: Path) -> None:
    state = learning_context.resolve_learning_context(
        db_path=db_path, document_id=DOCUMENT_ID, learning_unit_id=UNIT_ID,
        snapshot_at=AS_OF,
    ).learning_state
    assert state is not None
    assert state["observed"]["review"]["due"] == {
        "state": "not_provided",
        "reason": "owned_by_overview_local_calendar",
    }
    assert state["observed"]["activeChallenge"] == {
        "state": "not_provided",
        "reason": "requires_study_thread",
    }


def test_open_challenge_is_projected_without_any_answer_field(db_path: Path) -> None:
    """The marker lives only in the question's answer fields, so its absence is proof."""

    thread = _thread(db_path, key="coach-current-challenge")
    challenge = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="coach-current-bound",
        expected_thread_revision=thread["revision"],
        mode="manual",
        practice_question_id=QUESTION_ID,
    )["challenge"]
    assert challenge["state"] == "active"

    active = _state(db_path, thread["id"])["observed"]["activeChallenge"]

    assert active["challengeId"] == challenge["id"]
    assert active["promptId"] == challenge["promptId"]
    assert active["state"] == "active"
    assert active["stem"] == STEM
    assert active["practiceQuestionId"] == QUESTION_ID
    assert active["practiceChoice"]["options"] == OPTIONS
    with database.get_connection(db_path) as conn:
        question = conn.execute(
            "SELECT answer, explanation FROM questions WHERE id = ?;", (QUESTION_ID,)
        ).fetchone()
    assert ANSWER_MARKER in question["answer"]
    assert ANSWER_MARKER in question["explanation"]
    assert ANSWER_MARKER not in json.dumps(active, ensure_ascii=False)


def test_a_thread_without_an_open_challenge_says_so_instead_of_guessing(
    db_path: Path,
) -> None:
    thread = _thread(db_path, key="coach-current-no-challenge")

    assert _state(db_path, thread["id"])["observed"]["activeChallenge"] is None
