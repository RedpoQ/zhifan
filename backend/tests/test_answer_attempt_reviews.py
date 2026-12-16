"""A09: append-only AnswerAttempt reviews with explicit derived-state impact."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.answer_review_service import (
    AnswerReviewConflict,
    AnswerReviewNotFound,
    AnswerReviewValidationError,
    append_attempt_review,
    get_attempt_review_projection,
)
from app.services.answer_service import submit_answer
from app.storage import (
    database,
    init_database,
    insert_document,
    insert_learning_unit,
    insert_question,
)
from app.storage import migrations
from app.storage.migrations import m0853_answer_attempt_reviews as m0853

client = TestClient(app)
TIMESTAMP = "2026-12-16T00:00:00+00:00"


@pytest.fixture(autouse=True)
def _isolated_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)


def _db_path() -> Path:
    return database.get_default_database_path()


def _seed_question(
    db_path: Path,
    *,
    document_id: str,
    question_id: str,
    standard_answer: str = "正确",
    stem: str = (
        "命题：先分解再合并与先合并再分解是两种同样有效的解法。"
        "请只输入“正确”或“错误”。"
    ),
) -> tuple[str, str]:
    unit_id = f"unit-{document_id}"
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="争议与复核资料",
            file_name="review.md",
            file_path="/tmp/review.md",
            page_count=1,
            status="ready",
            created_at=TIMESTAMP,
            updated_at=TIMESTAMP,
            current_content_revision_id="rev-1",
        )
        insert_learning_unit(
            conn,
            id=unit_id,
            document_id=document_id,
            title="复核单元",
            summary="摘要",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=TIMESTAMP,
            updated_at=TIMESTAMP,
            content_revision_id="rev-1",
        )
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="judgment",
            stem=stem,
            answer=standard_answer,
            explanation="说明有效解法。",
            source_refs_json="[]",
            difficulty=None,
            created_at=TIMESTAMP,
        )
        conn.commit()
    return document_id, unit_id


def _submit(db_path: Path, question_id: str, answer: str) -> str:
    result = submit_answer(question_id, answer, db_path=db_path)
    assert result is not None
    return result.attempt_id


def _table_rows(db_path: Path, table: str) -> list[tuple[object, ...]]:
    with closing(database.get_readonly_connection(db_path)) as conn:
        return sorted(
            [tuple(row) for row in conn.execute(f'SELECT * FROM "{table}"')],
            key=repr,
        )


def _all_rows_except(db_path: Path, excluded: str) -> dict[str, list[tuple[object, ...]]]:
    with closing(database.get_readonly_connection(db_path)) as conn:
        tables = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
            if row[0] != excluded
        ]
    return {table: _table_rows(db_path, table) for table in tables}


def test_migration_0853_creates_append_only_review_table_under_ledger() -> None:
    db_path = _db_path()
    with closing(database.get_readonly_connection(db_path)) as conn:
        versions = [
            str(row["version"])
            for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]
        columns = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(answer_attempt_reviews)")
        }
        indexes = {
            str(row["name"])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' "
                "AND tbl_name = 'answer_attempt_reviews'"
            )
        }

    assert m0853.MIGRATION.version == "0853_answer_attempt_reviews"
    assert m0853.TABLES == ("answer_attempt_reviews",)
    assert "0853_answer_attempt_reviews" in versions
    assert versions == list(migrations.baseline_and_steps())
    assert "answer_attempt_reviews" in migrations.created_tables()
    assert columns == {
        "id",
        "attempt_id",
        "original_result",
        "original_judgment_json",
        "verdict",
        "reason",
        "derived_state_impact_json",
        "idempotency_key",
        "request_fingerprint",
        "created_at",
    }
    assert "idx_answer_attempt_reviews_attempt" in indexes


def test_ambiguous_and_two_valid_solutions_keep_original_answer_and_judgment() -> None:
    db_path = _db_path()
    document_a, _ = _seed_question(
        db_path,
        document_id="doc-review-a",
        question_id="q-review-a",
    )
    _seed_question(
        db_path,
        document_id="doc-review-b",
        question_id="q-review-b",
        stem=(
            "命题：直接代入与换元后代入是两种同样有效的解法。"
            "请只输入“正确”或“错误”。"
        ),
    )
    attempt_a = _submit(db_path, "q-review-a", "错误")
    attempt_b = _submit(db_path, "q-review-b", "错误")
    attempt_c = _submit(db_path, "q-review-a", "正确")

    before_attempt_a = _table_rows(db_path, "answer_attempts")
    before_question_a = {
        tuple(row)
        for row in database.get_readonly_connection(db_path).execute(
            "SELECT id, stem, answer, explanation FROM questions WHERE id = 'q-review-a'"
        )
    }
    review_a = append_attempt_review(
        attempt_a,
        verdict="ambiguous",
        reason="题目有两种有效解法：先分解再合并与先合并再分解均成立。",
        idempotency_key="review-a-ambiguous",
        db_path=db_path,
        now=datetime(2026, 12, 16, 1, 0, tzinfo=UTC),
    )
    review_b = append_attempt_review(
        attempt_b,
        verdict="overturned",
        reason="换元后代入也是有效解法，原判只匹配单一标准解法，故原判有误。",
        idempotency_key="review-b-overturned",
        db_path=db_path,
        now=datetime(2026, 12, 16, 1, 1, tzinfo=UTC),
    )
    review_c = append_attempt_review(
        attempt_c,
        verdict="upheld",
        reason="原判正确，复核维持原判。",
        idempotency_key="review-c-upheld",
        db_path=db_path,
        now=datetime(2026, 12, 16, 1, 2, tzinfo=UTC),
    )

    assert review_a.original_result == "wrong"
    assert review_a.original_judgment["result"] == "wrong"
    assert review_b.verdict == "overturned"
    assert review_c.verdict == "upheld"
    assert _table_rows(db_path, "answer_attempts") == before_attempt_a
    with closing(database.get_readonly_connection(db_path)) as conn:
        after_question_a = {
            tuple(row)
            for row in conn.execute(
                "SELECT id, stem, answer, explanation FROM questions "
                "WHERE id = 'q-review-a'"
            )
        }
        attempt_row = conn.execute(
            "SELECT * FROM answer_attempts WHERE id = ?;", (attempt_a,)
        ).fetchone()
        question_row = conn.execute(
            "SELECT * FROM questions WHERE id = 'q-review-a';"
        ).fetchone()
    assert after_question_a == before_question_a
    assert attempt_row["user_answer"] == "错误"
    assert attempt_row["result"] == "wrong"
    assert question_row["stem"] == (
        "命题：先分解再合并与先合并再分解是两种同样有效的解法。"
        "请只输入“正确”或“错误”。"
    )
    assert question_row["answer"] == "正确"

    projection_a = get_attempt_review_projection(attempt_a, db_path=db_path)
    assert projection_a["latestReview"]["verdict"] == "ambiguous"
    assert projection_a["latestReview"]["originalResult"] == "wrong"
    assert projection_a["latestReview"]["originalJudgment"]["result"] == "wrong"
    assert len(projection_a["reviews"]) == 1
    assert review_a.derived_state_impact["retroactive"] is False
    assert review_a.derived_state_impact["policy"] == "overlay_explanation"


def test_multiple_reviews_append_latest_projection_and_keep_history() -> None:
    db_path = _db_path()
    _seed_question(
        db_path, document_id="doc-review-multi", question_id="q-review-multi"
    )
    attempt_id = _submit(db_path, "q-review-multi", "错误")

    first = append_attempt_review(
        attempt_id,
        verdict="upheld",
        reason="第一次复核维持原判。",
        idempotency_key="key-first",
        db_path=db_path,
        now=datetime(2026, 12, 16, 2, 0, tzinfo=UTC),
    )
    second = append_attempt_review(
        attempt_id,
        verdict="ambiguous",
        reason="第二次复核确认题目有两种有效解法。",
        idempotency_key="key-second",
        db_path=db_path,
        now=datetime(2026, 12, 16, 2, 1, tzinfo=UTC),
    )
    projection = get_attempt_review_projection(attempt_id, db_path=db_path)

    assert first.id != second.id
    assert projection["latestReview"]["id"] == second.id
    assert projection["latestReview"]["verdict"] == "ambiguous"
    assert [item["id"] for item in projection["reviews"]] == [second.id, first.id]
    assert {item["idempotencyKey"] for item in projection["reviews"]} == {
        "key-first",
        "key-second",
    }
    assert _table_rows(db_path, "answer_attempts")[0][-1] is not None


def test_replay_returns_original_review_without_retroactive_writes() -> None:
    db_path = _db_path()
    _seed_question(
        db_path, document_id="doc-review-replay", question_id="q-review-replay"
    )
    attempt_id = _submit(db_path, "q-review-replay", "错误")
    first = append_attempt_review(
        attempt_id,
        verdict="ambiguous",
        reason="题目存在两种有效解法。",
        idempotency_key="replay-key",
        db_path=db_path,
    )
    rows_before = _table_rows(db_path, "answer_attempt_reviews")
    tables_before = _all_rows_except(db_path, "answer_attempt_reviews")

    replay = append_attempt_review(
        attempt_id,
        verdict="ambiguous",
        reason="题目存在两种有效解法。",
        idempotency_key="replay-key",
        db_path=db_path,
    )
    rows_after = _table_rows(db_path, "answer_attempt_reviews")
    tables_after = _all_rows_except(db_path, "answer_attempt_reviews")

    assert replay.replayed is True
    assert replay.id == first.id
    assert rows_after == rows_before
    assert tables_after == tables_before

    with pytest.raises(AnswerReviewConflict):
        append_attempt_review(
            attempt_id,
            verdict="overturned",
            reason="同一幂等键不能写不同结论。",
            idempotency_key="replay-key",
            db_path=db_path,
        )
    assert _table_rows(db_path, "answer_attempt_reviews") == rows_before


def test_review_records_derived_state_impact_and_does_not_touch_owners() -> None:
    db_path = _db_path()
    _seed_question(
        db_path, document_id="doc-review-impact", question_id="q-review-impact"
    )
    attempt_id = _submit(db_path, "q-review-impact", "错误")
    tables_before = _all_rows_except(db_path, "answer_attempt_reviews")

    review = append_attempt_review(
        attempt_id,
        verdict="overturned",
        reason="复核认定第二种解法同样有效，原判应被覆盖层标明有误。",
        idempotency_key="impact-key",
        db_path=db_path,
    )

    assert _all_rows_except(db_path, "answer_attempt_reviews") == tables_before
    impact = review.derived_state_impact
    assert impact["retroactive"] is False
    assert impact["policy"] == "overlay_explanation"
    assert impact["whyNotRetroactive"]
    assert impact["followUpImpact"]
    by_state = {item["state"]: item for item in impact["affectedStates"]}
    assert set(by_state) == {"review_schedule", "weakness", "evidence"}
    assert by_state["review_schedule"]["present"] is True
    assert by_state["review_schedule"]["fsrsHistoryRows"] >= 1
    assert by_state["review_schedule"]["cardIds"]
    assert by_state["weakness"]["present"] is True
    assert by_state["weakness"]["weaknessItemIds"]
    assert by_state["weakness"]["referencingAttemptItemIds"]
    assert by_state["evidence"]["present"] is True


def test_review_rows_reject_replace_update_and_delete() -> None:
    db_path = _db_path()
    _seed_question(
        db_path, document_id="doc-review-immutable", question_id="q-review-immutable"
    )
    attempt_id = _submit(db_path, "q-review-immutable", "错误")
    review = append_attempt_review(
        attempt_id,
        verdict="ambiguous",
        reason="题目存在两种有效解法。",
        idempotency_key="immutable-key",
        db_path=db_path,
    )
    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE answer_attempt_reviews SET verdict = 'upheld' WHERE id = ?",
                (review.id,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "DELETE FROM answer_attempt_reviews WHERE id = ?", (review.id,)
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT OR REPLACE INTO answer_attempt_reviews "
                "(id, attempt_id, original_result, original_judgment_json, verdict, "
                "reason, derived_state_impact_json, idempotency_key, "
                "request_fingerprint, created_at) VALUES "
                "(?, ?, 'wrong', '{}', 'upheld', '替换', '{}', 'replace-key', 'fp', ?)",
                (review.id, attempt_id, TIMESTAMP),
            )
        conn.commit()
    assert len(_table_rows(db_path, "answer_attempt_reviews")) == 1


def test_validation_and_missing_attempt_errors() -> None:
    db_path = _db_path()
    _seed_question(
        db_path, document_id="doc-review-errors", question_id="q-review-errors"
    )
    attempt_id = _submit(db_path, "q-review-errors", "错误")

    with pytest.raises(AnswerReviewValidationError):
        append_attempt_review(
            attempt_id,
            verdict="dismissed",
            reason="无效结论",
            idempotency_key="bad-verdict",
            db_path=db_path,
        )
    with pytest.raises(AnswerReviewValidationError):
        append_attempt_review(
            attempt_id,
            verdict="ambiguous",
            reason="   ",
            idempotency_key="blank-reason",
            db_path=db_path,
        )
    with pytest.raises(AnswerReviewValidationError):
        append_attempt_review(
            attempt_id,
            verdict="ambiguous",
            reason="有效原因",
            idempotency_key="   ",
            db_path=db_path,
        )
    with pytest.raises(AnswerReviewNotFound):
        append_attempt_review(
            "attempt-missing",
            verdict="ambiguous",
            reason="有效原因",
            idempotency_key="missing-attempt",
            db_path=db_path,
        )
    with pytest.raises(AnswerReviewNotFound):
        append_attempt_review(
            attempt_id,
            verdict="ambiguous",
            reason="有效原因",
            idempotency_key="wrong-document",
            db_path=db_path,
            document_id="other-document",
        )
    assert _table_rows(db_path, "answer_attempt_reviews") == []


def test_history_api_projects_latest_review_with_original_answer_readable() -> None:
    db_path = _db_path()
    document_id, _ = _seed_question(
        db_path, document_id="doc-review-api", question_id="q-review-api"
    )
    attempt_id = _submit(db_path, "q-review-api", "错误")
    original_detail = client.get(
        f"/api/documents/{document_id}/history/{attempt_id}"
    )
    assert original_detail.status_code == 200
    assert original_detail.json()["rawAnswer"] == "错误"
    assert original_detail.json()["systemEvaluation"]["result"] == "wrong"

    created = client.post(
        f"/api/documents/{document_id}/history/{attempt_id}/reviews",
        json={
            "verdict": "ambiguous",
            "reason": "题目有两种有效解法。",
            "idempotencyKey": "api-key-1",
        },
    )
    assert created.status_code == 200
    body = created.json()
    assert body["verdict"] == "ambiguous"
    assert body["originalResult"] == "wrong"
    assert body["originalJudgment"]["result"] == "wrong"
    assert body["derivedStateImpact"]["retroactive"] is False
    assert body["replayed"] is False

    replay = client.post(
        f"/api/documents/{document_id}/history/{attempt_id}/reviews",
        json={
            "verdict": "ambiguous",
            "reason": "题目有两种有效解法。",
            "idempotencyKey": "api-key-1",
        },
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == body["id"]
    assert replay.json()["replayed"] is True

    conflict = client.post(
        f"/api/documents/{document_id}/history/{attempt_id}/reviews",
        json={
            "verdict": "upheld",
            "reason": "不同的复核结论。",
            "idempotencyKey": "api-key-1",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "REVIEW_IDEMPOTENCY_CONFLICT"

    blank = client.post(
        f"/api/documents/{document_id}/history/{attempt_id}/reviews",
        json={
            "verdict": "ambiguous",
            "reason": "   ",
            "idempotencyKey": "api-key-blank",
        },
    )
    assert blank.status_code == 422

    missing = client.post(
        f"/api/documents/{document_id}/history/attempt-missing/reviews",
        json={
            "verdict": "ambiguous",
            "reason": "有效原因",
            "idempotencyKey": "api-key-missing",
        },
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "ATTEMPT_NOT_FOUND"

    detail = client.get(f"/api/documents/{document_id}/history/{attempt_id}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["rawAnswer"] == "错误"
    assert detail_body["systemEvaluation"]["result"] == "wrong"
    assert detail_body["latestReview"]["id"] == body["id"]
    assert detail_body["latestReview"]["verdict"] == "ambiguous"
    assert len(detail_body["reviews"]) == 1
    assert detail_body["reviews"][0]["originalJudgment"]["result"] == "wrong"


def test_review_read_projection_is_readonly(tmp_path: Path) -> None:
    db_path = _db_path()
    _seed_question(
        db_path, document_id="doc-review-readonly", question_id="q-review-readonly"
    )
    attempt_id = _submit(db_path, "q-review-readonly", "错误")
    append_attempt_review(
        attempt_id,
        verdict="ambiguous",
        reason="题目有两种有效解法。",
        idempotency_key="readonly-key",
        db_path=db_path,
    )
    before = _table_rows(db_path, "answer_attempt_reviews")
    from tests.support.database_bytes import checkpointed_bytes

    bytes_before = checkpointed_bytes(db_path)
    projection = get_attempt_review_projection(attempt_id, db_path=db_path)
    assert projection["latestReview"]["verdict"] == "ambiguous"
    assert checkpointed_bytes(db_path) == bytes_before
    assert _table_rows(db_path, "answer_attempt_reviews") == before
