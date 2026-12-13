"""Slice 2A tests: exact historical facts, fail-closed alignment, no second truth."""
from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from app.services import goal_objective_service as objectives, instrument_objective_service as instruments
from app.services import question_service, document_processor, review_task_service
from tests.historical_performance import seed_historical_performance
from app.services.evidence_interpretation_service import (
    interpret_attempt, read_evidence_ledger, evidence_ledger_in_connection,
)
from app.services.retrieval_contract import (
    APP_CONDITION, INTERPRETATION_VERSION, evaluate_text, normalize_text, validate_criterion,
)
from app.storage import database
from tests.support.database_bytes import checkpointed_bytes
from tests.test_goal_objective_model import db, live, candidate, goal


def criterion(text, *aliases):
    return {"type": "retrieval_text_set_v1", "responseMode": "text",
            "requiredElements": [{"id": "r1", "acceptedTexts": [text, *aliases]}],
            "completion": "all_required"}


def typed_objective(path, prepared=None, *, objective_id=None, aliases=()):
    prepared = prepared or candidate()
    with closing(database.get_connection(path)) as conn:
        text = "\n".join(conn.execute("SELECT content FROM chunks WHERE id=?", (cid,)).fetchone()[0]
                         for source in prepared.sources for cid in source.chunk_ids)
    prepared = replace(prepared, condition_json=json.dumps(APP_CONDITION),
                       criterion_json=json.dumps(criterion(text, *aliases)))
    return objectives.create_objective_version(prepared, db_path=path, objective_id=objective_id)


def frozen_event(path, ov=None, response=None):
    ov = ov or typed_objective(path)
    q = instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=path)[0]
    question_service.save_questions([q], db_path=path)
    result = seed_historical_performance(q.id, response or q.answer, db_path=path)
    with closing(database.get_connection(path)) as conn:
        question = dict(conn.execute("SELECT * FROM questions WHERE id=?", (q.id,)).fetchone())
        attempt = dict(conn.execute("SELECT * FROM answer_attempts WHERE id=?", (result.attempt_id,)).fetchone())
    return {"objective": ov, "question": question, "attempt": attempt}


@pytest.fixture
def event(db):
    return frozen_event(db)


def edit_json(event, owner, field, edit):
    value = json.loads(event[owner][field])
    edit(value)
    event[owner][field] = json.dumps(value, ensure_ascii=False)


def set_response(event, text, *, payload=None, fallback=None):
    edit_json(event, "attempt", "observation_context_json", lambda c: c.update(rawSubmission={
        "answer": text if fallback is None else fallback,
        "answerPayload": {} if payload is None else payload, "action": "answer",
    }))
    event["attempt"]["user_answer"] = text.strip()


def test_bound_production_happy_path_and_result_shape(db, event):
    result = interpret_attempt(**event)
    assert result["contribution"] == "supporting"
    assert result["criterionResult"] == "satisfied"
    assert result["mappingStatus"] == "exact_bound_v2"
    assert result["observationStatus"] == "performance"
    assert result["adapterStatus"] == "retrieval_text_set_v1"
    assert result["conditionStatus"] == "matched"
    assert result["interpretationVersion"] == INTERPRETATION_VERSION
    assert result["claimScope"]["observationScope"] == "current_instrument_delivery"
    assert "external_resources_unknown" in result["limitations"]
    assert result == read_evidence_ledger(db_path=db)[0]
    assert not {"supported", "contested", "relevantUnobserved", "Verified"} & result.keys()


