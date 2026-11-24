"""QA-COACH-EVAL-01 · L1 确定性合同层 —— 有 sealed Objective 绑定的路径。

为什么单独一个文件：既有的 L1 覆盖（`test_action_session.py` 等 15 项）只走
**无绑定**路径，或者用 `tests/historical_performance.py` 直接注入一个声明
``observationKind='performance'`` 的历史 Attempt。本轮要补的是产品自己的入口：

    ActionSession(start) → submit_retrieval_answer → interpret_attempt

即"用户在行动会话里提交了答案"这条真实路径上的 Answer / Evidence / 权限 /
幂等 / 版本冻结 / 上下文作用域合同。

本文件只新增测试，不改产品代码、不改既有断言。它记录三类事实：

1. **接线与不变量**（全部为必须通过项）：会话与 Instrument 的 exact 绑定、
   Attempt 归属、单事务原子性、二次提交拒绝、证据账本只读派生、材料版本
   冻结后解释不变、跨 Objective 不得借用证据。
2. **判分契约**（AGENT-EVIDENCE-01 已在本分支落地）：``answer_service`` 用
   Instrument 自己的冻结判据判分，逐字答案 → ``supporting``、不符 → ``counter``、
   skip → ``excluded/non_performance_skip``，且结论会进入 Claim Profile。
   修复前（基线 eed3212c）这条路径是 ``result='unknown'`` / ``excluded``；
   两段证据并列记录在 ``.logs/QA-COACH-EVAL-01.md`` §7.1。这里钉住**修复后**的契约：
   再回退就是判分回退，不是夹具问题。
3. **失败语义**：不符的提交只产生 ``failed_criterion`` 弱点，不产生 ReviewTask
   （R1-005 phase 1）。

夹具证据边界：这些测试是确定性合同证据，不涉及任何真实模型调用。
"""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from app.services import action_session_service as sessions
from app.services import decision_trace_service as traces
from app.services.evidence_interpretation_service import (
    evidence_ledger_in_connection,
    interpret_attempt,
    read_evidence_ledger,
)
from app.services.retrieval_contract import evaluate_text
from app.storage import database
from tests.test_action_session import (
    dump,
    read,
    rows,
    start,
    stored_question,
    submit,
)
from tests.test_deterministic_policy import make_basis  # noqa: F401  (pytest fixture)
from tests.test_goal_objective_model import db  # noqa: F401  (pytest fixture)

BOUND_SESSION_KEYS = {
    "sessionVersion", "decisionTraceId", "goalVersionId", "objectiveVersionId",
    "allocation", "fromObjectiveVersionId", "kind", "state", "attemptIds",
}


def _attempt(path, attempt_id):
    with closing(database.get_connection(path)) as conn:
        return dict(conn.execute(
            "SELECT * FROM answer_attempts WHERE id=?", (attempt_id,)).fetchone())


def _attempts(path):
    return rows(path, "answer_attempts")


def _events(path, session):
    return [event["event_type"] for event in traces.read_action_events(
        db_path=path, decision_trace_id=session["decisionTraceId"])]


def _objective_row(path, objective_version_id):
    with closing(database.get_connection(path)) as conn:
        return dict(conn.execute(
            "SELECT * FROM objective_versions WHERE id=?", (objective_version_id,)).fetchone())


def _started_retrieval(db, make_basis):
    """One started retrieval_probe session over one sealed ObjectiveVersion."""

    gv, (ov,), prepared = make_basis("unobserved")
    session = start(db, gv, prepared, prepared["basis"]["runtimeContext"])
    assert session["kind"] == "retrieval_probe"
    return gv, ov, session, stored_question(db, session)


# ---------------------------------------------------------------------------
# L1.1 Exact binding & delivery scope
# ---------------------------------------------------------------------------


