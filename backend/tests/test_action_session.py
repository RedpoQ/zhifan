"""4B1 execution over real Policy, frozen Instruments and ordinary Attempts."""
from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from threading import Event

import pytest

from app.services import action_session_service as sessions
from app.services import decision_trace_service as traces
from tests.legacy_review_fixtures import snapshot, seed_task, seed_validation
from app.services import (
    answer_service, review_task_service, review_validation_service, weakness_write_service,
)
from app.services.answer_service import InvalidObservationSubmission, submit_answer
from app.services.deterministic_policy_service import evaluate_policy
from app.services.evidence_aggregation_service import read_claim_profile
from app.services.evidence_interpretation_service import read_evidence_ledger
from app.storage import database, insert_question
from app.storage.history import SupersededScopeError
from tests.test_decision_trace import append, prepare, question, record, candidate as trace_candidate, runtime
from tests.test_deterministic_policy import make_basis, selected
from tests.test_evidence_interpretation import typed_objective
from tests.test_goal_objective_model import candidate, db, goal


def start(path, gv, prepared=None, context=None):
    context = runtime() if context is None else context
    prepared = prepared or prepare(path, gv, context)
    return sessions.start_action_session(
        db_path=path, goal_version_id=gv["id"], runtime_context=context,
        expected_basis_fingerprint=prepared["fingerprint"])


def read(path, session):
    return sessions.read_action_session(db_path=path, decision_trace_id=session["decisionTraceId"])


def submit(path, session, answer):
    return sessions.submit_retrieval_answer(
        db_path=path, decision_trace_id=session["decisionTraceId"], user_answer=answer)


def complete(path, session):
    return sessions.complete_grounded_review(db_path=path, decision_trace_id=session["decisionTraceId"])


def abandon(path, session):
    return sessions.abandon_action_session(db_path=path, decision_trace_id=session["decisionTraceId"])


def dump(path):
    with closing(database.get_connection(path)) as conn:
        return list(conn.iterdump())


def rows(path, table):
    with closing(database.get_connection(path)) as conn:
        return [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]


def stored_question(path, session):
    return next(q for q in rows(path, "questions") if q["id"] == session["question"]["questionId"])


@pytest.mark.parametrize("states,current", [
    (("unobserved",), None), (("counter",), None),
    (("supported", "unobserved"), 0), (("supported", "counter"), 0),
    (("unobserved", "counter"), 0),
])
def test_start_recomputes_policy_and_records_exact_selection(db, make_basis, states, current):
    gv, versions, prepared = make_basis(*states, current=current)
    context = prepared["basis"]["runtimeContext"]
    decision = evaluate_policy(prepared["basis"])
    chosen = selected(decision)
    attempts_before = rows(db, "answer_attempts")
    session = start(db, gv, prepared, context)
    assert session["state"] == "started"
    assert session["goalVersionId"] == gv["id"]
    assert session["objectiveVersionId"] == chosen["targetObjectiveVersionId"]
    assert session["fromObjectiveVersionId"] == chosen["fromObjectiveVersionId"]
    assert session["allocation"] == chosen["allocation"]
    assert session["kind"] == chosen["actionSpec"]["kind"]
    trace = traces.get_decision_trace(db_path=db, decision_trace_id=session["decisionTraceId"])
    assert trace["basis"] == prepared["basis"] and trace["basis_fingerprint"] == prepared["fingerprint"]
    assert trace["candidates"] == decision["candidates"]
    assert trace["selected_candidate_id"] == chosen["id"]
    assert trace["reasonCodes"] == decision["reasonCodes"]
    assert trace["provenance"] == decision["provenance"]
    events = traces.read_action_events(db_path=db, decision_trace_id=trace["id"])
    assert len(events) == 1 and events[0]["event_type"] == "started"
    assert events[0]["attemptIds"] == [] and events[0]["provenance"] == sessions.PROVENANCE
    assert rows(db, "answer_attempts") == attempts_before
    before = dump(db)
    assert read(db, session) == session
    assert dump(db) == before


