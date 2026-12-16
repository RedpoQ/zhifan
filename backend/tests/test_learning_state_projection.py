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

from app.services import (
    fsrs_card_service,
    note_service,
    study_thread_bundle,
    study_thread_service,
)
from app.services.agent import learning_context, prompt
from app.services.answer_service import submit_answer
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
from tests.support import memory_recall_fixtures as recall_fixtures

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


def test_a_preview_stamp_survives_a_due_card_becoming_due_before_the_send(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The due projection is frozen at the preview's snapshot, not the wall clock."""

    thread = _thread(db_path, key="due-boundary")
    _seed_due_cards(db_path)
    crossing = "2026-01-02T00:00:03+00:00"
    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE fsrs_cards SET due_at = ? WHERE id = ?", (crossing, NEXT_CARD)
        )
    clock = {"now": "2026-01-02T00:00:01+00:00"}
    monkeypatch.setattr(study_thread_bundle, "now_iso", lambda: clock["now"])

    preview = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread["id"], snapshot_at=AS_OF
    )
    preview_stamp = preview.stamp()
    clock["now"] = "2026-01-02T00:00:05+00:00"
    run = learning_context.resolve_learning_context(
        db_path=db_path,
        study_thread_id=thread["id"],
        snapshot_at=str(preview_stamp["snapshotAt"]),
    )

    assert run.stamp() == preview_stamp
    learning_context.require_same_context(preview_stamp, run)
    due = run.learning_state["observed"]["review"]["due"]
    assert due["dueReviewCount"] == 1
    assert due["earliestDueAt"] == PAST_DUE
    assert due["nextDueAt"] == crossing


def test_a_real_due_change_is_still_refused_against_the_preview_stamp(
    db_path: Path,
) -> None:
    thread = _thread(db_path, key="due-real-change")
    _seed_due_cards(db_path)
    preview = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread["id"], snapshot_at=AS_OF
    )
    preview_stamp = preview.stamp()
    moved = "2026-01-03T00:00:00+00:00"
    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE fsrs_cards SET due_at = ? WHERE id = ?", (moved, NEXT_CARD)
        )
    changed = learning_context.resolve_learning_context(
        db_path=db_path,
        study_thread_id=thread["id"],
        snapshot_at=str(preview_stamp["snapshotAt"]),
    )

    assert changed.learning_state["observed"]["review"]["due"]["nextDueAt"] == moved
    with pytest.raises(learning_context.ContextUnavailable) as raised:
        learning_context.require_same_context(preview_stamp, changed)
    assert raised.value.detail["staleFields"] == ["contextFingerprint"]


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

def test_open_challenge_never_sends_standard_answer_into_the_model_input(
    db_path: Path,
) -> None:
    thread = _thread(db_path, key="coach-current-answer-leak")
    study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="coach-current-answer-leak-start",
        expected_thread_revision=thread["revision"],
        mode="manual",
        practice_question_id=QUESTION_ID,
    )

    context = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread["id"], snapshot_at=AS_OF
    )
    rendered = prompt.render_prompt(
        user_input="这题怎么做", learning_context=context._model_view()
    )

    assert STEM in rendered
    assert ANSWER_MARKER not in rendered
    assert ANSWER_MARKER not in json.dumps(context.to_wire(), ensure_ascii=False)


def test_selected_unit_projects_both_correct_and_wrong_attempts(
    tmp_path: Path,
) -> None:
    """Both outcomes are visible with the question and the learner's own text; the
    stored Question answer/explanation columns are not projected (#800)."""
    db_path = tmp_path / "attempts.sqlite3"
    init_database(db_path)
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    recall_fixtures.add_judgment_questions(
        db_path, units[0], ("q-local-correct", "q-local-wrong")
    )
    submit_answer("q-local-correct", "正确", db_path=db_path)
    submit_answer("q-local-wrong", "错误", db_path=db_path)

    context = learning_context.resolve_learning_context(
        db_path=db_path,
        document_id="doc-1",
        learning_unit_id=units[0],
        snapshot_at=AS_OF,
    )
    state = context.learning_state
    assert state is not None
    recent = state["observed"]["recentAttempts"]
    assert recent["resultCounts"] == {
        "correct": 1,
        "partial": 0,
        "wrong": 1,
        "unknown": 0,
    }
    assert {item["result"] for item in recent["items"]} == {"correct", "wrong"}
    assert len(recent["items"]) == 2 and recent["omitted"] == 0
    assert {item["learningUnitId"] for item in recent["items"]} == {units[0]}
    assert all(item["documentId"] == "doc-1" for item in recent["items"])
    assert all(item["source"] == recent["source"] for item in recent["items"])
    assert all(item["timestamp"] for item in recent["items"])
    assert state["observed"]["weaknesses"]["count"] == 1
    scorer_results = state["system_judged"]["scorerResults"]["items"]
    assert [item["result"] for item in scorer_results] == ["wrong"]
    assert all(
        "answer" not in item and "explanation" not in item
        for item in recent["items"]
    )
    assert {item["userAnswer"] for item in recent["items"]} == {"正确", "错误"}


def test_attempts_without_a_selected_unit_are_not_provided(tmp_path: Path) -> None:
    db_path = tmp_path / "no-unit.sqlite3"
    init_database(db_path)
    state = learning_context._resolve_learning_state(
        db_path=db_path, goal=None, material=None, as_of=AS_OF
    )
    assert state["observed"]["recentAttempts"] == {
        "source": "storage.repositories.list_answer_attempts",
        "timestamp": AS_OF,
        "state": "not_provided",
        "reason": "requires_selected_learning_unit",
    }


def test_thread_local_scene_carries_question_work_and_saved_answer(
    db_path: Path,
) -> None:
    thread = _thread(db_path, key="coach-local-scene")
    note_service.update_note(
        thread["noteId"],
        expected_revision=1,
        idempotency_key="coach-local-scene-note",
        body_markdown="作品正文：握手第三步是 ACK。",
        db_path=db_path,
    )
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    started = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="coach-local-scene-start",
        expected_thread_revision=bundle["thread"]["revision"],
        mode="manual",
        practice_question_id=QUESTION_ID,
    )

    open_context = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread["id"], snapshot_at=AS_OF
    )
    open_state = open_context.learning_state
    assert open_state is not None
    active = open_state["observed"]["activeChallenge"]
    assert active["practiceQuestionId"] == QUESTION_ID
    open_prompt = prompt.render_prompt(
        user_input="这题怎么开始", learning_context=open_context._model_view()
    )
    assert STEM in open_prompt
    assert "作品正文：握手第三步是 ACK。" in open_prompt
    assert ANSWER_MARKER not in open_prompt

    study_thread_service.submit_challenge(
        thread["id"],
        started["challenge"]["promptId"],
        db_path=db_path,
        idempotency_key="coach-local-scene-submit",
        selected_option_keys=["A"],
    )
    answered = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread["id"], snapshot_at=AS_OF
    )
    answered_prompt = prompt.render_prompt(
        user_input="我刚才答和写的作品呢", learning_context=answered._model_view()
    )
    assert answered.thread is not None
    assert answered.thread.submission is not None
    assert answered.thread.submission.state == "ready"
    assert "最近一次已保存的作答" in answered_prompt
    assert STEM in answered_prompt
    assert "作品正文：握手第三步是 ACK。" in answered_prompt
    assert ANSWER_MARKER not in answered_prompt
    recent = answered.learning_state["observed"]["recentAttempts"]
    assert recent["resultCounts"]["correct"] == 1
