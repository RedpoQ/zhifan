"""Slice 2B: aggregate real Slice 2A contributions, never learner-state guesses."""
from __future__ import annotations

import copy
import itertools
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import document_processor, goal_objective_service as objectives
from app.services import instrument_objective_service as instruments, question_service, review_task_service
from tests.historical_performance import seed_historical_performance
from app.services.evidence_aggregation_service import (
    PROFILE_VERSION, aggregate_evidence, claim_profile_in_connection, read_claim_profile,
)
from app.services.evidence_interpretation_service import interpret_attempt, read_evidence_ledger
from app.services.retrieval_contract import INTERPRETATION_VERSION
from app.storage import database
from tests.test_evidence_interpretation import (
    edit_json, frozen_event, set_response, typed_objective,
)
from tests.test_goal_objective_model import db, live, goal


def profile(path, ov):
    return read_claim_profile(db_path=path, objective_version_id=ov["id"])


def settled_bytes(path: Path) -> bytes:
    """Bytes of the main database file once every committed WAL frame is in it.

    The database runs in WAL mode (``app/storage/wal_conversion.py``), so the main
    file legitimately lags the logical database: committed pages stay in ``-wal``
    until a connection checkpoints them, and *when* that happens is SQLite's and
    the garbage collector's decision, not the read path's. Raw bytes therefore
    measure "has a checkpoint run yet", not "did the read path write". Measured
    here: ``seed_historical_performance`` leaves a writable connection open, the
    WAL then holds three frames (pages 27-29), and closing that connection at
    collection time writes them into the main file - bytes change at page 27
    offset 4 (file offset 106500) while no row changes. A full checkpoint on both
    snapshots removes that artifact and keeps the byte-level claim: whatever the
    read path writes is still in the settled file.
    """
    with closing(sqlite3.connect(str(path), timeout=database.BUSY_TIMEOUT_SECONDS)) as conn:
        busy = conn.execute("PRAGMA wal_checkpoint(FULL)").fetchone()[0]
        assert busy == 0, "another connection blocked the checkpoint; snapshot is not settled"
    return path.read_bytes()


def schema_state(conn: sqlite3.Connection) -> tuple[object, ...]:
    """The schema markers a read path must never move."""
    return tuple(
        conn.execute(f"PRAGMA {name}").fetchone()[0]
        for name in ("schema_version", "user_version", "application_id", "journal_mode")
    )


@pytest.fixture
def event(db):
    return frozen_event(db)


def test_no_attempts_has_one_unobserved_whole_contract_dimension(db):
    ov = typed_objective(db)
    result = profile(db, ov)
    assert result["objectiveVersionId"] == ov["id"]
    assert result["profileVersion"] == PROFILE_VERSION == "zhifan_warranted_claim_profile_v1"
    assert result["interpretationVersion"] == INTERPRETATION_VERSION
    assert result["supported"] is False and result["contested"] is False
    assert result["relevantUnobserved"] is True
    assert result["requiredDimensions"] == result["unobservedDimensions"] == ["whole_contract"]
    assert result["coverageStatus"] == "unobserved"
    assert result["coverageReasonCodes"] == []
    assert all(result[key] == [] for key in (
        "supportingAttemptIds", "counterAttemptIds", "unjudgeableRecords", "excludedRecords",
    ))
    assert result["claimScope"] == {
        "objectiveVersionId": ov["id"], "taskScope": "whole_grounded_text_single_lu",
        "condition": json.loads(ov["condition_json"]),
        "observationScope": "current_instrument_delivery", "criterionType": "retrieval_text_set_v1",
    }
    assert "external_resources_unknown" in result["limitations"]
    assert "other_app_surfaces_and_prior_exposure_unknown" in result["limitations"]
    assert "whole_contract_observation_only" in result["limitations"]
    assert "per_attempt_only" not in result["limitations"]


