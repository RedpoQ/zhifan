"""answer_service 答案判定与未掌握点记录测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.model_support import JudgmentStubModel, use_stub_model

from app.services.answer_service import _judge_answer, is_locally_judgeable_question, submit_answer
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.services.question_service import (
    generate_questions_for_learning_unit,
    save_questions,
)
from app.storage import database, init_database, insert_chunks, insert_document, insert_question
from app.storage.repositories import list_answer_attempts, list_questions, list_weakness_items


@pytest.fixture(autouse=True)
def _stub_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about persistence/answer flow, not model availability."""
    use_stub_model(monkeypatch, JudgmentStubModel())


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test.sqlite3"
    init_database(db_path)
    return db_path


def _seed_full(db_path: Path) -> str:
    """Seed document + chunks + learning units + questions, return first question id."""
    from datetime import UTC, datetime

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    doc_id = "doc-001"
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=doc_id,
            title="测试文档",
            file_name="test.pdf",
            file_path="/tmp/test.pdf",
            page_count=3,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{doc_id}-chunk-0001",
                    "document_id": doc_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。注意不要混淆两者。",
                    "token_count": 40,
                    "created_at": timestamp,
                },
            ],
        )
        conn.commit()

    units = generate_learning_units_for_document(doc_id, db_path=db_path, chunks_per_unit=1)
    save_learning_units(doc_id, units, db_path=db_path)

    questions = generate_questions_for_learning_unit(units[0].id, db_path=db_path)
    save_questions(questions, db_path=db_path)

    return questions[0].id


def _ensure_second_question(db_path: Path, first_question_id: str) -> list[str]:
    from datetime import UTC, datetime

    with database.get_connection(db_path) as conn:
        first_question = conn.execute(
            "SELECT * FROM questions WHERE id = ?;",
            (first_question_id,),
        ).fetchone()
        question_rows = [row for row in list_questions(conn, first_question["learning_unit_id"]) if row['type'] == 'judgment']
        if len(question_rows) >= 2:
            return [row["id"] for row in question_rows[:2]]

        second_question_id = f"{first_question['learning_unit_id']}-q-extra"
        timestamp = datetime.now(UTC).isoformat(timespec="seconds")
        insert_question(
            conn,
            id=second_question_id,
            learning_unit_id=first_question["learning_unit_id"],
            type="judgment",
            stem="命题：概念 B 与概念 A 是不同的理论框架。请只输入“正确”或“错误”。",
            answer="正确",
            explanation="标准要点：概念 B 与概念 A 有重要区别",
            source_refs_json=first_question["source_refs_json"],
            difficulty=None,
            created_at=timestamp,
        )
        conn.commit()

    return [first_question_id, second_question_id]


def test_judge_answer_correct() -> None:
    judgment = _judge_answer(
        "概念 A 是指某种特定的理论框架",
        "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。",
    )
    assert judgment.result == "correct"


def test_judge_answer_partial() -> None:
    judgment = _judge_answer(
        "概念 A 是一种理论",
        "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。注意不要混淆两者。",
    )
    assert judgment.result in ("partial", "wrong")


def test_judge_answer_wrong() -> None:
    judgment = _judge_answer(
        "完全无关的答案",
        "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。",
    )
    assert judgment.result == "wrong"
    assert judgment.missing_points


def test_judge_answer_empty() -> None:
    judgment = _judge_answer("", "标准答案")
    assert judgment.result == "unknown"


def test_submit_answer_correct(db: Path) -> None:
    q_id = _seed_full(db)
    # 获取标准答案
    with database.get_connection(db) as conn:
        from app.storage.repositories import get_question
        q = get_question(conn, q_id)

    result = submit_answer(q_id, q["answer"], db_path=db)
    assert result is not None
    assert result.result == "correct"
    assert result.weakness_item_id is None


def test_submit_answer_wrong_creates_weakness(db: Path) -> None:
    q_id = _seed_full(db)
    result = submit_answer(q_id, "完全不相关的回答", db_path=db)
    assert result is not None
    assert result.result == "wrong"
    assert result.weakness_item_id is not None

    # 验证 weakness item 已写入
    from app.storage.repositories import get_weakness_item
    with database.get_connection(db) as conn:
        wi = get_weakness_item(conn, result.weakness_item_id)
    assert wi is not None
    assert wi["question_id"] == q_id
    assert wi["review_status"] == "pending"


