"""Slice 1B design-target admission and real historical execution contracts."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from threading import Event

import pytest

from app.services import goal_objective_service as objectives, question_service
from app.services import instrument_objective_service as instruments
from app.services import document_processor, learning_unit_service
from app.services.llm_client import LLMRequestError
from app.services.retrieval_contract import APP_CONDITION
from app.storage import database
from app.storage.repositories import insert_question
from app.storage.history import SupersededScopeError, ensure_instrument_snapshot
from tests.test_goal_objective_model import db, live, candidate, objective  # shared material fixtures


def generated(db, version=None, unit="d1-u1"):
    version = version or objective(db)
    return instruments.generate_questions_for_objective(version["id"], unit, db_path=db)


def row(db, qid):
    with closing(database.get_connection(db)) as conn:
        return dict(conn.execute("SELECT * FROM questions WHERE id = ?", (qid,)).fetchone())


def test_rule_exact_target_new_ids_no_lu_reuse_and_bounded_snapshot(db):
    # LU scope includes c2; Objective scope deliberately selects only c1.
    with closing(database.get_connection(db)) as conn, conn:
        refs = json.loads(conn.execute("SELECT source_refs_json FROM learning_units WHERE id='d1-u1'").fetchone()[0])
        c2 = conn.execute("SELECT * FROM chunks WHERE id='d1-c2'").fetchone()
        refs.append({"chunkId": c2["id"], "page": 2, "excerpt": c2["content"]})
        conn.execute("UPDATE learning_units SET source_refs_json=?, summary='UNSELECTED SUMMARY', key_points_json='[\"UNSELECTED KEY POINT\"]' WHERE id='d1-u1'", (json.dumps(refs),))
    first = objective(db)
    second = objective(db, objective_id=first["objective_id"])
    with closing(database.get_connection(db)) as conn, conn:
        insert_question(conn, id="generic", learning_unit_id="d1-u1", type="concept_recall",
                        stem="请说明资料的定义", answer="定义", explanation="", source_refs_json="[]",
                        difficulty=None, created_at="t", generation_path="rule")
    qs = generated(db, first) + generated(db, second) + generated(db, first)
    assert len({q.id for q in qs}) == 3
    question_service.save_questions(qs, db_path=db)
    for q in qs:
        persisted = row(db, q.id)
        snapshot = json.loads(persisted["instrument_snapshot_json"])
        assert persisted["objective_version_id"] == q.objective_version_id
        assert snapshot["formatVersion"] == 2
        assert snapshot["objectiveTarget"] == {
            "objectiveId": first["objective_id"], "objectiveVersionId": q.objective_version_id,
            "constructFamily": "retrieval_access", "bindingSemantics": "designed_to_observe",
        }
        assert {c["chunkId"] for c in snapshot["context"]} == {"d1-c1"}
        assert "UNSELECTED" not in persisted["instrument_snapshot_json"]
        assert "criterion" not in snapshot["objectiveTarget"]
        assert "d1-c2" not in persisted["source_refs_json"]
    assert row(db, "generic")["objective_version_id"] is None


@pytest.mark.parametrize("bad", ["lu", "chunk", "page", "excerpt", "malformed", "empty",
                                     "document", "revision", "expected", "option", "nested"])
@pytest.mark.parametrize("writer", ["save", "repository"])
def test_admission_at_both_writer_boundaries_and_batch_rollback(db, bad, writer):
    good, damaged = generated(db)[0], generated(db)[0]
    if bad == "lu":
        damaged.learning_unit_id = "d1-u2"
    elif bad in ("chunk", "page", "excerpt", "document", "revision"):
        key, value = {"chunk": ("chunkId", "d1-c2"), "page": ("page", 2),
                      "excerpt": ("excerpt", "伪造不存在的原文"), "document": ("documentId", "d2"),
                      "revision": ("contentRevisionId", "wrong-revision")}[bad]
        damaged.source_refs[0][key] = value
    elif bad == "malformed":
        damaged.source_refs = ["bad"]
    elif bad == "empty":
        damaged.source_refs = []
    elif bad == "expected":
        damaged.evaluation["expectedEvidenceChunkIds"] = ["d1-c2"]
    elif bad == "option":
        damaged.options = [{"key": "a", "text": "资料外的文本", "chunkId": "d1-c2", "page": 2}]
    else:
        damaged.evaluation["refs"] = [{"chunkId": "d1-c2", "page": 2, "excerpt": "outside"}]
    with pytest.raises(ValueError):
        if writer == "save":
            question_service.save_questions([good, damaged], db_path=db)
        else:
            with closing(database.get_connection(db)) as conn, conn:
                for q in (good, damaged):
                    insert_question(conn, **question_service._serialized_question_values(q),
                                    created_at="t", generation_path=q.generation_path)
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT count(*) FROM questions").fetchone()[0] == 0


class RecordingLLM:
    def __init__(self, response):
        self.response = response
        self.prompt = self.context = ""

    def answer_with_context(self, *, question, context, **kwargs: object):
        self.prompt, self.context = question, context
        return self.response


def llm_payload(**changes):
    payload = {"question": "请回忆并写出资料中的完整定义。", "question_type": "concept_recall",
               "options": [], "correct_answers": ["资料 d1 中的原始定义 1，需要完整历史保存。"],
               "source_refs": [{"chunkId": "d1-c1", "page": 1,
                                "excerpt": "资料 d1 中的原始定义 1，需要完整历史保存。"}]}
    payload.update(changes)
    return json.dumps({"questions": [payload]}, ensure_ascii=False)


def test_llm_contract_context_and_target_not_taken_from_model(db):
    ov = objective(db)
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE learning_units SET summary='FORBIDDEN', key_points_json='[\"FORBIDDEN\"]', difficulties_json='[\"FORBIDDEN\"]' WHERE id='d1-u1'")
    llm = RecordingLLM(llm_payload(objective_version_id="forged", objectiveTarget={"objectiveVersionId": "forged"}))
    qs = instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db, llm_client=llm)
    assert qs[0].objective_version_id == ov["id"]
    assert all(text in llm.prompt for text in ("回忆并写出", "资料中定义", "sourceAccess", "required"))
    assert "FORBIDDEN" not in llm.prompt + llm.context
    assert "d1-c2" not in llm.context
    question_service.save_questions(qs, db_path=db)
    assert "forged" not in row(db, qs[0].id)["instrument_snapshot_json"]


@pytest.mark.parametrize("response", ["bad-json", llm_payload(question_type="application"),
                                      llm_payload(source_refs=[]), llm_payload(correct_answers=[]),
                                      llm_payload(source_refs=[{"chunkId": "d1-c1", "page": 1,
                                          "excerpt": "资料 d1 中的原始定义 1，需要完整历史保存。", "documentId": "d2"}])])
def test_llm_failure_does_not_fallback(db, response):
    ov = objective(db)
    with pytest.raises(ValueError):
        instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db, llm_client=RecordingLLM(response))
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT count(*) FROM questions").fetchone()[0] == 0


def test_llm_transport_failure_and_unsupported_rule_contract(db):
    class Failed:
        def answer_with_context(self, **kwargs):
            raise LLMRequestError("failed")
    ov = objective(db)
    with pytest.raises(ValueError, match="failed"):
        instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db, llm_client=Failed())
    unsupported = objectives.create_objective_version(replace(candidate(), condition_json='{"sourceAccess":"open"}'), db_path=db)
    with pytest.raises(ValueError, match="unsupported"):
        generated(db, unsupported)


@pytest.mark.parametrize("invalid", ["family", "contract", "empty", "unknown_revision", "unavailable", "wrong_document", "wrong_binding"])
def test_unsupported_or_unknown_sealed_grounding_fails_closed(db, invalid):
    from app.storage import goal_objective_repository as repository
    valid = objective(db)
    grounding = json.loads(valid["grounding_snapshot_json"])
    if invalid == "empty":
        grounding["sources"] = []
    elif invalid == "unknown_revision":
        grounding["sources"][0]["contentRevisionId"] = None
    elif invalid in ("unavailable", "wrong_document"):
        grounding["sources"][0]["documentId"] = "missing" if invalid == "unavailable" else "d2"
    elif invalid == "wrong_binding":
        grounding["sources"][0]["learningUnitId"] = "d1-u2"
    with closing(database.get_connection(db)) as conn:
        with repository.version_set_transaction(conn):
            repository.insert_objective_version_set(
                conn, objective_id="imported", version_id="imported-v1", new_identity=True,
                action_text=valid["action_text"], content_text=valid["content_text"],
                condition_json='[]' if invalid == "contract" else valid["condition_json"],
                criterion_json=valid["criterion_json"],
                construct_family="application" if invalid == "family" else valid["construct_family"],
                grounding_snapshot_json=json.dumps(grounding), bindings=[("d1-u1", "d1", "r1")], timestamp="t",
            )
    llm = RecordingLLM(llm_payload())
    with pytest.raises(ValueError):
        instruments.generate_questions_for_objective("imported-v1", "d1-u1", db_path=db, llm_client=llm)
    assert not llm.prompt


def test_snapshot_failure_never_exposes_partial_bound_batch(db, monkeypatch):
    from app.storage import repositories
    qs = generated(db) + generated(db)
    original = repositories.instrument_snapshot_v2
    calls = 0
    def fail_second(conn, pending, **kwargs):
        nonlocal calls
        calls += 1
        # The pending record already has its final target before capture.
        assert pending["objective_version_id"]
        with closing(database.get_connection(db)) as observer:
            assert observer.execute("SELECT count(*) FROM questions").fetchone()[0] == 0
        if calls == 2:
            raise ValueError("snapshot capture failed")
        return original(conn, pending, **kwargs)
    monkeypatch.setattr(repositories, "instrument_snapshot_v2", fail_second)
    with pytest.raises(ValueError, match="capture failed"):
        question_service.save_questions(qs, db_path=db)
    assert calls == 2
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT count(*) FROM questions").fetchone()[0] == 0


@pytest.mark.parametrize("change", ["stale", "not_ready", "missing_chunk", "changed_text", "empty_lu_scope"])
def test_every_objective_source_gates_creation_before_llm_and_again_at_write(db, change):
    ov = objective(db, units=("d1-u1", "d2-u1"))
    qs = generated(db, ov)
    with closing(database.get_connection(db)) as conn, conn:
        if change == "stale":
            conn.execute("UPDATE documents SET current_content_revision_id='new' WHERE id='d2'")
        elif change == "not_ready":
            conn.execute("UPDATE documents SET status='failed' WHERE id='d2'")
        elif change == "missing_chunk":
            conn.execute("DELETE FROM chunks WHERE id='d2-c1'")
        elif change == "changed_text":
            conn.execute("UPDATE chunks SET content='替换资料' WHERE id='d2-c1'")
        else:
            conn.execute("UPDATE learning_units SET source_refs_json='[]' WHERE id='d2-u1'")
    llm = RecordingLLM(llm_payload())
    with pytest.raises(ValueError):
        instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db, llm_client=llm)
    assert not llm.prompt
    with pytest.raises(ValueError):
        question_service.save_questions(qs, db_path=db)


def test_real_reprocess_between_llm_and_write_rejects_whole_batch(live):
    path, root, doc, unit, prepared, _ = live
    ov = objectives.create_objective_version(prepared, db_path=path)
    entered, release = Event(), Event()
    with closing(database.get_connection(path)) as conn:
        source = json.loads(ov["grounding_snapshot_json"])["sources"][0]
    class Waiting:
        def answer_with_context(self, **kwargs):
            entered.set()
            assert release.wait(10)
            return json.dumps({"questions": [{"question": "请回忆主动回忆的完整定义。",
                "question_type": "concept_recall", "options": [], "correct_answers": [source["text"]],
                "source_refs": [{"chunkId": source["chunkId"], "page": source["pageStart"], "excerpt": source["text"]}]}]})
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(instruments.generate_questions_for_objective, ov["id"], unit, db_path=path, llm_client=Waiting())
        assert entered.wait(10)
        try:
            result = document_processor.reprocess_document(doc, db_path=path, data_dir=root)
            assert result.error_message is None
        finally:
            release.set()
        qs = future.result(timeout=10)
    with pytest.raises(SupersededScopeError):
        question_service.save_questions(qs + qs, db_path=path)
    with closing(database.get_connection(path)) as conn:
        assert conn.execute("SELECT count(*) FROM questions").fetchone()[0] == 0


def test_bound_answer_other_source_stale_but_own_lu_current(db):
    from app.services.answer_service import submit_answer
    ov = objective(db, units=("d1-u1", "d2-u1"))
    q = generated(db, ov)[0]
    question_service.save_questions([q], db_path=db)
    before = row(db, q.id)
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE documents SET current_content_revision_id='new' WHERE id='d2'")
    result = submit_answer(q.id, q.answer, db_path=db)
    assert result.result == "unknown"  # Binding alone does not authorize open scoring.
    with closing(database.get_connection(db)) as conn:
        context = json.loads(conn.execute("SELECT observation_context_json FROM answer_attempts").fetchone()[0])
        assert context["formatVersion"] == 2
        assert context["instrumentSnapshotId"] == f"instrument:{q.id}:v2"
        assert "objectiveTarget" not in context and "objectiveVersionId" not in context
    assert row(db, q.id) == before
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE documents SET current_content_revision_id='new' WHERE id='d1'")
    with pytest.raises(SupersededScopeError):
        submit_answer(q.id, q.answer, db_path=db)


def test_real_bound_review_exact_version_replay_and_reprocess_retention(live):
    path, root, doc, unit, prepared, client = live
    ov = objectives.create_objective_version(prepared, db_path=path)
    q = instruments.generate_questions_for_objective(ov["id"], unit, db_path=path)[0]
    question_service.save_questions([q], db_path=path)
    before = row(path, q.id)
    newer = objectives.create_objective_version(prepared, db_path=path, objective_id=ov["objective_id"])
    assert newer["id"] != ov["id"]
    from app.services.review_task_service import get_or_create_review_task
    from tests.historical_performance import seed_historical_performance
    seeded = seed_historical_performance(q.id, "完全错误的无关回答", db_path=path)
    assert seeded.weakness_item_id
    # 版本溯源需要冻结前历史任务，使用显式种子保留原始 Instrument。
    from tests.legacy_review_fixtures import seed_task, seed_unknown_validation, snapshot
    with closing(database.get_connection(path)) as conn, conn:
        task_id = seed_task(conn, seeded.weakness_item_id, status="awaiting_validation")
    assert get_or_create_review_task(seeded.weakness_item_id, db_path=path).id == task_id
    tasks = client.get(f"/api/documents/{doc}/review-tasks").json()["tasks"]
    task = tasks[0]["id"]
    delivery = client.get(f"/api/review-tasks/{task}/validation-question")
    assert delivery.status_code == 200 and delivery.json()["questionId"] == q.id
    body = {"answer": q.answer, "idempotencyKey": "bound-review"}
    frozen = snapshot(path)
    rejected = client.post(f"/api/review-tasks/{task}/validate", json=body)
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"
    assert snapshot(path) == frozen
    seed_unknown_validation(path, task, answer=q.answer, key=body["idempotencyKey"])
    validated = client.post(f"/api/review-tasks/{task}/validate", json=body)
    assert validated.status_code == 200 and validated.json()["result"] == "unknown"
    assert validated.json()['taskStatus'] == 'awaiting_validation'
    assert row(path, q.id) == before
    result = document_processor.reprocess_document(doc, db_path=path, data_dir=root)
    assert result.error_message is None
    assert row(path, q.id) == before
    with closing(database.get_connection(path)) as conn:
        snapshot = ensure_instrument_snapshot(conn, conn.execute("SELECT * FROM questions WHERE id=?", (q.id,)).fetchone())
        assert snapshot["objectiveTarget"]["objectiveVersionId"] == ov["id"]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    replay = client.post(f"/api/review-tasks/{task}/validate", json=body)
    assert replay.status_code == 200 and replay.json()["replayed"] and replay.json()["historical"]
    assert replay.json()["attemptId"] == validated.json()["attemptId"]
    assert client.post(f"/api/review-tasks/{task}/validate", json={**body, "idempotencyKey": "new-bound-review"}).status_code == 409
    assert client.post(f"/api/questions/{q.id}/answer", json={"answer": q.answer}).status_code == 409


# --- #497: the uploaded material's own whitespace must not block admission ---

INGESTED_BODY = (
    "主动回忆是最有效的学习手段之一，每次检索都会强化下一次检索的通道。"
    "间隔练习把同样的检索分散到更长的周期里，长期效果并不差于集中练习。"
)


def ingested_objective(db, text):
    """Seal one Objective over a chunk that carries the uploaded file's bytes.

    Ingestion canonicalises the LearningUnit refs (``_build_source_refs``) while
    the frozen grounding keeps the chunk text verbatim, so this is the shape a
    real Markdown upload produces.
    """
    refs = learning_unit_service._build_source_refs(
        [{"id": "d1-c1", "page_start": 1, "content": text}])
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE chunks SET content = ? WHERE id = 'd1-c1'", (text,))
        conn.execute(
            "UPDATE learning_units SET source_refs_json = ? WHERE id = 'd1-u1'",
            (json.dumps([{"page": r.page, "excerpt": r.excerpt, "chunkId": r.chunkId} for r in refs],
                        ensure_ascii=False),),
        )
    return objectives.create_objective_version(
        objectives.prepare_objective(
            action_text="回忆并写出", content_text="检索练习的长期效果",
            condition=APP_CONDITION,
            criterion={"type": "retrieval_text_set_v1", "responseMode": "text",
                       "completion": "all_required",
                       "requiredElements": [{"id": "e1", "acceptedTexts": [text]}]},
            sources=(objectives.GroundingSelection("d1", "r1", "d1-u1", ("d1-c1",)),),
        ),
        db_path=db,
    )


@pytest.mark.parametrize("text", [
    INGESTED_BODY + "\n",
    INGESTED_BODY.replace("。", "。\r\n") + "\r\n",
    INGESTED_BODY + "  \n",
    INGESTED_BODY + "\u3000",
    INGESTED_BODY + "\u00a0\n",
    "\ufeff" + INGESTED_BODY + "\n",
], ids=["trailing-lf", "crlf", "trailing-space", "ideographic-space", "nbsp", "bom"])
def test_ingested_chunk_whitespace_keeps_the_instrument_admissible(db, text):
    """A locator excerpt equal to the whole chunk is admissible in any byte form.

    The frozen grounding must stay verbatim (freshness and the instrument
    snapshot compare those bytes), so admission is what accepts the material's
    own trailing whitespace instead of the write side rewriting it.
    """
    ov = ingested_objective(db, text)
    generated = instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db)
    assert [source["text"] for source in json.loads(ov["grounding_snapshot_json"])["sources"]] == [text]
    assert [ref["excerpt"] for ref in generated[0].evaluation["retrievalTask"]["materialScope"]] == [text]
    question_service.save_questions(generated, db_path=db)
    assert row(db, generated[0].id)["objective_version_id"] == ov["id"]


def test_padding_that_is_not_the_material_is_still_refused(db):
    """Only the verbatim whole-chunk excerpt is admitted, never a padded guess."""
    ov = ingested_objective(db, INGESTED_BODY + "\n")
    generated = instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db)
    generated[0].source_refs[0]["excerpt"] = INGESTED_BODY + "  "
    with pytest.raises(ValueError):
        question_service.save_questions(generated, db_path=db)
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0