def test_bound_retrieval_session_pins_one_sealed_objective_and_one_instrument(db, make_basis):
    """有绑定的会话必须指向一个已封存 ObjectiveVersion 与一个冻结 Instrument。"""

    _, ov, session, question = _started_retrieval(db, make_basis)

    sealed = _objective_row(db, ov["id"])
    assert sealed["sealed_at"], "session target must be a sealed ObjectiveVersion"
    assert sealed["construct_family"] == "retrieval_access"
    assert session["objectiveVersionId"] == ov["id"]
    assert session["state"] == "started"

    # The exact delivered content is the allowlisted stem only; the stored
    # answer, criterion and frozen sources never enter the session payload.
    criterion = json.loads(sealed["criterion_json"])
    sources = json.loads(sealed["grounding_snapshot_json"])["sources"]
    delivered = json.dumps(session, ensure_ascii=False)
    assert question["objective_version_id"] == ov["id"]
    assert question["source_refs_json"] == json.dumps(
        json.loads(question["source_refs_json"]), ensure_ascii=False)
    assert criterion["requiredElements"][0]["acceptedTexts"][0] not in delivered
    assert json.dumps(criterion, ensure_ascii=False) not in delivered
    for source in sources:
        assert source["text"] not in delivered
        assert source["chunkId"] not in delivered

    snapshot = json.loads(question["instrument_snapshot_json"])
    assert snapshot["objectiveTarget"] == {
        "objectiveId": sealed["objective_id"],
        "objectiveVersionId": ov["id"],
        "constructFamily": "retrieval_access",
        "bindingSemantics": "designed_to_observe",
    }
    assert set(session) == BOUND_SESSION_KEYS | {"question"}


def test_bound_session_delivery_never_mixes_in_another_objective(db):
    """两个密封 Objective（不同材料）并存时，会话只能携带自己那一个的材料。"""

    from tests.test_decision_trace import prepare, runtime
    from tests.test_evidence_interpretation import typed_objective
    from tests.test_goal_objective_model import candidate as objective_candidate
    from tests.test_goal_objective_model import goal as make_goal

    first = typed_objective(db)
    second = typed_objective(db, objective_candidate("d2-u1"))
    gv = make_goal(db, first, second, document_ids=["d1", "d2"])
    context = runtime(None)
    prepared = prepare(db, gv, context)
    session = start(db, gv, prepared, context)
    versions = (first, second)
    own = next(version for version in versions
               if version["id"] == session["objectiveVersionId"])
    other = next(version for version in versions if version["id"] != own["id"])

    own_sources = json.loads(own["grounding_snapshot_json"])["sources"]
    other_sources = json.loads(other["grounding_snapshot_json"])["sources"]
    own_text = {source["text"] for source in own_sources}
    assert {source["text"] for source in other_sources}.isdisjoint(own_text)

    delivered = json.dumps(session, ensure_ascii=False)
    for source in other_sources:
        assert source["text"] not in delivered
        assert source["chunkId"] not in delivered
    # The session's own frozen text is not delivered either: it is an answer key.
    for text in own_text:
        assert text not in delivered


