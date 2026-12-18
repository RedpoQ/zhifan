"""#979: same-timestamp self-test batches keep one decision across attempt ids.

The batch order is unknown; the deterministic contract reports the determinable
range of consecutive wrong answers, uses only the proven lower bound for the
blockage review, and keeps explicitly ordered attempts exact.
"""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from itertools import permutations
from pathlib import Path

import pytest

from app.services import self_test_service
from app.services.agent import learning_state_attempts
from app.services.agent.bounded_projection import SNAPSHOT_READ_WINDOW
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import render_prompt
from app.services.agent.teaching_decision import (
    AttemptFact,
    TeachingSituation,
    decide_from_learning_context,
    decide_teaching,
    render_teaching_decision,
)
from app.services.answer_service import submit_answer_in_connection
from app.services.self_test_service import SelfTestError
from app.storage import database
from app.storage.repositories import insert_question

DAY1 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
MATERIAL = "液体的沸点随外界气压的降低而降低，气压升高时沸点随之升高。"
DOCUMENT_ID = "doc"
UNIT_ID = "u1"
ANSWERS = {"q1": "正确", "q2": "错误", "q3": "错误", "q4": "正确"}
WRONG_ANSWERS = {
    "q1": "错误",
    "q2": "正确",
    "q3": "正确",
    "q4": "错误",
    "q5": "错误",
    "q6": "错误",
}
STEMS = {
    "q1": "命题：纯水在标准大气压下的沸点是一百摄氏度。请只输入“正确”或“错误”。",
    "q2": "命题：高原上水的沸点与海平面相比是更高的。请只输入“正确”或“错误”。",
    "q3": "命题：液体沸点与外界气压完全无关。请只输入“正确”或“错误”。",
    "q4": "命题：增加外界气压会提高液体的沸点。请只输入“正确”或“错误”。",
    "q5": "命题：外界气压会改变液体的沸点。请只输入“正确”或“错误”。",
    "q6": "命题：低气压会降低水的沸点。请只输入“正确”或“错误”。",
}
COUNTED_TABLES = (
    "answer_attempts",
    "answer_attempt_idempotency",
    "weakness_items",
    "fsrs_cards",
    "fsrs_review_history",
    "release_review_attempts",
    "answer_attempt_reviews",
)


def _count(db_path: Path, table: str) -> int:
    with database.get_readonly_connection(db_path) as conn:
        return int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])


def _counts(db_path: Path) -> dict[str, int]:
    return {table: _count(db_path, table) for table in COUNTED_TABLES}


def _insert_judgment(conn, question_id: str, answer: str) -> None:
    insert_question(
        conn,
        id=question_id,
        learning_unit_id=UNIT_ID,
        type="judgment",
        stem=STEMS[question_id],
        answer=answer,
        explanation=MATERIAL,
        source_refs_json=json.dumps([{"chunkId": "chunk-1"}], ensure_ascii=False),
        difficulty=None,
        created_at=DAY1.isoformat(),
    )


def _seed_document_scope(conn, file_path: Path, answers: dict[str, str]) -> None:
    conn.execute(
        """INSERT INTO documents
           (id, title, file_name, file_path, status, current_content_revision_id,
            created_at, updated_at)
           VALUES (?, ?, ?, ?, 'ready', 'rev-1', ?, ?)""",
        (
            DOCUMENT_ID,
            "沸点与气压",
            "doc.pdf",
            str(file_path),
            DAY1.isoformat(),
            DAY1.isoformat(),
        ),
    )
    conn.execute(
        """INSERT INTO chunks
           (id, document_id, page_start, page_end, content, created_at)
           VALUES ('chunk-1', ?, 1, 1, ?, ?)""",
        (DOCUMENT_ID, MATERIAL, DAY1.isoformat()),
    )
    conn.execute(
        """INSERT INTO learning_units
           (id, document_id, title, summary, key_points_json, difficulties_json,
            source_refs_json, content_revision_id, status, created_at, updated_at)
           VALUES (?, ?, '沸点与气压', '比较不同气压下的沸点',
                   '["气压会改变液体沸点"]', '[]', ?, 'rev-1', 'active', ?, ?)""",
        (
            UNIT_ID,
            DOCUMENT_ID,
            json.dumps([{"chunkId": "chunk-1"}]),
            DAY1.isoformat(),
            DAY1.isoformat(),
        ),
    )
    for question_id, answer in answers.items():
        _insert_judgment(conn, question_id, answer)