@pytest.mark.parametrize("responses,supported,contested", [
    (["support"], True, False), (["counter"], False, True),
    (["support", "counter"], True, True), (["counter", "support"], True, True),
    (["support", "skip"], True, False), (["counter", "skip"], False, True),
    (["skip"], False, False),
])
def test_all_historical_contributions_survive_later_attempts(db, responses, supported, contested):
    ov = typed_objective(db)
    q = instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db)[0]
    question_service.save_questions([q], db_path=db)
    ids = {"support": [], "counter": [], "skip": []}
    for response in responses:
        text = {"support": q.answer, "counter": "无关答案", "skip": ""}[response]
        submitted = seed_historical_performance(q.id, text,
                                  action="skip" if response == "skip" else "answer", db_path=db)
        ids[response].append(submitted.attempt_id)
    result = profile(db, ov)
    assert (result["supported"], result["contested"]) == (supported, contested)
    assert result["supportingAttemptIds"] == sorted(ids["support"])
    assert result["counterAttemptIds"] == sorted(ids["counter"])
    assert [r["attemptId"] for r in result["excludedRecords"]] == sorted(ids["skip"])
    observed = supported or contested
    assert result["relevantUnobserved"] is (not observed)
    assert result["unobservedDimensions"] == ([] if observed else ["whole_contract"])
    assert result["coverageStatus"] == ("observed" if observed else "unobserved")


@pytest.mark.parametrize("kind,reason", [
    ("excluded", "non_performance_skip"),
    ("unjudgeable", "condition_unknown"),
    ("empty", "retrieval_response_empty"),
    ("partial", "coverage_unproven"),
])
def test_non_judgeable_records_remain_auditable_and_do_not_observe(event, kind, reason):
    if kind == "excluded":
        edit_json(event, "attempt", "observation_context_json", lambda c: c.update(observationKind="skip"))
    elif kind == "unjudgeable":
        edit_json(event, "attempt", "observation_context_json", lambda c: c.pop("appDeliveryFacts"))
    elif kind == "empty":
        set_response(event, "")
    else:
        edit_json(event, "question", "instrument_snapshot_json", lambda s: s.update(sourceRefs=[]))
    record = interpret_attempt(**event)
    result = aggregate_evidence(objective=event["objective"], interpretations=[record])
    assert result["supported"] is False and result["contested"] is False
    assert result["coverageStatus"] == "unobserved" and result["relevantUnobserved"] is True
    records = result["excludedRecords" if kind == "excluded" else "unjudgeableRecords"]
    assert records[0]["attemptId"] == record["attemptId"]
    assert reason in records[0]["reasonCodes"]


def test_duplicate_identity_and_arbitrary_order_are_deterministic(db, event):
    ov, qid = event["objective"], event["question"]["id"]
    seed_historical_performance(qid, "无关答案", db_path=db)
    seed_historical_performance(qid, "无关答案", db_path=db)  # distinct historical PKs
    seed_historical_performance(qid, "", action="skip", db_path=db)
    records = read_evidence_ledger(db_path=db)
    expected = profile(db, ov)
    assert len(expected["counterAttemptIds"]) == 2
    for order in itertools.permutations(records):
        result = aggregate_evidence(objective=ov, interpretations=[*order, copy.deepcopy(order[0])])
        assert result == expected
        assert json.dumps(result) == json.dumps(expected)
    for key in ("supportingAttemptIds", "counterAttemptIds", "limitations"):
        assert expected[key] == sorted(set(expected[key]))


def test_exact_versions_and_other_objectives_are_isolated(db, event):
    old = event["objective"]
    new = typed_objective(db, objective_id=old["objective_id"])
    other = typed_objective(db)
    frozen_event(db, other, response="无关答案")
    ledger = read_evidence_ledger(db_path=db)
    assert aggregate_evidence(objective=old, interpretations=ledger) == profile(db, old)
    assert profile(db, old)["supported"] is True
    result = aggregate_evidence(objective=new, interpretations=ledger)
    assert result == profile(db, new)
    assert result["supported"] is False and result["contested"] is False
    assert result["relevantUnobserved"] is True


def test_abstention_audit_order_and_duplicate_json_key_order_are_stable(db, event):
    ov, qid = event["objective"], event["question"]["id"]
    skipped = seed_historical_performance(qid, "", action="skip", db_path=db)
    records = read_evidence_ledger(db_path=db)
    edit_json(event, "attempt", "observation_context_json", lambda c: c.pop("appDeliveryFacts"))
    unjudgeable = interpret_attempt(**event)
    assert unjudgeable["claimScope"] is not None
    assert unjudgeable["contribution"] == "unjudgeable"
    reordered = json.loads(json.dumps(unjudgeable, sort_keys=True))
    reordered["historicalScorer"] = {"result": "irrelevant"}
    expected = aggregate_evidence(objective=ov, interpretations=[unjudgeable, records[-1]])
    for order in itertools.permutations([unjudgeable, reordered, records[-1]]):
        result = aggregate_evidence(objective=ov, interpretations=order)
        assert json.dumps(result) == json.dumps(expected)
    assert expected["unjudgeableRecords"][0]["attemptId"] == event["attempt"]["id"]
    assert expected["excludedRecords"][0]["attemptId"] == skipped.attempt_id
    assert expected["relevantUnobserved"] is True