# ---------------------------------------------------------------------------
# L1.2 Answer attribution, idempotency and atomicity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("gives_standard_text", [True, False])
def test_bound_retrieval_answer_is_attributed_to_its_own_exact_attempt(
    db, make_basis, gives_standard_text,
):
    """提交后：唯一新增的 Attempt 属于这次会话的 Instrument，且只属于它。"""

    _, ov, session, question = _started_retrieval(db, make_basis)
    before_ids = {attempt["id"] for attempt in _attempts(db)}

    answer = question["answer"] if gives_standard_text else "完全无关的一句话"
    result = submit(db, session, answer)
    answer_result = result.pop("answerResult")

    assert result["state"] == "completed"
    assert result["attemptIds"] == [answer_result.attempt_id]
    assert result["objectiveVersionId"] == ov["id"]

    after = _attempts(db)
    assert {attempt["id"] for attempt in after} - before_ids == {answer_result.attempt_id}
    attempt = _attempt(db, answer_result.attempt_id)
    assert attempt["question_id"] == question["id"]
    assert attempt["user_answer"] == answer.strip()

    context = json.loads(attempt["observation_context_json"])
    assert context["provenance"] == "action_session_execution"
    assert context["instrumentSnapshotId"] == json.loads(
        question["instrument_snapshot_json"])["id"]
    # Delivery facts are this app surface's, and they say the answer was not
    # exposed before submission.
    assert context["appDeliveryFacts"] == {
        "version": "zhifan_text_delivery_v1",
        "scope": "current_instrument_delivery",
        "sourceExposure": "none_before_submission",
        "assistance": "none",
        "answerExposure": "none_before_submission",
    }
    # AGENT-EVIDENCE-01: this Instrument now has a real verdict, so a mismatch is
    # a failure weakness (``failed_criterion``) and an exact answer is none. The
    # retired weakness *queue* still gets no ReviewTask (R1-005 phase 1).
    assert answer_result.result == ("correct" if gives_standard_text else "wrong")
    if gives_standard_text:
        assert answer_result.weakness_item_id is None
    else:
        assert answer_result.weakness_item_id is not None
        assert answer_result.weakness_evidence == "failed_criterion"
    assert rows(db, "review_tasks") == []

    # The ledger is derived from persisted facts, one record per Attempt, and it
    # now carries a real contribution instead of ``excluded``.
    ledger = read_evidence_ledger(db_path=db, objective_version_id=ov["id"])
    assert len(ledger) == 1
    assert ledger[0]["attemptId"] == answer_result.attempt_id
    assert ledger[0]["objectiveVersionId"] == ov["id"]
    assert ledger[0]["mappingStatus"] == "exact_bound_v2"
    assert ledger[0]["contribution"] == ("supporting" if gives_standard_text else "counter")
    assert ledger[0]["criterionResult"] == ("satisfied" if gives_standard_text else "not_met")

    assert _events(db, session) == ["started", "completed"]
    assert read(db, session) == result


def test_bound_session_second_submission_is_rejected_and_writes_nothing(db, make_basis):
    """幂等：同一会话第二次提交必须整体拒绝，不产生第二个 Attempt 或事件。"""

    _, _, session, question = _started_retrieval(db, make_basis)
    first = submit(db, session, question["answer"])
    first.pop("answerResult")
    before = dump(db)

    for repeat in (question["answer"], "又一次不同的答案"):
        with pytest.raises(sessions.ActionSessionError):
            submit(db, session, repeat)
        assert dump(db) == before

    assert len(_attempts(db)) == 1
    assert _events(db, session) == ["started", "completed"]
    assert read(db, session) == {**first}


def test_bound_session_empty_answer_is_atomic_and_survives(db, make_basis):
    """空答案在会话内不落库，会话仍可继续提交。"""

    from app.services.answer_service import InvalidObservationSubmission

    _, _, session, _ = _started_retrieval(db, make_basis)
    before = dump(db)
    with pytest.raises(InvalidObservationSubmission):
        submit(db, session, "   ")
    assert dump(db) == before
    assert read(db, session)["state"] == "started"
    assert _attempts(db) == []


def test_bound_session_abandon_writes_no_attempt_and_closes_the_session(db, make_basis):
    """放弃路径：只写事件，不产生证据。"""

    _, _, session, question = _started_retrieval(db, make_basis)
    abandoned = sessions.abandon_action_session(
        db_path=db, decision_trace_id=session["decisionTraceId"])
    assert abandoned["state"] == "abandoned"
    assert abandoned["attemptIds"] == []
    assert _attempts(db) == []
    with pytest.raises(sessions.ActionSessionError):
        submit(db, session, question["answer"])
    assert _attempts(db) == []


# ---------------------------------------------------------------------------
# L1.3 Authorization / addressing: no cross-trace, cross-database, cross-objective
# ---------------------------------------------------------------------------