@pytest.mark.parametrize("mutation,reason", [
    ("unbound", "no_explicit_objective_target"), ("v1", "legacy_instrument_unsupported"),
    ("missing", "snapshot_missing"), ("malformed", "snapshot_malformed"),
    ("target", "snapshot_target_inconsistent"), ("snapshot_id", "snapshot_identity_inconsistent"),
    ("attempt_identity", "snapshot_identity_inconsistent"), ("lu", "snapshot_identity_inconsistent"),
    ("revision", "snapshot_material_identity_inconsistent"),
    ("digest", "snapshot_integrity_inconsistent"), ("context_id", "observation_snapshot_identity_inconsistent"),
    ("skip", "non_performance_skip"), ("self_report", "non_performance_self_report"),
    ("unknown_declared", "non_performance_unknown_declared"),
    ("unknown", "observation_unknown"), ("legacy_context", "observation_unknown"),
    ("no_context", "observation_unknown"), ("no_raw", "raw_submission_missing"),
    ("raw_conflict", "raw_submission_inconsistent"), ("unsealed", "exact_sealed_objective_missing"),
])
def test_exclusions_are_not_negative_evidence(event, mutation, reason):
    if mutation == "unbound":
        event["question"]["objective_version_id"] = None
    elif mutation in {"missing", "malformed"}:
        event["question"]["instrument_snapshot_json"] = None if mutation == "missing" else "[]"
    elif mutation in {"v1", "target", "snapshot_id", "lu", "revision", "digest"}:
        def edit(s):
            if mutation == "v1": s["formatVersion"] = 1
            if mutation == "target": s["objectiveTarget"]["objectiveVersionId"] = "other-version"
            if mutation == "snapshot_id": s["id"] = "other-id"
            if mutation == "lu": s["learningUnitId"] = "other-lu"
            if mutation == "revision": s["contentRevisionId"] = "other-revision"
            if mutation == "digest": s["contextFingerprint"] = "bad"
        edit_json(event, "question", "instrument_snapshot_json", edit)
    elif mutation == "attempt_identity":
        event["attempt"]["question_id"] = "other-question"
    elif mutation == "no_context":
        event["attempt"]["observation_context_json"] = None
    elif mutation == "raw_conflict":
        event["attempt"]["user_answer"] = "different persisted text"
    elif mutation == "unsealed":
        event["objective"]["sealed_at"] = None
    else:
        def edit(c):
            if mutation == "context_id": c["instrumentSnapshotId"] = "other"
            elif mutation == "legacy_context": c["legacyReconstruction"] = True
            elif mutation == "no_raw": c.pop("rawSubmission")
            else: c["observationKind"] = mutation
        edit_json(event, "attempt", "observation_context_json", edit)
    result = interpret_attempt(**event)
    assert result["contribution"] == "excluded"
    assert result["criterionResult"] == "unjudgeable"
    assert reason in result["reasonCodes"]


@pytest.mark.parametrize("payload", [{"text": "资料 d1 中的原始定义 1，需要完整历史保存。"}, {"text": 1}, {}])
def test_payload_selection_matches_persisted_strip(event, payload):
    text = event["attempt"]["user_answer"]
    fallback = "wrong fallback" if isinstance(payload.get("text"), str) else text
    set_response(event, text, payload=payload, fallback=fallback)
    assert interpret_attempt(**event)["contribution"] == "supporting"


def test_empty_payload_does_not_fallback(event):
    edit_json(event, "attempt", "observation_context_json", lambda c: c["rawSubmission"].update(answerPayload={"text": ""}))
    assert interpret_attempt(**event)["reasonCodes"] == ["raw_submission_inconsistent"]
    event["attempt"]["user_answer"] = ""
    assert interpret_attempt(**event)["contribution"] == "unjudgeable"
    assert "retrieval_response_empty" in interpret_attempt(**event)["reasonCodes"]


