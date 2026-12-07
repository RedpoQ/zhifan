"""Product states over real sealed definitions, 2B profiles and 3B selections."""
from __future__ import annotations

import copy
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from app.services import learning_loop_projection_service as projection
from app.services.answer_service import submit_answer
from app.services.deterministic_policy_service import evaluate_policy
from app.storage import database
from tests.test_decision_trace import question
from tests.test_deterministic_policy import make_basis, selected
from tests.test_evidence_interpretation import typed_objective
from tests.test_goal_objective_model import candidate, db, goal
from tests.test_material_set_instrument import multi_source_objective


def read(path, gv, current=None):
    return projection.read_learning_loop_projection(
        db_path=path, goal_version_id=gv["id"], current_objective_version_id=current,
    )


@pytest.mark.parametrize("states,state", [
    (("unobserved",), "policy_action"),
    (("counter",), "policy_action"),
    (("supported",), "no_active_action"),
    (("supported", "supported"), "no_active_action"),
    ((), "no_active_action"),
    (("unknown",), "abstention"),
    (("contested",), "abstention"),
    (("supported", "contested", "unknown"), "abstention"),
    (("unknown", "counter"), "policy_action"),
    (("contested", "unobserved"), "policy_action"),
])
def test_product_states_exact_identities_and_safe_output(db, make_basis, states, state):
    gv, versions, prepared = make_basis(*states)
    decision = evaluate_policy(prepared["basis"])
    result = read(db, gv)
    assert result["state"] == state
    assert result["projectionVersion"] == "zhifan_learning_loop_projection_v1"
    assert result["policyVersion"] == decision["policyVersion"]
    assert result["goalId"] == gv["goal_id"] and result["goalVersionId"] == gv["id"]
    assert result["reasonCodes"] == decision["reasonCodes"]
    assert set(result) == {"projectionVersion", "policyVersion", "goalId", "goalVersionId",
                           "state", "reasonCodes", "objectives", "action"}
    assert [item["objectiveVersionId"] for item in result["objectives"]] == sorted(v["id"] for v in versions)
    for item in result["objectives"]:
        ov = next(v for v in versions if v["id"] == item["objectiveVersionId"])
        assert set(item) == {"objectiveId", "objectiveVersionId", "actionText", "contentText", "reasonCodes"}
        assert item["objectiveId"] == ov["objective_id"]
        assert (item["actionText"], item["contentText"]) == (ov["action_text"], ov["content_text"])
        assert item["reasonCodes"] == decision["candidateReasonCodes"][f"objective:{ov['id']}"]
    if state == "policy_action":
        action = result["action"]
        chosen = selected(decision)
        assert set(action) == {"allocation", "kind", "targetObjectiveVersionId", "fromObjectiveVersionId"}
        assert action["allocation"] == chosen["allocation"] == "SELECT"
        assert action["kind"] == chosen["actionSpec"]["kind"]
        assert action["targetObjectiveVersionId"] == chosen["targetObjectiveVersionId"]
        assert action["fromObjectiveVersionId"] is None
    else:
        assert result["action"] is None


@pytest.mark.parametrize("states,current", [
    (("supported", "counter"), 0),
    (("unknown", "unobserved"), 0),
    (("unobserved", "counter"), 0),
    (("counter", "unobserved"), 0),
    (("counter", "unobserved"), None),
    (("counter", "counter"), None),
    (("unobserved", "unobserved"), None),
])
def test_projects_selected_policy_action_without_reselection(db, make_basis, states, current):
    gv, versions, prepared = make_basis(*states, current=current)
    chosen = selected(evaluate_policy(prepared["basis"]))
    result = read(db, gv, versions[current]["id"] if current is not None else None)
    assert result["state"] == "policy_action"
    for key in ("allocation", "targetObjectiveVersionId", "fromObjectiveVersionId"):
        assert result["action"][key] == chosen[key]
    assert result["action"]["kind"] == chosen["actionSpec"]["kind"]


def test_old_goal_and_objective_versions_keep_frozen_labels_and_evidence(db, make_basis):
    gv, (old,), _ = make_basis("supported")
    before = read(db, gv)
    newer = typed_objective(db, replace(candidate(), content_text="新版目标文本"),
                            objective_id=old["objective_id"])
    newer_goal = goal(db, newer, goal_id=gv["goal_id"])
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE documents SET status='failed', current_content_revision_id='later'")
        conn.execute("UPDATE chunks SET content='后来修改的材料'")
    assert read(db, gv) == before
    result = read(db, newer_goal)
    assert result["goalId"] == before["goalId"] and result["goalVersionId"] == newer_goal["id"]
    assert result["objectives"][0]["objectiveId"] == old["objective_id"]
    assert result["objectives"][0]["objectiveVersionId"] == newer["id"]
    assert result["objectives"][0]["contentText"] == "新版目标文本"
    assert result["state"] == "policy_action" and result["action"]["kind"] == "retrieval_probe"