def _new_database(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    database.init_database(path)
    return path


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    root.mkdir()
    path = _new_database(root / "index" / "zhifan.sqlite3")
    meta = {
        "documentId": DOCUMENT_ID,
        "contentRevisionId": "rev-1",
        "title": "沸点与气压",
        "fileName": "doc.pdf",
    }
    (root / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    (root / "chunks.jsonl").write_text(
        json.dumps(
            {**meta, "id": "chunk-1", "pageStart": 1, "pageEnd": 1, "content": MATERIAL}
        ),
        encoding="utf-8",
    )
    (root / "pages.jsonl").write_text(
        json.dumps({**meta, "id": "page-1", "pageNumber": 1, "text": MATERIAL}),
        encoding="utf-8",
    )
    with database.connection(path) as conn:
        _seed_document_scope(
            conn,
            root / "doc.pdf",
            {
                question_id: ANSWERS[question_id]
                for question_id in ("q1", "q2", "q3", "q4")
            },
        )
        conn.commit()
    return path


def _submit_self_test(db_path: Path, *, all_wrong: bool) -> tuple[str, dict]:
    created = self_test_service.create_self_test(
        scope_kind="document",
        scope_id=DOCUMENT_ID,
        db_path=db_path,
        duration_seconds=300,
        idempotency_key="create-1",
        now=DAY1,
    )
    test_id = created["id"]
    self_test_service.start_self_test(test_id, db_path=db_path, now=DAY1)
    items = {item["questionId"]: item["id"] for item in created["items"]}
    self_test_service.update_self_test_item(
        test_id,
        items["q1"],
        db_path=db_path,
        answer=WRONG_ANSWERS["q1"],
        now=DAY1 + timedelta(seconds=10),
    )
    self_test_service.update_self_test_item(
        test_id,
        items["q2"],
        db_path=db_path,
        answer=WRONG_ANSWERS["q2"],
        now=DAY1 + timedelta(seconds=20),
    )
    q3_answer = WRONG_ANSWERS["q3"] if all_wrong else ANSWERS["q3"]
    self_test_service.update_self_test_item(
        test_id,
        items["q3"],
        db_path=db_path,
        answer=q3_answer,
        now=DAY1 + timedelta(seconds=30),
    )
    submitted = self_test_service.submit_self_test(
        test_id,
        db_path=db_path,
        idempotency_key="submit-1",
        now=DAY1 + timedelta(seconds=120),
    )
    return test_id, submitted


def _context(db_path: Path) -> dict:
    context = resolve_learning_context(
        db_path=db_path,
        document_id=DOCUMENT_ID,
        learning_unit_id=UNIT_ID,
        snapshot_at=(DAY1 + timedelta(seconds=180)).isoformat(timespec="seconds"),
    )
    return deepcopy(context.to_wire())


def _reassign_ids(context: dict, mapping: dict[str, str]) -> dict:
    items = context["learningState"]["observed"]["recentAttempts"]["items"]
    for item in items:
        item["attemptId"] = mapping[item["questionId"]]
    return context


def _observe(context: dict) -> tuple[int, int, bool, str, str]:
    decision = decide_from_learning_context(
        context, learner_message="我接下来应该怎么学？"
    )
    block = render_teaching_decision(decision)
    prompt = render_prompt(user_input="我接下来应该怎么学？", learning_context=context)
    assert block in prompt
    performance = decision.performance
    return (
        performance.consecutive_wrong,
        performance.consecutive_wrong_max,
        performance.blockage.reviewed,
        block,
        json.dumps(performance.blockage.evidence, ensure_ascii=False),
    )


def _submit_at(
    db_path: Path, question_id: str, answer: str, timestamp: datetime
) -> None:
    with database.connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        result = submit_answer_in_connection(
            conn,
            question_id,
            answer,
            timestamp=timestamp.isoformat(timespec="seconds"),
            sync_weakness=False,
        )
        conn.commit()
    assert result is not None


def test_self_test_same_timestamp_mixed_batch_ignores_attempt_id_permutations(
    db_path: Path,
) -> None:
    before = _counts(db_path)
    test_id, submitted = _submit_self_test(db_path, all_wrong=False)
    assert submitted["replayed"] is False
    assert submitted["feedback"]["counts"]["wrong"] == 2
    assert submitted["feedback"]["counts"]["correct"] == 1
    assert submitted["feedback"]["counts"]["unanswered"] == 1
    after_submit = _counts(db_path)
    for table in (
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "release_review_attempts",
    ):
        assert after_submit[table] == before[table] == 0

    replay = self_test_service.submit_self_test(
        test_id,
        db_path=db_path,
        idempotency_key="submit-1",
        now=DAY1 + timedelta(seconds=150),
    )
    assert replay["replayed"] is True
    assert _counts(db_path) == after_submit
    with pytest.raises(SelfTestError) as conflict:
        self_test_service.submit_self_test(
            test_id,
            db_path=db_path,
            idempotency_key="submit-2",
            now=DAY1 + timedelta(seconds=160),
        )
    assert conflict.value.code == "SELF_TEST_ALREADY_SUBMITTED"
    assert _counts(db_path) == after_submit

    context = _context(db_path)
    items = context["learningState"]["observed"]["recentAttempts"]["items"]
    assert [item["questionId"] for item in items]
    assert len(items) == 3
    assert len({item["occurredAt"] for item in items}) == 1

    observations = []
    for perm in permutations(("a", "b", "c")):
        mapping = {
            "q1": f"attempt-{perm[0]}",
            "q2": f"attempt-{perm[1]}",
            "q3": f"attempt-{perm[2]}",
        }
        observations.append(_observe(_reassign_ids(deepcopy(context), mapping)))
    assert len(set(observations)) == 1
    minimum, maximum, reviewed, block, _ = observations[0]
    assert (minimum, maximum, reviewed) == (0, 2, False)
    assert "0–2" in block
    assert "先后未知" in block
    assert "受阻复核" not in block
    assert _counts(db_path) == after_submit


def test_self_test_same_timestamp_all_wrong_batch_is_exact_and_reviewed(
    db_path: Path,
) -> None:
    _submit_self_test(db_path, all_wrong=True)
    context = _context(db_path)
    items = context["learningState"]["observed"]["recentAttempts"]["items"]
    assert len(items) == 3
    assert len({item["occurredAt"] for item in items}) == 1

    observations = []
    for perm in permutations(("x", "y", "z")):
        mapping = {
            "q1": f"attempt-{perm[0]}",
            "q2": f"attempt-{perm[1]}",
            "q3": f"attempt-{perm[2]}",
        }
        observations.append(_observe(_reassign_ids(deepcopy(context), mapping)))
    assert len(set(observations)) == 1
    minimum, maximum, reviewed, block, evidence = observations[0]
    assert (minimum, maximum, reviewed) == (3, 3, True)
    assert "连续判错 3 次" in block
    assert "受阻复核" in block
    assert "连续判错 3 次" in evidence


@pytest.mark.parametrize(
    ("results", "expected_min", "expected_max", "reviewed"),
    [
        (("wrong", "correct", "correct"), 0, 1, False),
        (("wrong", "unknown", "wrong"), 0, 2, False),
        (("wrong", "wrong", "wrong"), 3, 3, True),
        (("correct", "correct", "correct"), 0, 0, False),
    ],
)
def test_same_timestamp_batch_reports_determinable_streak_range(
    results: tuple[str, ...],
    expected_min: int,
    expected_max: int,
    reviewed: bool,
) -> None:
    attempts = tuple(
        AttemptFact(
            attempt_id=f"attempt-{index}",
            question_id=f"q-{index}",
            result=result,
            occurred_at="2026-01-01T12:00:00+00:00",
        )
        for index, result in enumerate(results)
    )
    decision = decide_teaching(TeachingSituation(attempts=attempts))
    performance = decision.performance
    block = render_teaching_decision(decision)
    assert (performance.consecutive_wrong, performance.consecutive_wrong_max) == (
        expected_min,
        expected_max,
    )
    assert performance.blockage.reviewed is reviewed
    if expected_max > expected_min:
        assert f"{expected_min}–{expected_max}" in block
        assert "先后未知" in block
    elif expected_min > 0:
        assert f"连续判错 {expected_min} 次" in block


def test_explicit_time_order_keeps_exact_consecutive_wrong() -> None:
    def attempt(attempt_id: str, result: str, second: int) -> AttemptFact:
        return AttemptFact(
            attempt_id=attempt_id,
            question_id=f"q-{attempt_id}",
            result=result,
            occurred_at=f"2026-01-01T12:00:0{second}+00:00",
        )

    wrong_wrong_correct = decide_teaching(
        TeachingSituation(
            attempts=(
                attempt("newest-correct", "correct", 3),
                attempt("oldest-wrong", "wrong", 1),
                attempt("middle-wrong", "wrong", 2),
            )
        )
    )
    assert wrong_wrong_correct.performance.consecutive_wrong == 0
    assert wrong_wrong_correct.performance.consecutive_wrong_max == 0
    assert wrong_wrong_correct.performance.blockage.reviewed is False
    assert "受阻复核" not in render_teaching_decision(wrong_wrong_correct)

    correct_wrong_wrong = decide_teaching(
        TeachingSituation(
            attempts=(
                attempt("oldest-correct", "correct", 1),
                attempt("newest-wrong", "wrong", 3),
                attempt("middle-wrong", "wrong", 2),
            )
        )
    )
    assert correct_wrong_wrong.performance.consecutive_wrong == 2
    assert correct_wrong_wrong.performance.consecutive_wrong_max == 2
    assert correct_wrong_wrong.performance.blockage.reviewed is True
    assert "受阻复核" in render_teaching_decision(correct_wrong_wrong)


def test_same_timestamp_hint_states_ignore_attempt_id_permutations() -> None:
    attempts = (
        AttemptFact(
            attempt_id="attempt-a",
            question_id="q-1",
            result="wrong",
            hint_state="shown",
            occurred_at="2026-01-01T12:00:00+00:00",
        ),
        AttemptFact(
            attempt_id="attempt-b",
            question_id="q-2",
            result="wrong",
            hint_state="unknown",
            occurred_at="2026-01-01T12:00:00+00:00",
        ),
        AttemptFact(
            attempt_id="attempt-c",
            question_id="q-3",
            result="correct",
            hint_state="not_recorded",
            occurred_at="2026-01-01T12:00:00+00:00",
        ),
    )
    observations = []
    for perm in permutations(("x", "y", "z")):
        renamed = tuple(
            AttemptFact(
                attempt_id=f"attempt-{perm[index]}",
                question_id=attempt.question_id,
                result=attempt.result,
                hint_state=attempt.hint_state,
                occurred_at=attempt.occurred_at,
            )
            for index, attempt in enumerate(attempts)
        )
        decision = decide_teaching(TeachingSituation(attempts=renamed))
        observations.append(
            (
                decision.performance.hint_states,
                decision.performance.consecutive_wrong,
                decision.performance.consecutive_wrong_max,
                render_teaching_decision(decision),
            )
        )
    assert len(set(observations)) == 1
    assert set(observations[0][0]) == {"not_recorded", "unknown", "shown"}


@pytest.mark.parametrize(
    ("answers", "expected_min", "reviewed"),
    [
        (("错误", "正确", "错误"), 0, False),
        (("正确", "正确", "正确"), 2, True),
    ],
)
def test_explicit_timestamps_through_unit_context(
    db_path: Path,
    answers: tuple[str, str, str],
    expected_min: int,
    reviewed: bool,
) -> None:
    for offset, (question_id, answer) in enumerate(
        zip(("q1", "q2", "q3"), answers, strict=True), start=1
    ):
        _submit_at(
            db_path,
            question_id,
            answer,
            DAY1 + timedelta(seconds=10 * offset),
        )
    context = _context(db_path)
    items = context["learningState"]["observed"]["recentAttempts"]["items"]
    assert len({item["occurredAt"] for item in items}) == 3
    decision = decide_from_learning_context(
        context, learner_message="我接下来应该怎么学？"
    )
    performance = decision.performance
    assert performance.consecutive_wrong == expected_min
    assert performance.consecutive_wrong_max == expected_min
    assert performance.blockage.reviewed is reviewed
    block = render_teaching_decision(decision)
    assert f"连续判错 {expected_min} 次" in block
    assert ("受阻复核" in block) is reviewed


def test_window_truncation_keeps_batch_bounds_honest(db_path: Path) -> None:
    with database.connection(db_path) as conn:
        for question_id in ("q5", "q6"):
            _insert_judgment(conn, question_id, "正确")
        conn.commit()
    shared = DAY1 + timedelta(seconds=300)
    for question_id in ("q1", "q2", "q3", "q4", "q5", "q6"):
        _submit_at(db_path, question_id, WRONG_ANSWERS[question_id], shared)

    context = _context(db_path)
    recent = context["learningState"]["observed"]["recentAttempts"]
    assert recent["count"] == 6
    assert recent["countComplete"] is True
    assert recent["omitted"] == 6 - len(recent["items"])
    assert recent["omitted"] >= 1
    assert recent["resultCounts"]["wrong"] == 6

    decision = decide_from_learning_context(
        context, learner_message="我接下来应该怎么学？"
    )
    performance = decision.performance
    assert performance.consecutive_wrong == 6
    assert performance.consecutive_wrong_max == 6
    assert performance.blockage.reviewed is True
    assert "连续判错 6 次" in render_teaching_decision(decision)

    db_path_mixed = _new_database(db_path.parent / "mixed.sqlite3")
    with database.connection(db_path_mixed) as conn:
        _seed_document_scope(
            conn,
            Path(db_path).parent.parent / "doc.pdf",
            dict.fromkeys(("q1", "q2", "q3", "q4", "q5", "q6"), "正确"),
        )
        conn.commit()
    for question_id in ("q1", "q2", "q3", "q4", "q5"):
        _submit_at(db_path_mixed, question_id, "错误", shared)
    _submit_at(db_path_mixed, "q6", "正确", shared)
    mixed = _context(db_path_mixed)
    mixed_recent = mixed["learningState"]["observed"]["recentAttempts"]
    assert mixed_recent["omitted"] >= 1
    assert mixed_recent["resultCounts"]["wrong"] == 5
    mixed_decision = decide_from_learning_context(
        mixed, learner_message="我接下来应该怎么学？"
    )
    assert mixed_decision.performance.consecutive_wrong == 0
    assert mixed_decision.performance.consecutive_wrong_max == 5
    assert mixed_decision.performance.blockage.reviewed is False
    assert "0–5" in render_teaching_decision(mixed_decision)


def test_recent_attempt_read_window_boundary_is_reported() -> None:
    def items(count: int) -> list[dict[str, object]]:
        return [
            {
                "attemptId": f"a-{index}",
                "questionId": f"q-{index}",
                "result": "wrong",
                "occurredAt": "2026-01-01T12:00:00+00:00",
            }
            for index in range(count)
        ]

    exact = learning_state_attempts._attempt_group(
        items(SNAPSHOT_READ_WINDOW),
        source="test",
        timestamp="2026-01-01T12:00:00+00:00",
        scope="selected learning unit",
        window_full=False,
        limit_chars=10_000,
        label="近期作答",
        max_items=learning_state_attempts.MAX_RECENT_ATTEMPT_ITEMS,
    )
    assert exact["count"] == SNAPSHOT_READ_WINDOW
    assert exact["countComplete"] is True
    over = learning_state_attempts._attempt_group(
        items(SNAPSHOT_READ_WINDOW + 1),
        source="test",
        timestamp="2026-01-01T12:00:00+00:00",
        scope="selected learning unit",
        window_full=False,
        limit_chars=10_000,
        label="近期作答",
        max_items=learning_state_attempts.MAX_RECENT_ATTEMPT_ITEMS,
    )
    assert over["count"] == SNAPSHOT_READ_WINDOW
    assert over["countComplete"] is False