@pytest.mark.parametrize("change,status,reason", [
    ("closed", "unknown", "condition_unknown"), ("external", "unknown", "condition_contract_unsupported"),
    ("assistance", "mismatched", "condition_mismatch"), ("source", "mismatched", "condition_mismatch"),
    ("answer", "mismatched", "condition_mismatch"), ("no_facts", "unknown", "condition_unknown"),
    ("unknown_answer", "unknown", "condition_unknown"),
    ("mixed", "mismatched", "condition_mismatch"),
])
def test_conditions_never_fabricate_closed_book(event, change, status, reason):
    if change == "closed":
        event["objective"]["condition_json"] = '{"sourceAccess":"closed"}'
    elif change == "external":
        event["objective"]["condition_json"] = json.dumps({**APP_CONDITION, "externalAssistance": "none"})
    else:
        def edit(c):
            if change == "no_facts": c.pop("appDeliveryFacts")
            if change in {"assistance", "mixed"}: c["appDeliveryFacts"]["assistance"] = "hint"
            if change == "source": c["appDeliveryFacts"]["sourceExposure"] = "exposed_before_submission"
            if change == "answer": c["appDeliveryFacts"]["answerExposure"] = "exposed_before_submission"
            if change == "unknown_answer": c["appDeliveryFacts"]["answerExposure"] = "unknown"
            if change == "mixed": c["appDeliveryFacts"]["sourceExposure"] = "unknown"
        edit_json(event, "attempt", "observation_context_json", edit)
    result = interpret_attempt(**event)
    assert result["conditionStatus"] == status
    assert result["contribution"] == "unjudgeable"
    assert reason in result["reasonCodes"]


@pytest.mark.parametrize("text", ["不是资料 d1 中的原始定义 1，需要完整历史保存。", "需要完整历史保存。", "定义可以帮助我们理解材料", "prefix 资料 d1 中的原始定义 1，需要完整历史保存。 suffix"])
def test_full_equality_rejects_negation_partial_substring_and_paraphrase(event, text):
    set_response(event, text)
    event["attempt"]["result"] = "correct"
    result = interpret_attempt(**event)
    assert result["criterionResult"] == "not_met"
    assert result["contribution"] == "counter"
    assert result["historicalScorer"]["result"] == "correct"


def test_historical_wrong_can_support_typed_contract(db):
    alternate = "合法的另一种完整目标文本"
    ov = typed_objective(db, aliases=(alternate,))
    event = frozen_event(db, ov, alternate)
    result = interpret_attempt(**event)
    assert result["historicalScorer"]["result"] == "wrong"
    assert result["contribution"] == "supporting"


def test_real_historical_correct_does_not_hide_negation(db, event):
    qid = event["question"]["id"]
    text = "不是" + event["attempt"]["user_answer"]
    submitted = seed_historical_performance(qid, text, db_path=db)
    assert submitted.result == "correct"  # Historical substring scorer fact.
    before = db.read_bytes()
    result = read_evidence_ledger(db_path=db)[1]
    assert result["historicalScorer"]["result"] == "correct"
    assert result["historicalScorer"]["evaluation"]["matchRatio"] == 1.0
    assert result["criterionResult"] == "not_met" and result["contribution"] == "counter"
    assert db.read_bytes() == before


def test_real_generic_question_is_never_inferred_from_lu(db, event):
    from app.storage.repositories import insert_question
    with closing(database.get_connection(db)) as conn, conn:
        insert_question(conn, id="generic", learning_unit_id="d1-u1", type="concept_recall",
            stem="请回忆资料中的定义", answer=event["attempt"]["user_answer"], explanation="",
            source_refs_json="[]", difficulty=None, created_at="t", generation_path="rule")
    seed_historical_performance("generic", event["attempt"]["user_answer"], db_path=db)
    result = read_evidence_ledger(db_path=db)[1]
    assert result["objectiveVersionId"] is None
    assert result["observationStatus"] == "performance"
    assert result["contribution"] == "excluded"
    assert result["reasonCodes"] == ["no_explicit_objective_target"]