def test_retrieval_delivery_is_allowlisted_and_one_exact_frozen_instrument(db, make_basis):
    gv, (ov,), _ = make_basis("unobserved")
    schema = [line for line in dump(db) if line.startswith("CREATE")]
    session = start(db, gv)
    q = stored_question(db, session)
    assert len(rows(db, "questions")) == 1
    assert q["objective_version_id"] == ov["id"]
    snapshot = json.loads(q["instrument_snapshot_json"])
    assert snapshot["objectiveTarget"]["objectiveVersionId"] == ov["id"]
    assert set(session) == {"sessionVersion", "decisionTraceId", "goalVersionId", "objectiveVersionId",
                            "allocation", "fromObjectiveVersionId", "kind", "state", "attemptIds", "question"}
    assert session["question"] == {"questionId": q["id"], "stem": q["stem"], "interactionMode": "text"}
    sources = json.loads(ov["grounding_snapshot_json"])["sources"]
    delivered = json.dumps(session, ensure_ascii=False)
    assert q["answer"] not in delivered
    assert all(s["text"] not in delivered and s["chunkId"] not in delivered for s in sources)
    assert rows(db, "answer_attempts") == []
    assert [line for line in dump(db) if line.startswith("CREATE")] == schema
    with closing(database.get_connection(db)) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE questions SET id='other' WHERE id=?", (q["id"],))


@pytest.mark.parametrize("change", ["target_support", "alternative_counter", "excluded_skip"])
def test_stale_start_reuses_3a_gate_and_writes_nothing(db, make_basis, change):
    gv, versions, prepared = make_basis("unobserved", "unobserved", current=0)
    target = versions[1] if change == "alternative_counter" else versions[0]
    q = question(db, target)
    if change == "excluded_skip":
        submit_answer(q.id, db_path=db, action="skip")
    else:
        submit_answer(q.id, q.answer if change == "target_support" else "无关", db_path=db)
    before = dump(db)
    with pytest.raises(traces.StaleDecisionBasisError):
        start(db, gv, prepared, prepared["basis"]["runtimeContext"])
    assert dump(db) == before
    # A fresh start can only follow the newly evaluated selection.
    fresh = prepare(db, gv, prepared["basis"]["runtimeContext"])
    expected = selected(evaluate_policy(fresh["basis"]))
    session = start(db, gv, fresh, fresh["basis"]["runtimeContext"])
    assert session["kind"] == expected["actionSpec"]["kind"]
    assert session["objectiveVersionId"] == expected["targetObjectiveVersionId"]


@pytest.mark.parametrize("state", ["supported", "unknown", "contested", "empty"])
def test_no_active_policy_action_rejects_without_trace(db, make_basis, state):
    gv, _, _ = make_basis(*(() if state == "empty" else (state,)))
    before = dump(db)
    with pytest.raises(sessions.ActionSessionError):
        start(db, gv)
    assert dump(db) == before


@pytest.mark.parametrize("correct", [True, False])
def test_retrieval_completion_attributes_only_its_new_normal_attempt(db, make_basis, correct):
    gv, (ov,), _ = make_basis("unobserved")
    session = start(db, gv)
    q = stored_question(db, session)
    unrelated = question(db, ov)
    outside = submit_answer(unrelated.id, unrelated.answer, db_path=db)
    # Once started, changing the Claim/Policy does not retroactively gate the
    # session. Its original Question's ordinary execution gate still applies.
    result = submit(db, session, q["answer"] if correct else "无关")
    assert result["state"] == "completed"
    answer = result.pop("answerResult")
    assert result["attemptIds"] == [answer.attempt_id] and outside.attempt_id not in result["attemptIds"]
    assert "nextAction" not in result and "question" not in result
    attempt = next(a for a in rows(db, "answer_attempts") if a["id"] == answer.attempt_id)
    assert attempt["question_id"] == q["id"]
    context = json.loads(attempt["observation_context_json"])
    assert context["provenance"] == "action_session_execution"
    # AGENT-EVIDENCE-01: the frozen whole-text Instrument has a criterion, so the
    # Attempt is a performance observation and the owner's scorer did run.
    assert context["observationKind"] == "performance"
    assert context['scorerRan'] is True
    assert context["evaluationCriterion"]["identity"] == (
        "frozen_objective_retrieval_text_set_v1")
    assert context["appDeliveryFacts"]["sourceExposure"] == "none_before_submission"
    assert json.loads(q["instrument_snapshot_json"])["objectiveTarget"]["objectiveVersionId"] == ov["id"]
    assert answer.result == ("correct" if correct else "wrong")
    assert (answer.weakness_item_id is None) is correct
    assert read(db, session) == result
    events = traces.read_action_events(db_path=db, decision_trace_id=session["decisionTraceId"])
    assert [e["event_type"] for e in events] == ["started", "completed"]
    assert events[-1]["attemptIds"] == [answer.attempt_id]
    # This test owns attribution, so it reads the ledger entry for *this* Attempt
    # rather than the whole claim, which also sees the unrelated one.
    item = next(
        record for record in read_evidence_ledger(db_path=db, objective_version_id=ov["id"])
        if record["attemptId"] == answer.attempt_id
    )
    assert item["contribution"] == ("supporting" if correct else "counter")
    profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    assert profile['relevantUnobserved'] is False
    assert len(rows(db, "decision_traces")) == 1