def test_submit_answer_repeated_wrong_reuses_existing_weakness(db: Path) -> None:
    q_id = _seed_full(db)

    first = submit_answer(q_id, "第一次错误回答", db_path=db)
    second = submit_answer(q_id, "第二次错误回答", db_path=db)

    assert first is not None
    assert second is not None
    assert first.result == "wrong"
    assert second.result == "wrong"
    assert first.weakness_item_id is not None
    assert second.weakness_item_id == first.weakness_item_id

    with database.get_connection(db) as conn:
        attempts = list_answer_attempts(conn, q_id)
        weakness_items = list_weakness_items(conn, "doc-001")

    assert len(attempts) == 2
    assert len(weakness_items) == 1
    assert weakness_items[0]["attempt_id"] == second.attempt_id


def test_submit_answer_wrong_for_different_questions_creates_multiple_weakness_items(db: Path) -> None:
    q_id = _seed_full(db)
    question_ids = _ensure_second_question(db, q_id)

    submit_answer(question_ids[0], "第一个问题错误回答", db_path=db)
    submit_answer(question_ids[1], "第二个问题错误回答", db_path=db)

    with database.get_connection(db) as conn:
        weakness_items = list_weakness_items(conn, "doc-001")

    assert len(weakness_items) == 2
    assert {item["question_id"] for item in weakness_items} == set(question_ids)


def test_submit_answer_nonexistent(db: Path) -> None:
    result = submit_answer("nonexistent", "答案", db_path=db)
    assert result is None


# ---------------------------------------------------------------------------
# Hint dependency: its own weakness evidence class, never a failed criterion
# ---------------------------------------------------------------------------


def test_hint_used_records_a_hint_dependency_weakness_without_claiming_failure(
    db: Path,
) -> None:
    from app.services.answer_service import (
        HINT_DEPENDENCY_ERROR_REASON,
        HINT_DEPENDENCY_MISSING_POINT,
    )

    q_id = _seed_full(db)
    with database.get_connection(db) as conn:
        from app.storage.repositories import get_question

        standard = get_question(conn, q_id)["answer"]

    result = submit_answer(q_id, standard, hint_used=True, db_path=db)
    assert result is not None
    # Reading a hint is not an answer failure: the Attempt keeps the verdict.
    assert result.result == "correct"
    assert result.weakness_item_id is not None

    with database.get_connection(db) as conn:
        from app.storage.repositories import get_weakness_item

        weakness = get_weakness_item(conn, result.weakness_item_id)
        attempts = list_answer_attempts(conn, q_id)

    assert attempts[0]["result"] == "correct"
    assert weakness["missing_point"] == HINT_DEPENDENCY_MISSING_POINT
    assert weakness["error_reason"] == HINT_DEPENDENCY_ERROR_REASON
    assert weakness["review_status"] == "pending"
    assert weakness["attempt_id"] == result.attempt_id


def test_hint_dependency_replay_returns_the_same_weakness_without_a_new_attempt(
    db: Path,
) -> None:
    q_id = _seed_full(db)
    with database.get_connection(db) as conn:
        from app.storage.repositories import get_question

        standard = get_question(conn, q_id)["answer"]

    first = submit_answer(
        q_id, standard, hint_used=True, idempotency_key="openui:art_x:r1:q1", db_path=db
    )
    second = submit_answer(
        q_id, standard, hint_used=True, idempotency_key="openui:art_x:r1:q1", db_path=db
    )

    assert first is not None
    assert second is not None
    assert second.replayed is True
    assert second.weakness_item_id == first.weakness_item_id

    with database.get_connection(db) as conn:
        attempts = list_answer_attempts(conn, q_id)
        weakness_items = list_weakness_items(conn, "doc-001")

    assert len(attempts) == 1
    assert len(weakness_items) == 1


def test_a_failed_criterion_keeps_its_own_weakness_when_a_hint_was_used(db: Path) -> None:
    from app.services.answer_service import HINT_DEPENDENCY_MISSING_POINT

    q_id = _seed_full(db)
    result = submit_answer(q_id, "完全不相关的回答", hint_used=True, db_path=db)

    assert result is not None
    assert result.result == "wrong"
    with database.get_connection(db) as conn:
        weakness_items = list_weakness_items(conn, "doc-001")

    assert len(weakness_items) == 1
    assert weakness_items[0]["missing_point"] != HINT_DEPENDENCY_MISSING_POINT