@pytest.mark.parametrize("change", ["multiple_elements", "multi_lu", "partial_contract", "condition", "family", "action", "malformed"])
def test_unrepresentable_frozen_contract_has_unknown_coverage(event, change):
    if change == "multiple_elements":
        edit_json(event, "objective", "criterion_json", lambda c: c["requiredElements"].append(
            {"id": "r2", "acceptedTexts": ["another"]}))
    elif change == "multi_lu":
        edit_json(event, "objective", "grounding_snapshot_json", lambda g: g["sources"].append(
            {**g["sources"][0], "learningUnitId": "other-lu"}))
    elif change == "partial_contract":
        edit_json(event, "objective", "criterion_json", lambda c: c["requiredElements"][0].update(acceptedTexts=["部分文本"]))
    elif change == "condition":
        event["objective"]["condition_json"] = '{"sourceAccess":"closed"}'
    elif change == "family":
        event["objective"]["construct_family"] = "comprehension_discrimination"
    elif change == "action":
        event["objective"]["action_text"] = "解释为什么"
    else:
        event["objective"]["criterion_json"] = "not-json"
    record = interpret_attempt(**event)
    for records in ([], [record]):
        result = aggregate_evidence(objective=event["objective"], interpretations=records)
        assert result["supported"] is False and result["contested"] is False
        assert result["relevantUnobserved"] is None
        assert result["requiredDimensions"] is None and result["unobservedDimensions"] is None
        assert result["coverageStatus"] == "unknown" and result["coverageReasonCodes"]
        assert result["claimScope"] is None
        assert "required_dimensions_unknown" in result["limitations"]


def test_goal_deadline_review_and_weakness_state_do_not_change_profile(db, event):
    ov = event["objective"]
    submitted = seed_historical_performance(event["question"]["id"], "无关答案", db_path=db)
    # 画像隔离测试显式构造旧任务，退役只读查询不负责补建。
    from tests.legacy_review_fixtures import seed_task
    with closing(database.get_connection(db)) as conn, conn:
        seed_task(conn, submitted.weakness_item_id)
    before = profile(db, ov)
    first = goal(db, ov)
    objectives.create_goal_version(db_path=db, outcome_text="长期学习", mode="mastery", deadline=None,
        scope={"documentIds": ["d1"]}, goal_id=first["goal_id"], objective_version_ids=(ov["id"],))
    with closing(database.get_connection(db)) as conn, conn:
        assert conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0] > 0
        assert conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0] > 0
        conn.execute("UPDATE review_tasks SET created_at='2099-01-01', status='validated'")
        conn.execute("UPDATE weakness_items SET review_status='validated', review_count=99")
    assert profile(db, ov) == before


def test_old_scorer_cannot_determine_support_or_contestation(db):
    alias = "合法的另一种完整目标文本"
    ov = typed_objective(db, aliases=(alias,))
    event = frozen_event(db, ov, alias)
    assert interpret_attempt(**event)["historicalScorer"]["result"] == "wrong"
    assert profile(db, ov)["supported"] is True
    event2 = frozen_event(db, ov)
    bad = seed_historical_performance(event2["question"]["id"], "不是" + event2["attempt"]["user_answer"], db_path=db)
    assert bad.result == "correct"
    records = read_evidence_ledger(db_path=db)
    assert records[-1]["historicalScorer"]["evaluation"]["matchRatio"] == 1.0
    before = profile(db, ov)
    assert before["supported"] is True and before["contested"] is True
    for record in records:
        record["historicalScorer"] = {"result": "anything", "evaluation": {"matchRatio": 0.37}}
    assert aggregate_evidence(objective=ov, interpretations=records) == before