def test_empty_answer_is_atomic_and_session_can_still_be_submitted(db, make_basis):
    gv, _, _ = make_basis("unobserved")
    session = start(db, gv)
    before = dump(db)
    with pytest.raises(InvalidObservationSubmission):
        submit(db, session, " ")
    assert dump(db) == before and read(db, session)["state"] == "started"
    assert submit(db, session, "无关")["state"] == "completed"


def test_review_only_exposes_exact_frozen_material_and_never_creates_evidence(db, make_basis):
    gv, (ov,), _ = make_basis("counter")
    # Review needs historical grounding, not current document availability.
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE chunks SET content='新的文本'")
        conn.execute("UPDATE learning_units SET summary='额外摘要'")
        conn.execute("UPDATE documents SET status='failed', current_content_revision_id='later'")
    before_facts = {table: rows(db, table) for table in ("questions", "answer_attempts", "weakness_items", "review_tasks")}
    before_profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    before_ledger = read_evidence_ledger(db_path=db, objective_version_id=ov["id"])
    session = start(db, gv)
    assert session["material"] == json.loads(ov["grounding_snapshot_json"])["sources"]
    assert "新的文本" not in json.dumps(session, ensure_ascii=False)
    assert "额外摘要" not in json.dumps(session, ensure_ascii=False)
    assert "question" not in session
    assert read(db, session) == session
    result = complete(db, session)
    assert result["state"] == "completed" and result["attemptIds"] == []
    assert "material" not in result and "nextAction" not in result
    assert read_claim_profile(db_path=db, objective_version_id=ov["id"]) == before_profile
    assert read_evidence_ledger(db_path=db, objective_version_id=ov["id"]) == before_ledger
    assert {table: rows(db, table) for table in before_facts} == before_facts
    # 4B1 does not implement BUILD -> probe or choose a next action.
    decision = evaluate_policy(prepare(db, gv)["basis"])
    assert selected(decision)["actionSpec"]["kind"] == "review_grounded_material"
    assert len(rows(db, "decision_traces")) == 1


@pytest.mark.parametrize("state", ["unobserved", "counter"])
def test_abandonment_records_behavior_only_and_preserves_prepared_question(db, make_basis, state):
    gv, (ov,), _ = make_basis(state)
    session = start(db, gv)
    profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    facts = {table: rows(db, table) for table in ("questions", "answer_attempts", "weakness_items", "review_tasks")}
    result = abandon(db, session)
    assert result["state"] == "abandoned" and result["attemptIds"] == []
    assert read(db, session) == result
    assert read_claim_profile(db_path=db, objective_version_id=ov["id"]) == profile
    assert {table: rows(db, table) for table in facts} == facts


@pytest.mark.parametrize("state,terminal", [("unobserved", "completed"), ("counter", "completed"),
                                            ("unobserved", "abandoned"), ("counter", "abandoned")])
def test_invalid_lifecycle_and_wrong_completion_method_never_write(db, make_basis, state, terminal):
    gv, _, _ = make_basis(state)
    session = start(db, gv)
    before = dump(db)
    with pytest.raises(sessions.ActionSessionError):
        complete(db, session) if state == "unobserved" else submit(db, session, "无关")
    assert dump(db) == before
    if terminal == "abandoned":
        abandon(db, session)
    elif state == "unobserved":
        submit(db, session, "无关")
    else:
        complete(db, session)
    before = dump(db)
    for operation in (lambda: complete(db, session), lambda: submit(db, session, "无关"), lambda: abandon(db, session)):
        with pytest.raises(sessions.ActionSessionError):
            operation()
        assert dump(db) == before
    trace = traces.get_decision_trace(db_path=db, decision_trace_id=session["decisionTraceId"])
    with pytest.raises(sqlite3.IntegrityError):
        append(db, trace, "started")
    assert dump(db) == before