def test_hint_dependency_never_overwrites_an_existing_failure_weakness(db: Path) -> None:
    from app.services.answer_service import HINT_DEPENDENCY_MISSING_POINT
    from app.storage.repositories import get_question, get_weakness_item

    q_id = _seed_full(db)
    with database.get_connection(db) as conn:
        standard = get_question(conn, q_id)["answer"]

    failed = submit_answer(q_id, "完全不相关的回答", db_path=db)
    assert failed is not None and failed.weakness_item_id is not None
    with database.get_connection(db) as conn:
        before = get_weakness_item(conn, failed.weakness_item_id)

    with_hint = submit_answer(q_id, standard, hint_used=True, db_path=db)
    assert with_hint is not None
    assert with_hint.result == "correct"
    # The older failure is the stronger statement: its evidence is preserved.
    assert with_hint.weakness_item_id == failed.weakness_item_id
    assert with_hint.weakness_evidence == "preserved_failed_criterion"

    with database.get_connection(db) as conn:
        after = get_weakness_item(conn, failed.weakness_item_id)

    assert after["missing_point"] == before["missing_point"]
    assert after["error_reason"] == before["error_reason"]
    assert after["attempt_id"] == before["attempt_id"]
    assert after["missing_point"] != HINT_DEPENDENCY_MISSING_POINT
    # It is queued to look at again, but its text is not rewritten.
    assert after["review_status"] == "pending"


def test_the_same_key_with_a_different_hint_flag_is_a_conflict(db: Path) -> None:
    from app.services.answer_service import AnswerIdempotencyConflict

    q_id = _seed_full(db)
    submit_answer(q_id, "同一个回答", idempotency_key="key-1", db_path=db)

    with pytest.raises(AnswerIdempotencyConflict):
        submit_answer(q_id, "同一个回答", hint_used=True, idempotency_key="key-1", db_path=db)


def test_hint_only_evidence_writes_an_explicitly_unmeasured_attempt(db: Path) -> None:
    import json as _json

    from app.services.answer_service import (
        HINT_DEPENDENCY_MISSING_POINT,
        record_hint_only_evidence,
    )

    q_id = _seed_full(db)
    result = record_hint_only_evidence(
        q_id, "choice:1", idempotency_key="openui-hint:art_x:r1:q1", db_path=db
    )

    assert result is not None
    # No verdict is invented: nothing was measured, and the record says so.
    assert result.result == "unknown"
    assert result.weakness_item_id is not None
    assert result.weakness_evidence == "hint_dependency"

    with database.get_connection(db) as conn:
        attempts = list_answer_attempts(conn, q_id)
        weakness_items = list_weakness_items(conn, "doc-001")

    assert len(attempts) == 1
    assert attempts[0]["result"] == "unknown"
    assert attempts[0]["missing_points_json"] == "[]"
    context = _json.loads(attempts[0]["observation_context_json"])
    assert context["observationKind"] == "unknown"
    assert context["criterionApplicable"] is False
    assert context["scorerRan"] is False
    assert "hint_evidence_only" in context["limitations"]
    assert len(weakness_items) == 1
    assert weakness_items[0]["missing_point"] == HINT_DEPENDENCY_MISSING_POINT


def test_hint_only_evidence_replays_without_a_second_attempt(db: Path) -> None:
    from app.services.answer_service import record_hint_only_evidence

    q_id = _seed_full(db)
    first = record_hint_only_evidence(
        q_id, "choice:1", idempotency_key="openui-hint:art_x:r1:q1", db_path=db
    )
    second = record_hint_only_evidence(
        q_id, "choice:1", idempotency_key="openui-hint:art_x:r1:q1", db_path=db
    )

    assert first is not None
    assert second is not None
    assert second.replayed is True
    assert second.attempt_id == first.attempt_id
    assert second.weakness_item_id == first.weakness_item_id

    with database.get_connection(db) as conn:
        assert len(list_answer_attempts(conn, q_id)) == 1
        assert len(list_weakness_items(conn, "doc-001")) == 1


# ---------------------------------------------------------------------------
# Which class each weakness row is evidence of (``weakness_items.evidence_type``)
# ---------------------------------------------------------------------------