def test_outer_whitespace_in_accepted_text_preserves_happy_path(db):
    text = "资料 d1 中的原始定义 1，需要完整历史保存。"
    prepared = replace(candidate(), condition_json=json.dumps(APP_CONDITION),
                       criterion_json=json.dumps(criterion(" \r\n" + text + " \r\n")))
    ov = objectives.create_objective_version(prepared, db_path=db)
    event = frozen_event(db, ov)
    snapshot = json.loads(event["question"]["instrument_snapshot_json"])
    assert snapshot["standardTextAnswer"] == snapshot["answer"].strip()
    assert interpret_attempt(**event)["contribution"] == "supporting"


def test_each_complete_source_chunk_is_blocked_from_the_prompt(db):
    with closing(database.get_connection(db)) as conn, conn:
        refs = json.loads(conn.execute("SELECT source_refs_json FROM learning_units WHERE id='d1-u1'").fetchone()[0])
        text = conn.execute("SELECT content FROM chunks WHERE id='d1-c2'").fetchone()[0]
        first_text = conn.execute("SELECT content FROM chunks WHERE id='d1-c1'").fetchone()[0]
        refs.append({"chunkId": "d1-c2", "page": 2, "excerpt": text})
        conn.execute("UPDATE learning_units SET source_refs_json=? WHERE id='d1-u1'", (json.dumps(refs),))
    prepared = replace(candidate(), content_text=first_text,
        sources=(objectives.GroundingSelection("d1", "r1", "d1-u1", ("d1-c1", "d1-c2")),))
    ov = typed_objective(db, prepared)
    with pytest.raises(ValueError, match="exposes"):
        instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db)
    aligned = typed_objective(db, replace(prepared, content_text="资料中的完整定义集合"))
    assert interpret_attempt(**frozen_event(db, aligned))["contribution"] == "supporting"


@pytest.mark.parametrize("delivery", [None, {}, {"stem": "任务", "mode": [], "visibleOptions": []}])
def test_structurally_malformed_snapshot_is_excluded(event, delivery):
    edit_json(event, "question", "instrument_snapshot_json", lambda s: s.update(delivery=delivery))
    result = interpret_attempt(**event)
    assert result["contribution"] == "excluded"
    assert result["reasonCodes"] == ["snapshot_delivery_malformed"]


@pytest.mark.parametrize("bad", [{"required": ["解释为什么"]}, {}, {"type": "prose"}, None,
                                {**criterion("目标文本"), "arbitraryRubric": "解释为什么"}])
def test_historical_correct_does_not_resolve_unsupported_criterion(event, bad):
    event["objective"]["criterion_json"] = json.dumps(bad)
    result = interpret_attempt(**event)
    assert result["historicalScorer"]["result"] == "correct"
    assert result["adapterStatus"] == "unsupported"
    assert result["contribution"] == "unjudgeable"


@pytest.mark.parametrize("change", ["extra", "type", "mode", "completion", "no_elements", "duplicate", "blank_id", "empty_texts", "blank_text", "non_string", "extra_element"])
def test_strict_criterion_schema(change):
    value = criterion("目标文本")
    element = value["requiredElements"][0]
    if change == "extra": value["unknown"] = True
    if change == "type": value["type"] = "retrieval_text_set_v2"
    if change == "mode": value["responseMode"] = "choice"
    if change == "completion": value["completion"] = "any"
    if change == "no_elements": value["requiredElements"] = []
    if change == "duplicate": value["requiredElements"].append(copy.deepcopy(element))
    if change == "blank_id": element["id"] = " "
    if change == "empty_texts": element["acceptedTexts"] = []
    if change == "blank_text": element["acceptedTexts"] = ["\r\n "]
    if change == "non_string": element["acceptedTexts"] = [False]
    if change == "extra_element": element["unknown"] = 1
    with pytest.raises(ValueError): validate_criterion(value)