def test_missing_and_unstarted_caller_traces_are_not_executable_sessions(db, make_basis):
    gv, (ov,), _ = make_basis("unobserved")
    trace = record(db, gv, [trace_candidate(ov)])
    before = dump(db)
    for identity in (trace["id"], "missing"):
        session = {"decisionTraceId": identity}
        for operation in (lambda: read(db, session), lambda: complete(db, session), lambda: abandon(db, session),
                          lambda: submit(db, session, "无关")):
            with pytest.raises(sessions.ActionSessionError):
                operation()
            assert dump(db) == before


@pytest.mark.parametrize("state", ["unobserved", "counter"])
def test_exact_versions_survive_newer_definitions_and_reopen(db, make_basis, state):
    gv, (old,), _ = make_basis(state)
    new = typed_objective(db, replace(candidate(), content_text="新版目标"), objective_id=old["objective_id"])
    newer_goal = goal(db, new, goal_id=gv["goal_id"])
    session = start(db, gv)
    assert session["goalVersionId"] == gv["id"] != newer_goal["id"]
    assert session["objectiveVersionId"] == old["id"] != new["id"]
    assert read(db, session) == session
    if state == "unobserved":
        q = stored_question(db, session)
        submit(db, session, q["answer"])
        # The exact answer supports the sealed version the Instrument was frozen
        # against, and must not leak into the newer definition of the same idea.
        assert read_claim_profile(db_path=db, objective_version_id=old["id"])["supported"]
        assert not read_claim_profile(db_path=db, objective_version_id=new["id"])["supported"]
    else:
        assert session["material"] == json.loads(old["grounding_snapshot_json"])["sources"]
        complete(db, session)
    trace = traces.get_decision_trace(db_path=db, decision_trace_id=session["decisionTraceId"])
    assert trace["basis"]["goalVersion"]["id"] == gv["id"]
    assert trace["target_objective_version_id"] == old["id"]


@pytest.mark.parametrize("phase", ["generation", "question_saved", "started_event"])
def test_start_failures_roll_back_trace_question_snapshot_and_event(db, make_basis, monkeypatch, phase):
    gv, _, _ = make_basis("unobserved")
    name = {"generation": "generate_questions_for_objective_in_connection",
            "question_saved": "save_questions_in_connection", "started_event": None}[phase]
    owner = sessions if name else traces
    name = name or "append_action_event_in_connection"
    original = getattr(owner, name)

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("injected after write boundary")

    before = dump(db)
    with monkeypatch.context() as patch:
        patch.setattr(owner, name, fail)
        with pytest.raises(RuntimeError, match="injected"):
            start(db, gv)
    assert dump(db) == before
    assert start(db, gv)["state"] == "started"


@pytest.mark.parametrize("state,phase", [("unobserved", "attempt"), ("unobserved", "terminal"),
                                         ("counter", "terminal")])
def test_terminal_failure_rolls_back_all_attempt_weakness_and_event_writes(db, make_basis, monkeypatch, state, phase):
    gv, _, _ = make_basis(state)
    session = start(db, gv)
    owner, name = ((sessions, "submit_answer_in_connection") if phase == "attempt"
                   else (traces, "append_action_event_in_connection"))
    original = getattr(owner, name)

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("injected after write boundary")

    before = dump(db)
    with monkeypatch.context() as patch:
        patch.setattr(owner, name, fail)
        with pytest.raises(RuntimeError, match="injected"):
            submit(db, session, "无关") if state == "unobserved" else complete(db, session)
    assert dump(db) == before and read(db, session)["state"] == "started"
    result = submit(db, session, "无关") if state == "unobserved" else complete(db, session)
    assert result["state"] == "completed"