def test_a_failed_criterion_row_states_that_it_is_one(db: Path) -> None:
    q_id = _seed_full(db)

    result = submit_answer(q_id, "完全不相关的回答", db_path=db)

    assert result is not None and result.weakness_item_id is not None
    with database.get_connection(db) as conn:
        row = conn.execute(
            "SELECT evidence_type FROM weakness_items WHERE id = ?;", (result.weakness_item_id,)
        ).fetchone()
    assert row["evidence_type"] == "failed_criterion"


def test_a_hint_dependency_row_states_that_it_is_one(db: Path) -> None:
    from app.storage.repositories import get_question

    q_id = _seed_full(db)
    with database.get_connection(db) as conn:
        standard = get_question(conn, q_id)["answer"]

    result = submit_answer(q_id, standard, hint_used=True, db_path=db)

    assert result is not None and result.weakness_item_id is not None
    with database.get_connection(db) as conn:
        row = conn.execute(
            "SELECT evidence_type FROM weakness_items WHERE id = ?;", (result.weakness_item_id,)
        ).fetchone()
    assert row["evidence_type"] == "hint_dependency"


def test_a_preserved_failure_keeps_its_own_class(db: Path) -> None:
    from app.storage.repositories import get_question

    q_id = _seed_full(db)
    with database.get_connection(db) as conn:
        standard = get_question(conn, q_id)["answer"]

    failed = submit_answer(q_id, "完全不相关的回答", db_path=db)
    assert failed is not None and failed.weakness_item_id is not None
    hinted = submit_answer(q_id, standard, hint_used=True, db_path=db)

    assert hinted is not None
    assert hinted.weakness_evidence == "preserved_failed_criterion"
    with database.get_connection(db) as conn:
        row = conn.execute(
            "SELECT evidence_type, missing_point FROM weakness_items WHERE id = ?;",
            (failed.weakness_item_id,),
        ).fetchone()
    assert row["evidence_type"] == "failed_criterion"
    assert row["missing_point"] != "作答前依赖提示，未独立回忆该要点。"


def test_a_legacy_row_without_a_class_is_read_by_its_statement(db: Path) -> None:
    """Pre-0019 rows keep ``NULL``; readers classify them by the old sentence rule."""
    from app.services.answer_service import (
        HINT_DEPENDENCY_ERROR_REASON,
        HINT_DEPENDENCY_MISSING_POINT,
        _evidence_of,
    )

    assert _evidence_of({"missing_point": HINT_DEPENDENCY_MISSING_POINT}) == "hint_dependency"
    assert _evidence_of({"missing_point": "别的缺失点"}) == "failed_criterion"
    assert _evidence_of({"missing_point": HINT_DEPENDENCY_MISSING_POINT, "evidence_type": None}) == (
        "hint_dependency"
    )
    assert _evidence_of({"missing_point": "别的缺失点", "evidence_type": "hint_dependency"}) == (
        "hint_dependency"
    )

    # A legacy hint row is recognised without a column, and the next refresh
    # states its class. Nothing is backfilled before that.
    q_id = _seed_full(db)
    from app.storage.repositories import get_question

    with database.get_connection(db) as conn:
        standard = get_question(conn, q_id)["answer"]

    first = submit_answer(q_id, standard, hint_used=True, db_path=db)
    assert first is not None and first.weakness_item_id is not None
    with database.get_connection(db) as conn:
        conn.execute("UPDATE weakness_items SET evidence_type = NULL")
        conn.commit()

    second = submit_answer(q_id, standard, hint_used=True, db_path=db)
    assert second is not None
    assert second.weakness_evidence == "hint_dependency"
    with database.get_connection(db) as conn:
        row = conn.execute(
            "SELECT evidence_type, missing_point, error_reason FROM weakness_items WHERE id = ?;",
            (first.weakness_item_id,),
        ).fetchone()
    assert row["missing_point"] == HINT_DEPENDENCY_MISSING_POINT
    assert row["error_reason"] == HINT_DEPENDENCY_ERROR_REASON
    assert row["evidence_type"] == "hint_dependency"


def test_a_question_without_a_learner_text_contract_is_not_locally_judgeable() -> None:
    contractless = {
        "type": "concept_recall",
        "stem": "回忆并写出这一定义。",
        "answer": "   ",
        "evaluation_json": '{"identity": "source_bound_recall_v1"}',
    }

    assert is_locally_judgeable_question(contractless) is False