def test_normalization_is_minimal_and_version_owned():
    value = criterion("café\n目标文本")
    assert evaluate_text("  cafe\u0301\r\n目标文本\r\n", value) == "satisfied"
    assert evaluate_text("CAFÉ\n目标文本", value) == "not_met"
    assert evaluate_text("café  \n目标文本", value) == "not_met"
    assert normalize_text("a\rb") == "a\nb"
    value["requiredElements"].append({"id": "r2", "acceptedTexts": ["another"]})
    assert evaluate_text("café\n目标文本\nanother", value) == "unjudgeable"


@pytest.mark.parametrize("change", ["prompt", "actual_prompt", "mode", "task", "coverage", "refs", "multi_lu", "semantic_action", "multiple_elements"])
def test_alignment_and_coverage_fail_closed(event, change):
    if change == "semantic_action":
        event["objective"]["action_text"] = "用自己的话解释"
    elif change == "multiple_elements":
        edit_json(event, "objective", "criterion_json", lambda c: c["requiredElements"].append({"id": "r2", "acceptedTexts": ["another"]}))
    elif change == "multi_lu":
        def edit(g):
            extra = {**g["sources"][0], "learningUnitId": "second-lu"}
            g["sources"].append(extra)
        edit_json(event, "objective", "grounding_snapshot_json", edit)
    elif change == "actual_prompt":
        edit_json(event, "attempt", "observation_context_json", lambda c: c["deliveredInstrument"].update(stem="另一个实际题目"))
    else:
        def edit(s):
            if change == "prompt": s["delivery"]["stem"] = "另一个题目"
            if change == "mode": s["delivery"]["mode"] = "choice"
            if change == "task": s["evaluationCriterion"].pop("retrievalTask")
            if change == "refs": s["sourceRefs"] = []
            if change == "coverage":
                s["context"][0]["text"] = "只有部分材料"
                s["contextFingerprint"] = hashlib.sha256(json.dumps(s["context"], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        edit_json(event, "question", "instrument_snapshot_json", edit)
    result = interpret_attempt(**event)
    assert result["contribution"] == "unjudgeable"
    assert result["criterionResult"] == "unjudgeable"
    assert any(r in result["reasonCodes"] for r in ("coverage_unproven", "instrument_alignment_unproven", "response_representation_unsupported"))


def test_generation_rejects_unproven_contract_and_revalidates_at_write(db):
    ov = typed_objective(db)
    q = instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db)[0]
    q.stem = "请用自己的话解释"
    with pytest.raises(ValueError, match="alignment"):
        question_service.save_questions([q], db_path=db)
    for prepared in (candidate("d1-u1", "d2-u1"), replace(candidate(), action_text="解释为什么")):
        wide = typed_objective(db, prepared)
        with pytest.raises(ValueError): instruments.generate_questions_for_objective(wide["id"], "d1-u1", db_path=db)
    with pytest.raises(ValueError, match="unsupported"):
        instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db, llm_client=object())


def test_effective_standard_answer_cannot_be_replaced_by_hidden_options(db):
    ov = typed_objective(db)
    q = instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db)[0]
    q.options = [{"key": q.answer, "text": "完全不同的错误标准答案"}]
    with pytest.raises(ValueError, match="alignment"):
        question_service.save_questions([q], db_path=db)
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT count(*) FROM questions").fetchone()[0] == 0


def test_ledger_all_attempts_exact_versions_and_policy_neutrality(db, event):
    old = event["objective"]
    qid = event["question"]["id"]
    seed_historical_performance(qid, "完全无关的答案", db_path=db)
    before = read_evidence_ledger(db_path=db, objective_version_id=old["id"])
    assert [r["contribution"] for r in before] == ["supporting", "counter"]
    newer = typed_objective(db, objective_id=old["objective_id"])
    assert read_evidence_ledger(db_path=db, objective_version_id=newer["id"]) == []
    first_goal = goal(db, old)
    objectives.create_goal_version(db_path=db, outcome_text="长期学习", mode="mastery", deadline=None,
        scope={"documentIds": ["d1"]}, goal_id=first_goal["goal_id"], objective_version_ids=(old["id"],))
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE review_tasks SET created_at='2099-01-01', status='validated'")
    assert read_evidence_ledger(db_path=db, objective_version_id=old["id"]) == before
    for _ in range(3): assert read_evidence_ledger(db_path=db, objective_version_id=old["id"]) == before
    assert interpret_attempt(objective=newer, question=event["question"], attempt=event["attempt"])["contribution"] == "excluded"