def test_conflicting_duplicate_or_unsupported_interpretation_is_rejected(event):
    record = interpret_attempt(**event)
    conflicting = {**record, "contribution": "counter"}
    for order in ([record, conflicting], [conflicting, record]):
        with pytest.raises(ValueError, match="conflicting Attempt"):
            aggregate_evidence(objective=event["objective"], interpretations=order)
    for bad in ({**record, "interpretationVersion": "future"},
                {**record, "attemptId": ""}, {**record, "contribution": "future"},
                {**record, "claimScope": None}):
        with pytest.raises(ValueError):
            aggregate_evidence(objective=event["objective"], interpretations=[bad])


def test_supported_condition_subset_retains_slice_2a_scope(event):
    condition = {"appDeliveryAssistance": "none"}
    event["objective"]["condition_json"] = json.dumps(condition)
    record = interpret_attempt(**event)
    assert record["contribution"] == "supporting"
    result = aggregate_evidence(objective=event["objective"], interpretations=[record])
    assert result["supported"] is True and result["coverageStatus"] == "observed"
    assert result["claimScope"]["condition"] == condition


def test_missing_or_unsealed_exact_version_is_rejected(db, event, tmp_path):
    for version_id in (None, "", "missing", event["objective"]["objective_id"]):
        with pytest.raises(ValueError):
            read_claim_profile(db_path=db, objective_version_id=version_id)
    with pytest.raises(ValueError):
        aggregate_evidence(objective={**event["objective"], "sealed_at": None}, interpretations=[])
    missing = tmp_path / "missing.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        read_claim_profile(db_path=missing, objective_version_id=event["objective"]["id"])
    assert not missing.exists()


def test_read_profile_is_select_only_and_changes_no_data_or_schema(db, event):
    original = settled_bytes(db)
    with closing(database.get_connection(db)) as conn:
        before = list(conn.iterdump())
        schema = schema_state(conn)
        sql = []
        conn.set_trace_callback(sql.append)
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
        conn.set_authorizer(lambda action, *_: sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY)
        assert claim_profile_in_connection(conn, objective_version_id=event["objective"]["id"])["supported"]
        conn.set_authorizer(None)
        conn.set_trace_callback(None)
        assert sql and all(s.lstrip().startswith("SELECT") for s in sql)
        assert conn.total_changes == 0
        assert list(conn.iterdump()) == before
        assert schema_state(conn) == schema
    assert profile(db, event["objective"])["supported"]
    assert settled_bytes(db) == original


def test_real_review_replay_and_reprocess_preserve_historical_profile(live):
    path, root, doc, unit, prepared, client = live
    ov = typed_objective(path, prepared)
    q = instruments.generate_questions_for_objective(ov["id"], unit, db_path=path)[0]
    question_service.save_questions([q], db_path=path)
    seeded = seed_historical_performance(q.id, "无关答案", db_path=path)
    assert seeded.weakness_item_id
    # 历史重放以冻结前任务和 unknown 验证行作为输入，保留画像精确比较。
    from tests.legacy_review_fixtures import seed_task, seed_unknown_validation, snapshot
    with closing(database.get_connection(path)) as conn, conn:
        seed_task(conn, seeded.weakness_item_id, status="awaiting_validation")
    task = client.get(f"/api/documents/{doc}/review-tasks").json()["tasks"][0]["id"]
    body = {"answer": q.answer, "idempotencyKey": "slice-2b-review"}
    frozen = snapshot(path)
    rejected = client.post(f"/api/review-tasks/{task}/validate", json=body)
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"
    assert snapshot(path) == frozen
    seed_unknown_validation(path, task, answer=q.answer, key=body["idempotencyKey"])
    submitted = client.post(f"/api/review-tasks/{task}/validate", json=body)
    assert submitted.status_code == 200
    before = profile(path, ov)
    assert submitted.json()['result'] == 'unknown'
    assert submitted.json()['taskStatus'] == 'awaiting_validation'
    assert before["supported"] is False and before["contested"] is True
    assert before["supportingAttemptIds"] == []
    assert any(row['attemptId'] == submitted.json()['attemptId'] for row in before['excludedRecords'])
    newer = typed_objective(path, prepared, objective_id=ov["objective_id"])
    assert document_processor.reprocess_document(doc, db_path=path, data_dir=root).error_message is None
    assert profile(path, ov) == before
    assert profile(path, newer)["relevantUnobserved"] is True
    replay = client.post(f"/api/review-tasks/{task}/validate", json=body)
    assert replay.status_code == 200 and replay.json()["replayed"] is True
    assert replay.json()["attemptId"] == submitted.json()["attemptId"]
    assert profile(path, ov) == before