def test_bound_submit_rejects_unknown_or_foreign_trace_without_writing(db, make_basis, tmp_path):
    """没有 exact 持久化 trace 就没有可执行的会话，任何路径都不写入。"""

    _, _, session, question = _started_retrieval(db, make_basis)
    before = dump(db)

    with pytest.raises(sessions.ActionSessionError):
        sessions.submit_retrieval_answer(
            db_path=db, decision_trace_id="decision_does_not_exist",
            user_answer=question["answer"])
    with pytest.raises(sessions.ActionSessionError):
        sessions.read_action_session(
            db_path=db, decision_trace_id="decision_does_not_exist")

    # A session started in another database is not addressable here.
    other = tmp_path / "other" / "index" / "other.sqlite3"
    database.init_database(other)
    with pytest.raises(sessions.ActionSessionError):
        sessions.submit_retrieval_answer(
            db_path=other, decision_trace_id=session["decisionTraceId"],
            user_answer=question["answer"])

    assert dump(db) == before
    assert _attempts(db) == []


def test_bound_interpretation_refuses_objective_identity_substitution(db, make_basis):
    """证据归属不能被替换：换一个密封 Objective 解释同一份 Attempt 必须拒绝。"""

    _, ov, session, question = _started_retrieval(db, make_basis)
    answer = submit(db, session, question["answer"])["answerResult"].attempt_id
    attempt = _attempt(db, answer)
    question_row = {
        "id": question["id"],
        "learning_unit_id": question["learning_unit_id"],
        "objective_version_id": question["objective_version_id"],
        "instrument_snapshot_json": question["instrument_snapshot_json"],
    }
    sealed = _objective_row(db, ov["id"])

    exact = interpret_attempt(objective=sealed, question=question_row, attempt=attempt)
    assert exact["objectiveVersionId"] == ov["id"]
    assert exact["mappingStatus"] == "exact_bound_v2"

    substituted = dict(sealed, id="objective_version_of_someone_else")
    refused = interpret_attempt(objective=substituted, question=question_row, attempt=attempt)
    assert refused["mappingStatus"] == "invalid"
    assert refused["reasonCodes"] == ["exact_sealed_objective_missing"]
    assert refused["contribution"] == "excluded"

    unbound = dict(sealed, sealed_at=None)
    assert interpret_attempt(
        objective=unbound, question=question_row, attempt=attempt,
    )["reasonCodes"] == ["exact_sealed_objective_missing"]

    # The ledger never borrows the substituted identity either.
    assert {record["objectiveVersionId"] for record in read_evidence_ledger(db_path=db)} == {ov["id"]}


# ---------------------------------------------------------------------------
# L1.4 Version / Revision freeze
# ---------------------------------------------------------------------------


def test_bound_evidence_and_session_are_frozen_against_material_change(db, make_basis):
    """提交后改动材料/当前 revision，解释与回读的会话事实必须逐字不变。"""

    _, ov, session, question = _started_retrieval(db, make_basis)
    submitted = submit(db, session, question["answer"])
    submitted.pop("answerResult")
    ledger_before = read_evidence_ledger(db_path=db)
    session_before = read(db, session)
    assert ledger_before and session_before == submitted

    sources = json.loads(ov["grounding_snapshot_json"])["sources"]
    with closing(database.get_connection(db)) as conn, conn:
        # Simulate a reprocess: new current revision, different chunk text.
        conn.execute("UPDATE documents SET current_content_revision_id='r-new' WHERE id=?",
                     (sources[0]["documentId"],))
        for source in sources:
            conn.execute("UPDATE chunks SET content=? WHERE id=?",
                         (f"改写后的材料 {source['chunkId']}", source["chunkId"]))
        # ``learning_units.content_revision_id`` stays: the sealed binding has an
        # ON UPDATE RESTRICT composite FK, which is exactly the freeze we assert.

    assert read_evidence_ledger(db_path=db) == ledger_before
    assert read(db, session) == session_before
    frozen = json.loads(_objective_row(db, ov["id"])["grounding_snapshot_json"])["sources"]
    assert [source["text"] for source in frozen] == [source["text"] for source in sources]