def test_read_layer_uses_only_selects_and_changes_no_bytes_or_tables(db, event):
    original = checkpointed_bytes(db)
    with closing(database.get_connection(db)) as conn:
        before = list(conn.iterdump())
        schema = conn.execute("SELECT name,sql FROM sqlite_master ORDER BY name").fetchall()
        sql = []
        conn.set_trace_callback(sql.append)
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
        conn.set_authorizer(lambda action, *_: sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY)
        assert evidence_ledger_in_connection(conn)[0]["contribution"] == "supporting"
        conn.set_authorizer(None)
        conn.set_trace_callback(None)
        assert sql and all(s.lstrip().startswith("SELECT") for s in sql)
        assert list(conn.iterdump()) == before
        assert conn.execute("SELECT name,sql FROM sqlite_master ORDER BY name").fetchall() == schema
    read_evidence_ledger(db_path=db)
    assert checkpointed_bytes(db) == original


def test_real_review_replay_and_reprocess_keep_exact_historical_interpretation(live):
    path, root, doc, unit, prepared, client = live
    ov = typed_objective(path, prepared)
    q = instruments.generate_questions_for_objective(ov["id"], unit, db_path=path)[0]
    question_service.save_questions([q], db_path=path)
    seeded = seed_historical_performance(q.id, "无关的错误答案", db_path=path)
    assert seeded.weakness_item_id
    # 历史解释必须由冻结前事实提供；新验证提交不能写入未知证据。
    from tests.legacy_review_fixtures import seed_task, seed_unknown_validation, snapshot
    with closing(database.get_connection(path)) as conn, conn:
        seed_task(conn, seeded.weakness_item_id, status="awaiting_validation")
    tasks = client.get(f"/api/documents/{doc}/review-tasks").json()["tasks"]
    task = tasks[0]["id"]
    delivery = client.get(f"/api/review-tasks/{task}/validation-question")
    assert delivery.status_code == 200 and delivery.json()["stem"] == q.stem
    body = {"answer": q.answer, "idempotencyKey": "slice-2a-review"}
    frozen = snapshot(path)
    rejected = client.post(f"/api/review-tasks/{task}/validate", json=body)
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"
    assert snapshot(path) == frozen
    seed_unknown_validation(path, task, answer=q.answer, key=body["idempotencyKey"])
    result = client.post(f"/api/review-tasks/{task}/validate", json=body)
    assert result.status_code == 200
    before = read_evidence_ledger(db_path=path)
    assert result.json()['result'] == 'unknown'
    assert result.json()['taskStatus'] == 'awaiting_validation'
    assert [r["contribution"] for r in before] == ["counter", "excluded"]
    assert before[1]["attemptId"] == result.json()["attemptId"]
    assert before[1]["historicalScorer"]["provenance"] == "review_validation_api"
    newer = typed_objective(path, prepared, objective_id=ov["objective_id"])
    assert read_evidence_ledger(db_path=path, objective_version_id=newer["id"]) == []
    processed = document_processor.reprocess_document(doc, db_path=path, data_dir=root)
    assert processed.error_message is None
    assert read_evidence_ledger(db_path=path) == before
    replay = client.post(f"/api/review-tasks/{task}/validate", json=body)
    assert replay.status_code == 200 and replay.json()["replayed"]
    assert replay.json()["attemptId"] == result.json()["attemptId"]
    assert read_evidence_ledger(db_path=path) == before
