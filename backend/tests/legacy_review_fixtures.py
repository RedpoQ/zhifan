"""Explicit pre-retirement fixtures; never enable the retired write path."""
from __future__ import annotations

from pathlib import Path
import json

from app.services.answer_service import submission_fingerprint
from app.storage import database, insert_answer_attempt, insert_review_task, insert_review_validation_attempt


def snapshot(db_path: Path | str) -> dict[str, list[tuple]]:
    """Compare every column in every business table, including evidence snapshots."""
    with database.get_connection(db_path) as conn:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        return {table: sorted([tuple(row) for row in conn.execute(f'SELECT * FROM "{table}"')], key=repr)
                for table in tables}


def seed_task(conn, weakness_id: str, *, task_id: str | None = None, status: str = "pending",
              created_at: str | None = None) -> str:
    # 队列退役后，测试所需历史任务必须显式构造，不能依赖业务写入自动创建。
    # `created_at` 只用于需要固定时间戳的读取测试（如回忆投影的排序）；不传时保持旧行为。
    weakness = conn.execute("SELECT * FROM weakness_items WHERE id = ?", (weakness_id,)).fetchone()
    assert weakness is not None
    task_id = task_id or f"historical-task-{weakness_id}"
    insert_review_task(conn, id=task_id, weakness_item_id=weakness_id,
                       document_id=weakness["document_id"], learning_unit_id=weakness["learning_unit_id"],
                       question_id=weakness["question_id"], source_attempt_id=weakness["attempt_id"],
                       action_type="review_learning_unit", status=status,
                       created_at=created_at or weakness["created_at"])
    return task_id


def seed_validation(db_path, task_id, *, answer="正确", key="historical-validation", result="correct", action="answer", context=None):
    # 只种下冻结前已提交的事实，用公开重放入口验证旧结果，绝不调用新验证写入。
    with database.get_connection(db_path) as conn:
        task = conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task_id,)).fetchone()
        attempt_id = f"{task_id}-{key}"
        timestamp = "2026-07-21T00:00:00+00:00"
        insert_answer_attempt(conn, id=attempt_id, question_id=task["question_id"], user_answer=answer,
                              result=result, missing_points_json="[]", error_reason="", source_refs_json="[]", created_at=timestamp,
                              observation_context_json=json.dumps(context) if context is not None else None)
        insert_review_validation_attempt(conn, answer_attempt_id=attempt_id, review_task_id=task_id,
                                         idempotency_key=key, request_fingerprint=submission_fingerprint(answer, {}, action),
                                         result=result, created_at=timestamp)
        status = "awaiting_validation" if result == "unknown" and context and context.get("formatVersion") == 2 else ("validated" if result == "correct" else "pending")
        conn.execute("UPDATE review_tasks SET status=?, validation_attempt_id=?, validation_count=validation_count+1, validation_result=?, validated_at=? WHERE id=?",
                     (status, attempt_id, result, timestamp, task_id))
        if result != "unknown":
            conn.execute("UPDATE weakness_items SET review_status=? WHERE id=?", (status, task["weakness_item_id"]))
        conn.commit()
    return attempt_id


def seed_unknown_validation(db_path, task_id, *, answer, key, action="answer"):
    """冻结前开放题/skip 的未知结果，不伪装为当前评分结果。"""
    from app.storage.history import observation_context
    with database.get_connection(db_path) as conn:
        question = conn.execute("SELECT q.* FROM questions q JOIN review_tasks t ON t.question_id=q.id WHERE t.id=?", (task_id,)).fetchone()
        instrument = json.loads(question["instrument_snapshot_json"])
    context = observation_context(instrument, legacy=False, familiar=True)
    context.update(observationKind="skip" if action == "skip" else "unknown", criterionApplicable=False,
                   scorerRan=False, performanceResult=None, provenance="review_validation_api",
                   scorer={"identity": None, "version": None}, rawSubmission={"action": action, "answer": answer})
    return seed_validation(db_path, task_id, answer=answer, key=key, result="unknown", action=action, context=context)
