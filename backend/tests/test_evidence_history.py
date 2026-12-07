"""Slice 0A contracts exercised against real SQLite transactions and API flow."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event

import pytest

from tests.model_support import JudgmentStubModel, MultiTypeStubModel, use_stub_model
from fastapi.testclient import TestClient

from tests.legacy_review_fixtures import snapshot, seed_task, seed_validation
from app.main import app
from app.services import answer_service, document_ingestion, document_processor
from app.services import question_service, review_task_service, review_validation_service
from app.storage import database
from app.storage.history import SupersededScopeError, sidecar_directory
from app.storage.repositories import get_question, get_learning_unit, list_answer_attempts

client = TestClient(app)


@pytest.fixture(autouse=True)
def paths(tmp_path, monkeypatch):
    root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(database, "get_default_database_path", lambda: root / "index" / "zhifan.sqlite3")
    use_stub_model(monkeypatch, JudgmentStubModel())
    database.init_database(database.get_default_database_path())


def seed(*, task_status=None):
    response = client.post("/api/documents/upload", files={"file": (
        "retrieval.md", "# 主动回忆\n\n主动回忆是指学习者在没有提示的情况下尝试提取知识。主动回忆帮助识别遗漏并强化记忆。".encode(), "text/markdown")})
    assert response.status_code == 200, response.text
    doc = response.json()["documentId"]
    units = client.post(f"/api/documents/{doc}/generate-learning-units").json()["units"]
    lu = units[0]["id"]
    questions = client.post(f"/api/learning-units/{lu}/generate-questions")
    assert questions.status_code == 200, questions.text
    q = questions.json()["questions"][0]["id"]
    task = None
    if task_status:
        result = client.post(f"/api/questions/{q}/answer", json={"answer": "完全错误的无关回答"})
        assert result.status_code == 200 and result.json()["weaknessItemId"]
        # 退役后显式种下历史任务，不能借 start/complete 构造历史状态。
        with database.get_connection(database.get_default_database_path()) as conn:
            task = seed_task(conn, result.json()["weaknessItemId"], status=task_status)
            conn.commit()
    return doc, lu, q, task


def reprocess(doc):
    return document_processor.reprocess_document(doc, db_path=database.get_default_database_path(),
                                                data_dir=database.get_default_data_dir())


def revision(doc):
    with database.get_connection(database.get_default_database_path()) as conn:
        return conn.execute("SELECT current_content_revision_id FROM documents WHERE id = ?", (doc,)).fetchone()[0]


def facts(q):
    with database.get_connection(database.get_default_database_path()) as conn:
        return dict(get_question(conn, q)), [dict(row) for row in list_answer_attempts(conn, q)]


def execute_review(action, task):
    args = {"db_path": database.get_default_database_path()}
    if action == "start":
        return review_task_service.start_review_task(task, **args)
    if action == "complete":
        return review_task_service.complete_review_task_action(task, **args)
    return review_validation_service.submit_review_validation(task, answer="完全错误的新验证答案",
        answer_payload={}, idempotency_key="concurrent-validation", **args)


def test_repeated_reprocess_retains_chain_and_committed_replay():
    doc, lu, q, task = seed(task_status="awaiting_validation")
    row, _ = facts(q)
    body = {"answer": row["answer"], "idempotencyKey": "history-replay-001"}
    # 预先提交的历史验证允许同键重放，新验证写入已被冻结。
    seed_validation(database.get_default_database_path(), task, answer=body["answer"], key=body["idempotencyKey"])
    submitted = client.post(f"/api/review-tasks/{task}/validate", json=body)
    assert submitted.status_code == 200 and submitted.json()["result"] == "correct"
    original_question, original_attempts = facts(q)
    old_revision = revision(doc)
    with database.get_connection(database.get_default_database_path()) as conn:
        original_task = dict(conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task,)).fetchone())
        original_validation = dict(conn.execute("SELECT * FROM review_validation_attempts WHERE review_task_id = ?", (task,)).fetchone())
    for _ in range(3):
        result = reprocess(doc)
        assert not result.error_message
        assert revision(doc) != old_revision
        current = client.get(f"/api/documents/{doc}/learning-units").json()["units"]
        # #414: a reprocess publishes no chapters; the reader's chapter keeps its
        # identity and its own (now superseded) revision.
        assert current == []
        assert client.get(f"/api/documents/{doc}/weakness-items").json()["total"] == 0
        assert client.get(f"/api/documents/{doc}/review-tasks").json()["total"] == 0
        assert facts(q) == (original_question, original_attempts)
        with database.get_connection(database.get_default_database_path()) as conn:
            assert get_learning_unit(conn, lu) is not None
            assert dict(conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task,)).fetchone()) == original_task
            assert dict(conn.execute("SELECT * FROM review_validation_attempts WHERE review_task_id = ?", (task,)).fetchone()) == original_validation
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    for route in [f"/api/learning-units/{lu}/questions", f"/api/learning-units/{lu}/practice/next",
                  f"/api/review-tasks/{task}", f"/api/review-tasks/{task}/validation-question"]:
        response = client.get(route)
        assert response.status_code == 409 and response.json()["detail"]["code"] == "CONTENT_REVISION_SUPERSEDED"
    for route, payload in [(f"/api/learning-units/{lu}/generate-questions", {}),
                           (f"/api/questions/{q}/answer", {"answer": "不能执行"}),
                           (f"/api/review-tasks/{task}/start", {}), (f"/api/review-tasks/{task}/complete", {}),
                           (f"/api/review-tasks/{task}/validate", {**body, "idempotencyKey": "new-history-key"})]:
        assert client.post(route, json=payload).status_code == 409
    replay = client.post(f"/api/review-tasks/{task}/validate", json=body)
    assert replay.status_code == 200
    assert replay.json()["attemptId"] == submitted.json()["attemptId"]
    assert replay.json()["replayed"] and replay.json()["historical"]
    assert facts(q) == (original_question, original_attempts)
    conflict = client.post(f"/api/review-tasks/{task}/validate", json={**body, "answer": "changed"})
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_snapshot_and_context_remain_interpretable_without_old_chunks():
    doc, lu, q, _ = seed()
    row, _ = facts(q)
    snapshot = json.loads(row["instrument_snapshot_json"])
    assert snapshot["delivery"]["mode"] == "text" and snapshot["delivery"]["visibleOptions"] == []
    assert snapshot["standardTextAnswer"] and snapshot["context"] and snapshot["sourceFingerprint"]
    assert not snapshot["legacyReconstruction"]
    first = client.post(f"/api/questions/{q}/answer", json={"answer": "我不会"})
    assert first.status_code == 200  # 0A does not reinterpret this as skip/self-report.
    before = facts(q)
    context = json.loads(before[1][0]["observation_context_json"])
    assert context["observationKind"] == "performance"
    assert context["instrumentSnapshotId"] == snapshot["id"]
    assert context["scorer"] == {"identity": "persisted_text_match", "version": "v1"}
    for field in ("assistance", "sourceAccess", "answerExposure", "familiarity", "delay", "transfer"):
        assert context[field] == "unknown"
    assert reprocess(doc).error_message is None
    assert facts(q) == before
    with database.get_connection(database.get_default_database_path()) as conn:
        old_ids = {chunk["chunkId"] for chunk in snapshot["context"]}
        new_ids = {row[0] for row in conn.execute("SELECT id FROM chunks WHERE document_id = ?", (doc,))}
        assert not old_ids & new_ids
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("UPDATE questions SET instrument_snapshot_json = '{}' WHERE id = ?", (q,))
    safe = client.get(f"/api/learning-units/{lu}/questions")
    assert safe.status_code == 409


def test_safe_delivery_whitelist_excludes_snapshot():
    doc, lu, q, _ = seed(task_status="awaiting_validation")
    question = client.get(f"/api/learning-units/{lu}/questions").json()["questions"][0]
    assert set(question) == {"id", "learningUnitId", "type", "interactionMode", "stem", "options", "difficulty"}
    task = client.get(f"/api/documents/{doc}/review-tasks").json()["tasks"][0]["id"]
    validation = client.get(f"/api/review-tasks/{task}/validation-question").json()
    assert set(validation) == {"reviewTaskId", "questionId", "learningUnitId", "type", "interactionMode", "stem", "options", "difficulty"}
    assert "snapshot" not in json.dumps(validation).lower()


def test_stale_generation_rejects_whole_batch_after_llm_wait(monkeypatch):
    use_stub_model(monkeypatch, MultiTypeStubModel())
    doc, lu, q, _ = seed()
    entered, release = Event(), Event()
    original = question_service._try_generate_questions_with_llm
    def waiting(**kwargs):
        entered.set()
        assert release.wait(5)
        return original(**kwargs)
    monkeypatch.setattr(question_service, "_try_generate_questions_with_llm", waiting)
    def generate_and_save():
        batch = question_service.generate_questions_for_learning_unit(lu, db_path=database.get_default_database_path())
        assert len(batch) > 1
        question_service.save_questions(batch, db_path=database.get_default_database_path())
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(generate_and_save)
        try:
            assert entered.wait(5)
            assert reprocess(doc).error_message is None
        finally:
            release.set()
        with pytest.raises(SupersededScopeError):
            future.result(timeout=5)
    with database.get_connection(database.get_default_database_path()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions WHERE learning_unit_id = ?", (lu,)).fetchone()[0] == 7


def test_two_reprocesses_expected_revision_compare_and_swap(monkeypatch):
    doc, _, _, _ = seed()
    rendezvous = Barrier(2)
    original = document_processor.get_parser
    def parser_for(path):
        parser = original(path)
        def parse(value):
            rendezvous.wait(timeout=5)
            return parser(value)
        return parse
    monkeypatch.setattr(document_processor, "get_parser", parser_for)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(reprocess, doc) for _ in range(2)]
        successes, stale = 0, 0
        for future in futures:
            try:
                assert future.result(timeout=10).error_message is None
                successes += 1
            except SupersededScopeError:
                stale += 1
    assert (successes, stale) == (1, 1)


@pytest.mark.parametrize("action,status", [("answer", None), ("start", "pending"),
    ("complete", "in_progress"), ("validate", "awaiting_validation")])
@pytest.mark.parametrize("reprocess_first", [False, True])
def test_writer_order_serializes_execution_with_reprocess(monkeypatch, action, status, reprocess_first):
    doc, _, q, task = seed(task_status=status)
    old_revision = revision(doc)
    before_question, before_attempts = facts(q)
    with database.get_connection(database.get_default_database_path()) as conn:
        before_weakness_count = conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0]
        before_task = dict(conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task,)).fetchone()) if task else None
    acquired, release, second_started = Event(), Event(), Event()
    if reprocess_first:
        # #414: a reprocess no longer saves chapters, so the write it holds the
        # transaction lock on is the search index of the rebuilt text.
        module, symbol = document_ingestion, "insert_chunks_fts"
    elif action == "answer":
        module, symbol = answer_service, "get_question"
    elif action == "validate":
        module, symbol = review_validation_service, "get_review_task_record"
    else:
        module, symbol = review_task_service, "get_review_task"
    original = getattr(module, symbol)
    waited = False
    def hold_write_lock(*args, **kwargs):
        nonlocal waited
        if not waited:
            waited = True
            acquired.set()
            assert release.wait(5)
        return original(*args, **kwargs)
    monkeypatch.setattr(module, symbol, hold_write_lock)
    def execute():
        if action == "answer":
            return answer_service.submit_answer(q, "错误的新作答", db_path=database.get_default_database_path())
        return execute_review(action, task)
    first_call, second_call = (lambda: reprocess(doc), execute) if reprocess_first else (execute, lambda: reprocess(doc))
    def second():
        second_started.set()
        return second_call()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(first_call)
        try:
            assert acquired.wait(5)
            other = pool.submit(second)
            assert second_started.wait(5)
        finally:
            release.set()
        if reprocess_first:
            assert first.result(timeout=10).error_message is None
            expected_error = SupersededScopeError if action == "answer" else review_task_service.LegacyWeaknessReviewTaskReadOnlyError
            with pytest.raises(expected_error):
                other.result(timeout=10)
        elif action == "answer":
            assert first.result(timeout=10) is not None
            assert other.result(timeout=10).error_message is None
        else:
            with pytest.raises(review_task_service.LegacyWeaknessReviewTaskReadOnlyError):
                first.result(timeout=10)
            assert other.result(timeout=10).error_message is None
    assert revision(doc) != old_revision
    _, attempts = facts(q)
    increment = int(not reprocess_first and action == "answer")
    assert len(attempts) == len(before_attempts) + increment
    if reprocess_first:
        assert facts(q) == (before_question, before_attempts)
    with database.get_connection(database.get_default_database_path()) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        if reprocess_first:
            assert conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0] == before_weakness_count
            if task:
                assert dict(conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task,)).fetchone()) == before_task
        elif task:
            assert dict(conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task,)).fetchone()) == before_task
            assert conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0] == before_weakness_count


def test_backfill_does_not_create_historical_task():
    """新失败只保留证据；reconcile 报告过期范围且不补建退役任务。"""
    doc, _, q, _ = seed()
    response = client.post("/api/questions/" + q + "/answer", json={"answer": "无关的错误"})
    weakness = response.json()["weaknessItemId"]
    assert weakness
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        created = [dict(row) for row in conn.execute("SELECT * FROM review_tasks")]
    assert created == []
    with database.get_connection(db_path) as conn:
        assert conn.execute("SELECT attempt_id FROM weakness_items WHERE id=?", (weakness,)).fetchone()[0] == response.json()["attemptId"]
    assert len(facts(q)[1]) == 1

    assert reprocess(doc).error_message is None

    # The row still exists, but it belongs to the superseded revision.
    assert client.get("/api/documents/" + doc + "/review-tasks").json()["total"] == 0
    # 没有历史任务时，退役只读查询精确返回 None，也不能补建过期任务。
    assert review_task_service.get_or_create_review_task(weakness, db_path=db_path) is None

    document_scope = review_task_service.reconcile_review_tasks_for_document(doc, db_path=db_path)
    # 没有历史任务的过期证据应明确报告 superseded_scope。
    assert document_scope.created == 0
    assert [(skip.weakness_item_id, skip.reason) for skip in document_scope.skipped] == [(weakness, "superseded_scope")]
    everything = review_task_service.reconcile_all_review_tasks(db_path=db_path)
    assert everything.created == 0
    assert [(skip.weakness_item_id, skip.reason) for skip in everything.skipped] == [(weakness, "superseded_scope")]

    with database.get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0] == 0
    assert client.get("/api/documents/" + doc + "/review-tasks").json()["total"] == 0


def test_committed_answer_response_survives_reprocess_before_feedback_read(monkeypatch):
    doc, _, q, _ = seed()
    # submit_answer is used by the question answer endpoint (app.api.questions).
    import app.api.questions as api
    original = api.submit_answer
    def submit_then_reprocess(*args, **kwargs):
        result = original(*args, **kwargs)
        assert reprocess(doc).error_message is None
        return result
    monkeypatch.setattr(api, "submit_answer", submit_then_reprocess)
    response = client.post(f"/api/questions/{q}/answer", json={"answer": "已提交的回答"})
    assert response.status_code == 200 and response.json()["attemptId"]
    assert len(facts(q)[1]) == 1


def test_snapshot_failure_keeps_revision_sidecars_and_old_content(monkeypatch):
    doc, _, q, _ = seed()
    before_revision = revision(doc)
    # Simulate a legacy/missing snapshot, exactly the finalization failure path.
    with database.get_connection(database.get_default_database_path()) as conn:
        conn.execute("DROP TRIGGER immutable_instrument_snapshot")
        conn.execute("UPDATE questions SET instrument_snapshot_json = NULL WHERE id = ?", (q,))
        conn.commit()
    def fail(*args, **kwargs):
        raise RuntimeError("snapshot capture failed")
    monkeypatch.setattr(document_ingestion, "ensure_instrument_snapshot", fail)
    result = reprocess(doc)
    assert result.error_code == "REPROCESS_FAILED" and revision(doc) == before_revision
    directory = sidecar_directory(database.get_default_data_dir() / "documents" / doc, before_revision)
    assert (directory / "chunks.jsonl").exists()
    with database.get_connection(database.get_default_database_path()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM chunks WHERE document_id = ?", (doc,)).fetchone()[0] > 0


def test_legacy_upgrade_stable_and_honest_about_unknowns():
    doc, lu, q, task = seed(task_status="awaiting_validation")
    seed_validation(database.get_default_database_path(), task, answer="我不会", key="legacy-key-001", result="wrong")
    response = client.post(f"/api/review-tasks/{task}/validate", json={"answer": "我不会", "idempotencyKey": "legacy-key-001"})
    assert response.status_code == 200
    path = database.get_default_database_path()
    with database.get_connection(path) as conn:
        original_attempts = [tuple(row) for row in conn.execute("SELECT id,user_answer,result,evaluation_json,answer_payload_json,created_at FROM answer_attempts ORDER BY id")]
        original_validation = tuple(conn.execute("SELECT * FROM review_validation_attempts").fetchone())
        original_task = tuple(conn.execute("SELECT * FROM review_tasks").fetchone())
        conn.execute("DROP TRIGGER immutable_instrument_snapshot")
        conn.execute("DROP INDEX idx_learning_units_revision")
        # Strip 1B-only guards/target before reconstructing pre-0A schema.
        for trigger in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'questions_%'").fetchall():
            conn.execute(f"DROP TRIGGER {trigger[0]}")
        conn.execute("DROP INDEX idx_questions_objective_version_id")
        conn.execute("ALTER TABLE questions DROP COLUMN objective_version_id")
        # This fixture deliberately reconstructs pre-0A storage. Slice 1A/3A
        # tables/guards did not exist there and reference newer schema.
        # Remove only empty additive schema; all historical-fact checks below
        # still exercise the original upgrade and preservation requirements.
        for trigger in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'action_attempt_reference_%'").fetchall():
            conn.execute(f"DROP TRIGGER {trigger[0]}")
        for table in ("action_events", "decision_traces", "goal_objective_bindings", "objective_learning_unit_bindings",
                      "goal_versions", "objective_versions", "goals", "objectives"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
            conn.execute(f"DROP TABLE {table}")
        conn.execute("DROP INDEX uq_learning_units_grounding")
        # #407 adds a view, its triggers and a projection table. A file from
        # before that migration never had them, and SQLite refuses to drop a
        # column a view still reads, so remove them to reach the legacy shape.
        for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND ("
            "sql LIKE '%study_thread_current_bindings%'"
            " OR sql LIKE '%study_thread_ready_bindings%')"
        ).fetchall():
            conn.execute(f"DROP TRIGGER IF EXISTS {name}")
        # Every view over the revision columns has to go with them (#407, #611).
        for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'view' AND name LIKE 'study_thread_%'"
        ).fetchall():
            conn.execute(f"DROP VIEW IF EXISTS {name}")
        conn.execute("DROP TABLE IF EXISTS study_thread_current_bindings")
        for table, column in [("documents", "current_content_revision_id"), ("learning_units", "content_revision_id"),
                              ("questions", "instrument_snapshot_json"), ("answer_attempts", "observation_context_json")]:
            conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        conn.commit()
    database.init_database(path)
    first_revision = revision(doc)
    first_facts = facts(q)
    assert first_revision.startswith("baseline_")
    database.init_database(path)
    database.init_database(path)
    assert revision(doc) == first_revision and facts(q) == first_facts
    snapshot = json.loads(first_facts[0]["instrument_snapshot_json"])
    assert snapshot["legacyReconstruction"] and snapshot["sourceFingerprint"] is None
    assert snapshot["delivery"]["mode"] == "unknown"
    assert snapshot["generation"] == {"path": "unknown", "version": None}
    for attempt in first_facts[1]:
        context = json.loads(attempt["observation_context_json"])
        assert context["observationKind"] == "unknown" and context["legacyReconstruction"]
        assert context["scorer"] == {"identity": None, "version": None}
        assert context["assistance"] == context["familiarity"] == context["answerExposure"] == "unknown"
    with database.get_connection(path) as conn:
        assert original_attempts == [tuple(row) for row in conn.execute("SELECT id,user_answer,result,evaluation_json,answer_payload_json,created_at FROM answer_attempts ORDER BY id")]
        assert original_validation == tuple(conn.execute("SELECT * FROM review_validation_attempts").fetchone())
        assert original_task == tuple(conn.execute("SELECT * FROM review_tasks").fetchone())
        assert get_learning_unit(conn, lu)["content_revision_id"] == first_revision
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_skip_validation_historical_replay_and_stale_write_gate():
    doc, _, question, task = seed(task_status="awaiting_validation")
    body = {"action": "skip", "idempotencyKey": "skip-history-key-001"}
    route = f"/api/review-tasks/{task}/validate"
    seed_validation(database.get_default_database_path(), task, answer="", key=body["idempotencyKey"], result="unknown", action="skip", context={"formatVersion": 2, "provenance": "review_validation_api", "observationKind": "skip"})
    submitted = client.post(route, json=body)
    assert submitted.status_code == 200
    assert submitted.json()["taskStatus"] == "awaiting_validation"
    before = facts(question)
    assert reprocess(doc).error_message is None
    assert client.post(f"/api/questions/{question}/answer", json={"action": "skip"}).status_code == 409
    assert client.post(route, json={**body, "idempotencyKey": "skip-new-history-key"}).status_code == 409
    replay = client.post(route, json=body).json()
    assert replay["historical"] and replay["replayed"]
    assert replay["attemptId"] == submitted.json()["attemptId"]
    assert replay["observation"] == submitted.json()["observation"]
    assert replay["taskStatus"] == "awaiting_validation"
    assert facts(question) == before


def test_stale_learning_unit_batch_cannot_be_saved():
    doc, _, _, _ = seed()
    from app.services.learning_unit_service import generate_learning_units_for_document, save_learning_units
    batch = generate_learning_units_for_document(doc, db_path=database.get_default_database_path())
    assert reprocess(doc).error_message is None
    with pytest.raises(SupersededScopeError):
        save_learning_units(doc, batch, db_path=database.get_default_database_path())


def test_process_exit_before_commit_keeps_old_revision_and_facts():
    doc, _, q, _ = seed(task_status="pending")
    old_revision, before = revision(doc), facts(q)
    script = """
import os, sys
from pathlib import Path
from app.services import document_ingestion, document_processor
def exit_before_commit(*args, **kwargs):
    os._exit(23)
# #414: the last write of the reprocess transaction is the rebuilt text's index.
document_ingestion.insert_chunks_fts = exit_before_commit
document_processor.reprocess_document(sys.argv[1], db_path=Path(sys.argv[2]), data_dir=Path(sys.argv[3]))
"""
    result = subprocess.run(
        [sys.executable, "-c", script, doc, str(database.get_default_database_path()),
         str(database.get_default_data_dir())],
        # A shared venv can have an editable install pointing at another checkout.
        cwd=Path(__file__).resolve().parents[1],
        timeout=10,
    )
    assert result.returncode == 23
    assert revision(doc) == old_revision and facts(q) == before
    with database.get_connection(database.get_default_database_path()) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("SELECT COUNT(*) FROM chunks WHERE document_id = ?", (doc,)).fetchone()[0]
    directory = sidecar_directory(database.get_default_data_dir() / "documents" / doc, old_revision)
    assert (directory / "chunks.jsonl").exists()