def test_current_revision_gate_rejects_start_or_submission_without_partial_history(db, make_basis):
    gv, _, _ = make_basis("unobserved")
    session = start(db, gv)
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE documents SET current_content_revision_id='later' WHERE id='d1'")
    before = dump(db)
    with pytest.raises(SupersededScopeError):
        start(db, gv)
    assert dump(db) == before
    with pytest.raises(SupersededScopeError):
        submit(db, session, "无关")
    assert dump(db) == before
    assert abandon(db, session)["state"] == "abandoned"


def test_start_serializes_before_competing_attempt_and_freezes_original_basis(db, make_basis, monkeypatch):
    gv, (ov,), prepared = make_basis("unobserved")
    q = question(db, ov)
    reserved, release, attempt_entered = Event(), Event(), Event()
    original = sessions.evaluate_policy

    def blocked_policy(basis):
        reserved.set()
        assert release.wait(5)
        return original(basis)

    def competing_answer():
        attempt_entered.set()
        return submit_answer(q.id, q.answer, db_path=db)

    monkeypatch.setattr(sessions, "evaluate_policy", blocked_policy)
    with ThreadPoolExecutor(max_workers=2) as pool:
        started = pool.submit(start, db, gv, prepared)
        try:
            assert reserved.wait(5)
            attempt = pool.submit(competing_answer)
            assert attempt_entered.wait(5)
            assert not attempt.done()
        finally:
            release.set()
        session, answer = started.result(timeout=10), attempt.result(timeout=10)
    trace = traces.get_decision_trace(db_path=db, decision_trace_id=session["decisionTraceId"])
    assert trace["basis"] == prepared["basis"]
    assert answer.result == "correct"
    # The basis was frozen before this Attempt and must keep saying "unsupported";
    # a fresh read of the claim must see the new support.
    assert trace["basis"]["objectives"][0]["claimProfile"]["supported"] is False
    assert read_claim_profile(db_path=db, objective_version_id=ov["id"])["supported"]
    assert answer.attempt_id not in read(db, session)["attemptIds"]


def test_competing_submission_and_abandonment_have_one_terminal_and_no_orphan_attempt(db, make_basis):
    gv, _, _ = make_basis("unobserved")
    session = start(db, gv)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit, db, session, "无关"), pool.submit(abandon, db, session)]
        outcomes = []
        for future in futures:
            try:
                outcomes.append(future.result(timeout=10))
            except sessions.ActionSessionError:
                outcomes.append(None)
    assert sum(result is not None for result in outcomes) == 1
    final = read(db, session)
    assert len(rows(db, "answer_attempts")) == (1 if final["state"] == "completed" else 0)
    assert len(rows(db, "action_events")) == 2


def test_retrieval_completion_wires_review_evidence_in_the_same_transaction(
    db, make_basis, monkeypatch,
):
    gv, _, _ = make_basis("unobserved")
    session = start(db, gv)
    q = stored_question(db, session)
    calls = []
    original = review_task_service.sync_review_task_evidence_in_connection

    def record(conn, **kwargs):
        calls.append({"in_transaction": conn.in_transaction, **kwargs})
        return original(conn, **kwargs)

    monkeypatch.setattr(review_task_service, "sync_review_task_evidence_in_connection", record)
    # 会话写入继续在自身事务内保存 Attempt，退役 Review 同步入口不应再调用。
    evidence_calls = []
    original_insert = answer_service.insert_answer_attempt

    def record_attempt(conn, **kwargs):
        evidence_calls.append({"in_transaction": conn.in_transaction, **kwargs})
        return original_insert(conn, **kwargs)

    monkeypatch.setattr(answer_service, "insert_answer_attempt", record_attempt)
    result = submit(db, session, q["answer"])

    assert result["state"] == "completed"
    assert calls == []
    assert len(evidence_calls) == 1
    assert evidence_calls[0]["in_transaction"] is True
    assert evidence_calls[0]["id"] == result["answerResult"].attempt_id
    assert evidence_calls[0]["result"] == result["answerResult"].result
    assert result["answerResult"].weakness_item_id is None
    assert rows(db, "weakness_items") == []
    assert rows(db, "review_tasks") == []