# ---------------------------------------------------------------------------
# L1.5 Evidence contract (AGENT-EVIDENCE-01 landed on this branch)
# ---------------------------------------------------------------------------
#
# History: on the pre-fix baseline every submission through this path was
# ``result='unknown'``/``observationKind='unknown'``, so an exact answer was
# ``excluded`` with ``observation_unknown``. The fix judges the Instrument with its
# own frozen criterion. The pre-fix FAIL and the post-fix PASS are recorded side by
# side in ``.logs/QA-COACH-EVAL-01.md`` §7.1. These tests pin the *fixed* contract;
# a regression here is a grading regression, not a fixture problem.


@pytest.mark.parametrize("exact", [True, False], ids=["exact", "mismatch"])
def test_bound_retrieval_evidence_is_supporting_or_counter_on_the_bound_path(db, make_basis, exact):
    """逐字答案 → supporting；不符 → counter；两者都不是 ``excluded``。"""

    _, ov, session, question = _started_retrieval(db, make_basis)
    answer = question["answer"] if exact else "完全无关的一句话"
    attempt_id = submit(db, session, answer)["answerResult"].attempt_id

    criterion = json.loads(_objective_row(db, ov["id"])["criterion_json"])
    # The objective's own frozen criterion agrees with the product's verdict.
    assert evaluate_text(question["answer"], criterion) == "satisfied"
    assert evaluate_text("完全无关的一句话", criterion) == "not_met"
    assert evaluate_text(answer, criterion) == ("satisfied" if exact else "not_met")

    record = next(item for item in read_evidence_ledger(db_path=db)
                  if item["attemptId"] == attempt_id)
    assert record["mappingStatus"] == "exact_bound_v2"
    assert record["observationStatus"] == "performance"
    assert record["conditionStatus"] == "matched"
    assert record["adapterStatus"] == "retrieval_text_set_v1"
    assert record["criterionResult"] == ("satisfied" if exact else "not_met")
    assert record["contribution"] == ("supporting" if exact else "counter")
    assert record["reasonCodes"] == [
        "retrieval_response_satisfied" if exact else "retrieval_response_not_met"]
    assert record["claimScope"]["taskScope"] == "whole_grounded_text_single_lu"

    with closing(database.get_connection(db)) as conn:
        conn.execute("BEGIN")
        same = next(item for item in evidence_ledger_in_connection(conn)
                    if item["attemptId"] == attempt_id)
    assert same == record


def test_bound_retrieval_verdict_reaches_the_claim_profile(db, make_basis):
    """判分结果必须进入 Claim Profile：exact → supported 且不再 relevantUnobserved。"""

    from app.services.evidence_aggregation_service import read_claim_profile

    _, ov, session, question = _started_retrieval(db, make_basis)
    submit(db, session, question["answer"])
    profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    assert profile["supported"] is True
    assert profile["contested"] is False
    assert profile["relevantUnobserved"] is False


def test_bound_retrieval_skip_is_not_a_performance_observation(db, make_basis):
    """跳过/非表现提交不得被算成证据：观察类型必须仍是 non_performance。"""

    from app.services.answer_service import submit_answer

    _, ov, session, question = _started_retrieval(db, make_basis)
    # The action-session entry point only accepts an answer; the skip action is a
    # different surface, so exercise the observation contract through it.
    submit_answer(question["id"], db_path=db, action="skip")
    record = read_evidence_ledger(db_path=db, objective_version_id=ov["id"])[0]
    assert record["observationStatus"] == "skip"
    assert record["contribution"] == "excluded"
    assert record["reasonCodes"] == ["non_performance_skip"]