def test_fresh_read_reflects_new_evidence_without_recording_activity(db, make_basis):
    gv, (ov,), _ = make_basis("unobserved")
    assert read(db, gv)["action"]["kind"] == "retrieval_probe"
    q = question(db, ov)
    # AGENT-EVIDENCE-01: a submission against the frozen whole-text Instrument is a
    # judged performance now, so a fresh read sees it without any activity being
    # recorded. The projection, not a stored verdict, is what changes.
    assert submit_answer(q.id, q.answer, db_path=db).result == "correct"
    assert read(db, gv)["state"] == "no_active_action"
    from tests.historical_performance import seed_historical_performance
    seed_historical_performance(q.id, "无关", db_path=db)
    assert read(db, gv)["state"] == "abstention"
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM decision_traces").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM action_events").fetchone()[0] == 0


@pytest.mark.parametrize("states", [("counter", "unknown"), ("supported",), ("contested",)])
def test_projection_is_read_only_and_preserves_entire_database(db, make_basis, monkeypatch, states):
    gv, _, _ = make_basis(*states)
    with closing(database.get_connection(db)) as conn:
        before = list(conn.iterdump())
    original_bytes = db.read_bytes()
    connect = sqlite3.connect
    sql = []

    def read_only_connect(*args, **kwargs):
        assert kwargs.get("uri") is True and args[0].endswith("?mode=ro")
        conn = connect(*args, **kwargs)
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                   sqlite3.SQLITE_TRANSACTION}
        conn.set_authorizer(lambda action, *_: sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY)
        conn.set_trace_callback(sql.append)
        return conn

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", read_only_connect)
        assert read(db, gv) == read(db, gv)
    assert sql and all(s.lstrip().startswith(("SELECT", "BEGIN")) for s in sql)
    assert db.read_bytes() == original_bytes
    with closing(database.get_connection(db)) as conn:
        assert list(conn.iterdump()) == before


def test_a_material_set_contract_goal_projects_instead_of_failing(db, make_basis):
    """A legitimate material-set Objective is valid data, not a broken contract.

    Policy v1 recognizes ``material_set_contract`` and can only abstain from
    acting on it by name, so the projection must report that bounded answer
    instead of raising.
    """
    ov = multi_source_objective(db)
    gv = goal(db, ov, document_ids=["d1", "d2"])
    result = read(db, gv)
    assert result["state"] == "no_active_action"
    assert result["reasonCodes"] == [
        "material_set_contract_not_actionable_under_policy_v1",
        "no_defensible_active_action_under_policy_v1",
    ]
    assert result["action"] is None
    assert result["objectives"][0]["reasonCodes"] == [
        "material_set_contract_not_actionable_under_policy_v1",
    ]


def test_invalid_exact_identity_and_focus_are_rejected_without_creating_storage(db, make_basis, tmp_path):
    gv, (ov,), _ = make_basis("unobserved")
    for version_id in ("missing", gv["goal_id"], ""):
        with pytest.raises(ValueError):
            projection.read_learning_loop_projection(db_path=db, goal_version_id=version_id)
    for current in ("missing", ov["objective_id"], ""):
        with pytest.raises(ValueError):
            read(db, gv, current)
    missing = tmp_path / "missing.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        read(missing, gv)
    assert not missing.exists()


@pytest.mark.parametrize("change,state", [
    ("unclassifiable", "abstention"),
    ("unknown_reason", None),
    ("missing_stop_reason", None),
    ("future_policy", None),
])
def test_maps_existing_unclassifiable_reason_and_blocks_unsupported_contract(db, make_basis, monkeypatch, change, state):
    gv, _, prepared = make_basis("supported")
    decision = copy.deepcopy(evaluate_policy(prepared["basis"]))
    if change == "unclassifiable":
        decision["reasonCodes"].append("claim_not_classifiable_under_policy_v1")
    elif change == "unknown_reason":
        decision["reasonCodes"].append("future_stop_reason")
    elif change == "missing_stop_reason":
        decision["reasonCodes"].remove("no_defensible_active_action_under_policy_v1")
    else:
        decision["policyVersion"] = "future_policy"
    monkeypatch.setattr(projection, "evaluate_policy", lambda basis: decision)
    if state is None:
        with pytest.raises(projection.ProjectionContractError):
            read(db, gv)
    else:
        result = read(db, gv)
        assert result["state"] == state and result["reasonCodes"] == decision["reasonCodes"]