# ---------------------------------------------------------------------------
# ReviewTask integration on real execution paths
#
# The retrieval probe is an unscored recall instrument by contract: every
# objective probe is generated as ``concept_recall`` and
# ``answer_service._judge_persisted_text_answer`` returns ``unknown`` for
# anything that is not a self-contained binary judgment. The ActionSession path
# therefore cannot produce ``wrong``/``partial``, so it can neither create nor
# reopen a ReviewTask. The tests below pin that limitation on the real session
# path (start_action_session -> submit_retrieval_answer), then cover the scored
# write path that calls the same Review-domain entry in its own transaction.
# ---------------------------------------------------------------------------

JUDGMENT_STEM = "命题：核心概念需要结合适用条件理解。请只输入“正确”或“错误”。"


def _seed_judgment_question(path, *, question_id: str = "question-scored-review") -> str:
    """Persist one answerable binary judgment question in the fixture document."""
    with closing(database.get_connection(path)) as conn, conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id="d1-u1",
            type="judgment",
            interaction_mode="text",
            stem=JUDGMENT_STEM,
            answer="正确",
            explanation="解释",
            options_json="[]",
            correct_answers_json="[]",
            source_refs_json="[]",
            difficulty=None,
            created_at="2026-01-01T00:00:00+00:00",
        )
    return question_id


def _validated_task(path, task_id: str) -> dict:
    """显式种下冻结前验证，公开 E2 入口只验证历史重放。"""
    seed_validation(path, task_id, key="action-session-validated")
    submitted = review_validation_service.submit_review_validation(
        task_id,
        answer="正确",
        answer_payload={},
        idempotency_key="action-session-validated",
        db_path=path,
    )
    assert submitted is not None
    assert submitted.task_status == "validated"
    assert submitted.replayed is True
    return rows(path, "review_tasks")[0]


@pytest.mark.parametrize("choice", ["garbage", "exact", "judgment_word"])
def test_probe_execution_is_judged_and_never_creates_a_review_task(db, make_basis, choice):
    gv, _, _ = make_basis("unobserved")
    session = start(db, gv)
    q = stored_question(db, session)
    assert q["type"] == "concept_recall"
    answer, expected = {
        "garbage": ("完全错误的无关内容", "wrong"),
        "exact": (q["answer"], "correct"),
        "judgment_word": ("正确", "wrong"),
    }[choice]

    result = submit(db, session, answer)

    # AGENT-EVIDENCE-01: the frozen retrieval_text_set_v1 criterion is the standard,
    # so this is a judged performance rather than an unscored submission. A wrong
    # answer records criterion failure; the retired Review queue is still untouched.
    assert result["state"] == "completed"
    assert result["answerResult"].result == expected
    assert (result["answerResult"].weakness_item_id is None) is (expected == "correct")
    assert rows(db, "review_tasks") == []
    assert len(rows(db, "weakness_items")) == (0 if expected == "correct" else 1)
    assert [a["result"] for a in rows(db, "answer_attempts")] == [expected]
    assert len(rows(db, "action_events")) == 2

    before = dump(db)
    with pytest.raises(sessions.ActionSessionError):
        submit(db, session, "再次提交")
    assert dump(db) == before


def test_probe_execution_does_not_reopen_or_create_tasks(db, make_basis):
    """An existing validated task keeps its exact state across a probe run."""
    question_id = _seed_judgment_question(db)
    created = submit_answer(question_id, "错误", db_path=db)
    assert created is not None and created.result == "wrong"
    assert created.weakness_item_id is not None

    # 新失败不建任务；测试已有历史行时必须显式 seed。
    assert rows(db, "review_tasks") == []
    with closing(database.get_connection(db)) as conn, conn:
        task_id = seed_task(conn, created.weakness_item_id)
    validated_row = _validated_task(db, task_id)
    assert validated_row["status"] == "validated"

    gv, _, _ = make_basis("unobserved")
    session = start(db, gv)
    probe = submit(db, session, "无关内容")

    assert probe["answerResult"].result == "wrong"
    # Exactly the one scored task, byte-identical to its validated state.
    assert len(rows(db, "review_tasks")) == 1
    assert rows(db, "review_tasks")[0] == validated_row


def test_scored_failure_creates_then_reopens_the_same_review_task(db):
    """评分失败继续写证据，但不会创建或重开退役任务。"""
    question_id = _seed_judgment_question(db)

    first = submit_answer(question_id, "错误", db_path=db)
    assert first is not None and first.result == "wrong"
    tasks = rows(db, "review_tasks")
    # 新证据不再建立任务，显式旧任务也不再随新失败重新打开。
    assert tasks == []
    assert [row["id"] for row in rows(db, "answer_attempts")] == [first.attempt_id]
    assert [row["attempt_id"] for row in rows(db, "weakness_items")] == [first.attempt_id]
    with closing(database.get_connection(db)) as conn, conn:
        task_id = seed_task(conn, first.weakness_item_id)
    validated_row = _validated_task(db, task_id)

    # A correct answer must not touch a validated task.
    correct = submit_answer(question_id, "正确", db_path=db)
    assert correct is not None and correct.result == "correct"
    assert rows(db, "review_tasks")[0] == validated_row

    # 新的真实失败只更新薄弱证据，历史任务和验证记录保持冻结。
    second = submit_answer(question_id, "错误", db_path=db)
    assert second is not None and second.result == "wrong"
    reopened = rows(db, "review_tasks")
    assert len(reopened) == 1
    assert reopened[0]["id"] == validated_row["id"]
    assert reopened[0] == validated_row
    assert reopened[0]["status"] == "validated"
    assert reopened[0]["source_attempt_id"] == first.attempt_id
    assert [row["attempt_id"] for row in rows(db, "weakness_items")] == [second.attempt_id]
    assert reopened[0]["validation_attempt_id"] == validated_row["validation_attempt_id"]
    assert reopened[0]["validation_count"] == validated_row["validation_count"]
    assert reopened[0]["validated_at"] == validated_row["validated_at"]


def test_scored_write_rollback_keeps_attempt_weakness_and_task_consistent(db, monkeypatch):
    question_id = _seed_judgment_question(db)
    # 原来的 Review 同步已退出写路径，在保留的 Weakness 写入后注入失败验证回滚。
    original = weakness_write_service.insert_weakness_item
    written = []

    def insert_then_fail(conn, **kwargs):
        original(conn, **kwargs)
        written.append(dict(conn.execute("SELECT * FROM weakness_items WHERE id=?", (kwargs["id"],)).fetchone()))
        raise RuntimeError("injected after weakness write")

    monkeypatch.setattr(weakness_write_service, "insert_weakness_item", insert_then_fail)

    with pytest.raises(RuntimeError, match="injected after weakness write"):
        submit_answer(question_id, "错误", db_path=db)

    assert len(written) == 1
    assert written[0]["question_id"] == question_id
    assert written[0]["review_status"] == "pending"
    assert rows(db, "answer_attempts") == []
    assert rows(db, "weakness_items") == []
    assert rows(db, "review_tasks") == []

    monkeypatch.undo()
    retry = submit_answer(question_id, "错误", db_path=db)
    assert retry is not None and retry.result == "wrong"
    attempts = rows(db, "answer_attempts")
    weaknesses = rows(db, "weakness_items")
    tasks = rows(db, "review_tasks")
    assert [a["id"] for a in attempts] == [retry.attempt_id]
    assert [w["attempt_id"] for w in weaknesses] == [retry.attempt_id]
    assert tasks == []
    assert retry.weakness_item_id == weaknesses[0]["id"]


def test_probe_submission_rollback_leaves_no_attempt_weakness_or_task(db, make_basis, monkeypatch):
    gv, _, _ = make_basis("unobserved")
    session = start(db, gv)
    original = traces.append_action_event_in_connection
    calls = {"count": 0}

    def fail_after_attempt(conn, **kwargs):
        calls["count"] += 1
        original(conn, **kwargs)
        raise RuntimeError("injected after the completion event")

    monkeypatch.setattr(traces, "append_action_event_in_connection", fail_after_attempt)

    with pytest.raises(RuntimeError, match="injected after the completion event"):
        submit(db, session, "无关内容")

    assert calls["count"] == 1
    assert rows(db, "answer_attempts") == []
    assert rows(db, "weakness_items") == []
    assert rows(db, "review_tasks") == []
    assert read(db, session)["state"] == "started"

    monkeypatch.undo()
    result = submit(db, session, "无关内容")
    assert result["state"] == "completed"
    assert len(rows(db, "answer_attempts")) == 1
    assert rows(db, "review_tasks") == []
