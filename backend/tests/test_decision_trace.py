"""Slice 3A pressure tests using real sealed definitions and ordinary Attempts."""
from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event

import pytest

from app.services import answer_service, decision_trace_service as traces, document_processor
from app.storage.migrations.m0002_activity_observation import TABLES as ACTIVITY_TABLES
from app.storage.migrations.m0005_goal_planning import TABLES as GOAL_PLANNING_TABLES
from tests.historical_performance import seed_historical_performance
from app.services import instrument_objective_service as instruments, question_service
from app.services.evidence_aggregation_service import read_claim_profile
from app.storage import database
from tests.test_evidence_interpretation import typed_objective
from tests.test_goal_objective_model import db, live, goal, objective

PRODUCER = {"formatVersion": 1, "kind": "test", "producer": "slice_3a_tests", "version": "1"}


def runtime(current=None, **constraints):
    return {"formatVersion": 1, "currentObjectiveVersionId": current, "constraints": constraints}


def candidate(ov=None, allocation="SELECT", *, source=None, identity="chosen", intervention="BUILD"):
    active = allocation in ("SELECT", "SWITCH")
    return {
        "id": identity, "allocation": allocation,
        "targetObjectiveVersionId": ov["id"] if ov else None,
        "fromObjectiveVersionId": source["id"] if source else None,
        "intervention": intervention if active else None,
        "actionSpec": {"formatVersion": 1, "kind": "read_text", "payload": {"text": "原始定义"}} if active else None,
    }


def prepare(path, gv, context=None):
    return traces.prepare_decision_basis(db_path=path, goal_version_id=gv["id"],
                                         runtime_context=runtime() if context is None else context)


def record(path, gv, candidates, *, context=None, prepared=None, selected="chosen", producer=None):
    context = runtime() if context is None else context
    prepared = prepared or prepare(path, gv, context)
    return traces.record_decision(
        db_path=path, goal_version_id=gv["id"], runtime_context=context,
        expected_basis_fingerprint=prepared["fingerprint"], candidates=candidates,
        selected_candidate_id=selected, reason_codes=["caller_choice", "caller_choice"],
        provenance=producer or PRODUCER,
    )


def append(path, trace, event_type, attempts=None):
    return traces.append_action_event(
        db_path=path, decision_trace_id=trace["id"], event_type=event_type,
        attempt_ids=attempts or [], reason_codes=[], provenance=PRODUCER,
    )


def question(path, ov, unit="d1-u1"):
    q = instruments.generate_questions_for_objective(ov["id"], unit, db_path=path)[0]
    question_service.save_questions([q], db_path=path)
    return q


def profile(path, ov):
    return read_claim_profile(db_path=path, objective_version_id=ov["id"])


def facts(path, tables=None):
    with closing(database.get_connection(path)) as conn:
        # decision_traces/action_events are the 3A tables under test; the
        # schema_migrations ledger records *when* a database was upgraded, not an
        # engine fact, so it is excluded from cross-database comparisons.
        tables = tables or [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN"
            " ('decision_traces','action_events','schema_migrations') ORDER BY name")]
        return {table: sorted([tuple(row) for row in conn.execute(f'SELECT * FROM "{table}"')], key=repr)
                for table in tables}


def raw_trace(path, identity):
    with closing(database.get_connection(path)) as conn:
        return dict(conn.execute("SELECT * FROM decision_traces WHERE id=?", (identity,)).fetchone())


def raw_insert(conn, table, row, *, replace=False):
    conn.execute(f"INSERT {'OR REPLACE ' if replace else ''}INTO {table}({','.join(row)}) "
                 f"VALUES ({','.join('?' for _ in row)})", tuple(row.values()))


@pytest.fixture
def world(db):
    first, second, unknown = typed_objective(db), typed_objective(db), objective(db)
    gv = goal(db, second, unknown, first)
    return db, gv, first, second, unknown


def test_basis_all_exact_profiles_deterministic_and_read_only(world):
    path, gv, first, second, unknown = world
    q = question(path, first)
    seed_historical_performance(q.id, q.answer, db_path=path)
    seed_historical_performance(q.id, "无关", db_path=path)
    before = path.read_bytes()
    prepared = prepare(path, gv, runtime(first["id"], availableMinutes=10, extra={"b": 2, "a": 1}))
    assert path.read_bytes() == before
    reordered = {"constraints": {"extra": {"a": 1, "b": 2}, "availableMinutes": 10},
                 "currentObjectiveVersionId": first["id"], "formatVersion": 1}
    assert prepare(path, gv, reordered) == prepared
    basis = prepared["basis"]
    assert basis["basisVersion"] == traces.DECISION_BASIS_VERSION
    assert basis["goalVersion"]["id"] == gv["id"]
    assert basis["goalVersion"]["scope"] == {"documentIds": ["d1"]}
    assert [p["objectiveVersionId"] for p in basis["objectives"]] == sorted([first["id"], second["id"], unknown["id"]])
    profiles = {p["objectiveVersionId"]: p["claimProfile"] for p in basis["objectives"]}
    assert profiles[first["id"]] == profile(path, first)
    assert profiles[first["id"]]["supported"] and profiles[first["id"]]["contested"]
    assert profiles[first["id"]]["relevantUnobserved"] is False
    assert profiles[second["id"]]["relevantUnobserved"] is True
    assert profiles[unknown["id"]]["relevantUnobserved"] is None
    encoded = traces.canonical_json(basis)
    assert prepared["fingerprint"] == hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    assert prepare(path, gv, runtime(first["id"], availableMinutes=11))["fingerprint"] != prepared["fingerprint"]


@pytest.mark.parametrize("response,supported,contested", [("support", True, False), ("counter", False, True), ("skip", False, False)])
def test_snapshot_preserves_bounded_uncertainty(world, response, supported, contested):
    path, gv, first, *_ = world
    q = question(path, first)
    seed_historical_performance(q.id, q.answer if response == "support" else "无关" if response == "counter" else "",
                                action="skip" if response == "skip" else "answer", db_path=path)
    trace = record(path, gv, [candidate(first)])
    snapshot = next(p["claimProfile"] for p in trace["basis"]["objectives"] if p["objectiveVersionId"] == first["id"])
    assert snapshot == profile(path, first)
    assert (snapshot["supported"], snapshot["contested"]) == (supported, contested)
    assert snapshot["relevantUnobserved"] is (not (supported or contested))


@pytest.mark.parametrize("allocation", ["SELECT", "SWITCH", "DEFER", "STOP"])
@pytest.mark.parametrize("intervention", ["BUILD", "DIAGNOSE", "VERIFY", "MAINTAIN"])
def test_allocations_and_interventions_are_caller_inputs(world, allocation, intervention):
    path, gv, first, second, _ = world
    context = runtime(second["id"])
    chosen = candidate(first if allocation != "STOP" else None, allocation,
                       source=second if allocation == "SWITCH" else None, intervention=intervention)
    alternatives = [candidate(second, identity="aaa"), chosen, candidate(None, "STOP", identity="zzz")]
    before = facts(path)
    trace = record(path, gv, alternatives, context=context)
    assert facts(path) == before
    assert trace["trace_version"] == traces.DECISION_TRACE_VERSION
    assert trace["selected_candidate_id"] == "chosen"
    assert trace["allocation"] == allocation
    assert trace["intervention"] == (intervention if allocation in ("SELECT", "SWITCH") else None)
    assert trace["candidates"] == sorted(alternatives, key=lambda c: c["id"])
    assert trace["reasonCodes"] == ["caller_choice"]
    assert traces.get_decision_trace(db_path=path, decision_trace_id=trace["id"]) == trace
    assert traces.read_decision_history(db_path=path, goal_version_id=gv["id"]) == [trace]


@pytest.mark.parametrize("mutation", ["duplicate", "missing_selection", "outside", "unselected_outside", "no_target", "stop_target", "no_intervention", "no_action", "bad_action_version", "defer_action", "stop_intervention", "switch_no_source", "switch_same", "switch_not_current", "select_source", "bad_allocation"])
def test_invalid_candidate_set_rejected_atomically(world, mutation):
    path, gv, first, second, _ = world
    value = candidate(first)
    candidates, selected, context = [value], "chosen", runtime(second["id"])
    if mutation == "duplicate": candidates.append(copy.deepcopy(value))
    if mutation == "missing_selection": selected = "absent"
    if mutation in ("outside", "unselected_outside"):
        outsider = typed_objective(path)
        if mutation == "outside": value["targetObjectiveVersionId"] = outsider["id"]
        else: candidates.append(candidate(outsider, identity="other"))
    if mutation == "no_target": value["targetObjectiveVersionId"] = None
    if mutation == "stop_target": value.update(allocation="STOP", intervention=None, actionSpec=None)
    if mutation == "no_intervention": value["intervention"] = None
    if mutation == "no_action": value["actionSpec"] = None
    if mutation == "bad_action_version": value["actionSpec"]["formatVersion"] = 2
    if mutation == "defer_action": value.update(allocation="DEFER", intervention=None)
    if mutation == "stop_intervention": value.update(allocation="STOP", targetObjectiveVersionId=None, actionSpec=None)
    if mutation == "switch_no_source": value["allocation"] = "SWITCH"
    if mutation == "switch_same": value.update(allocation="SWITCH", fromObjectiveVersionId=first["id"]); context = runtime(first["id"])
    if mutation == "switch_not_current": value.update(allocation="SWITCH", fromObjectiveVersionId=second["id"]); context = runtime()
    if mutation == "select_source": value["fromObjectiveVersionId"] = second["id"]
    if mutation == "bad_allocation": value["allocation"] = "ADVANCE"
    with pytest.raises(ValueError):
        record(path, gv, candidates, context=context, selected=selected)
    assert traces.read_decision_history(db_path=path, goal_version_id=gv["id"]) == []


def test_exact_versions_never_resolve_latest_and_other_evidence_is_not_stale(world):
    path, gv1, first, _, _ = world
    old_basis = prepare(path, gv1)
    newer = typed_objective(path, objective_id=first["objective_id"])
    gv2 = goal(path, newer, goal_id=gv1["goal_id"])
    q = question(path, newer)
    answer_service.submit_answer(q.id, q.answer, db_path=path)
    assert prepare(path, gv1) == old_basis
    old = record(path, gv1, [candidate(first)], prepared=old_basis)
    new = record(path, gv2, [candidate(newer)])
    assert old["goal_version_id"] != new["goal_version_id"]
    assert [p["objectiveVersionId"] for p in new["basis"]["objectives"]] == [newer["id"]]
    assert traces.read_decision_history(db_path=path, goal_version_id=gv1["id"]) == [old]
    with pytest.raises(ValueError, match="outside"):
        record(path, gv1, [candidate(newer)])
    with pytest.raises(ValueError, match="outside"):
        prepare(path, gv1, runtime(newer["id"]))
    with pytest.raises(ValueError, match="sealed"):
        traces.prepare_decision_basis(db_path=path, goal_version_id="missing", runtime_context=runtime())


def test_stale_basis_rejects_new_attempt_in_any_visible_alternative(world):
    path, gv, first, second, _ = world
    prepared = prepare(path, gv)
    q = question(path, second)
    answer_service.submit_answer(q.id, "", action="skip", db_path=path)
    # Even an excluded Attempt changes the visible provenance of an alternative.
    with pytest.raises(traces.StaleDecisionBasisError):
        record(path, gv, [candidate(first)], prepared=prepared)
    assert traces.read_decision_history(db_path=path, goal_version_id=gv["id"]) == []
    trace = record(path, gv, [candidate(first)])
    before = copy.deepcopy(trace)
    q1 = question(path, first)
    answer_service.submit_answer(q1.id, q1.answer, db_path=path)
    assert traces.get_decision_trace(db_path=path, decision_trace_id=trace["id"]) == before
    assert trace["basis_fingerprint"] != prepare(path, gv)["fingerprint"]


@pytest.mark.parametrize("attempt_first", [False, True])
def test_real_writer_serialization_stale_check_inside_transaction(world, monkeypatch, attempt_first):
    path, gv, first, *_ = world
    q = question(path, first)
    prepared = prepare(path, gv)
    held, release, second_started, second_finished = Event(), Event(), Event(), Event()
    module, symbol = (answer_service, "submit_answer_in_connection") if attempt_first else (traces, "_basis_in_connection")
    original = getattr(module, symbol)
    def hold(conn, *args, **kwargs):
        assert conn.in_transaction
        held.set()
        assert release.wait(10)
        return original(conn, *args, **kwargs)
    monkeypatch.setattr(module, symbol, hold)
    def decide(): return record(path, gv, [candidate(first)], prepared=prepared)
    def answer(): return answer_service.submit_answer(q.id, q.answer, db_path=path)
    first_fn, second_fn = (answer, decide) if attempt_first else (decide, answer)
    def second():
        second_started.set()
        try: return second_fn()
        finally: second_finished.set()
    with ThreadPoolExecutor(max_workers=2) as pool:
        writer = pool.submit(first_fn)
        try:
            assert held.wait(10)
            waiting_writer = pool.submit(second)
            assert second_started.wait(10)
            assert not second_finished.wait(0.1)
        finally:
            release.set()
        first_result = writer.result(timeout=15)
        if attempt_first:
            with pytest.raises(traces.StaleDecisionBasisError): waiting_writer.result(timeout=15)
            assert traces.read_decision_history(db_path=path, goal_version_id=gv["id"]) == []
        else:
            assert waiting_writer.result(timeout=15).attempt_id
            assert traces.get_decision_trace(db_path=path, decision_trace_id=first_result["id"]) == first_result
            assert first_result["basis_fingerprint"] == prepared["fingerprint"]


@pytest.mark.parametrize("terminal", ["completed", "abandoned"])
def test_lifecycle_zero_attempts_and_conflicts_do_not_change_truth(world, terminal):
    path, gv, first, *_ = world
    trace = record(path, gv, [candidate(first)])
    before, before_profile = facts(path), profile(path, first)
    with pytest.raises(sqlite3.IntegrityError, match="prior start"): append(path, trace, terminal)
    started = append(path, trace, "started")
    with pytest.raises(sqlite3.IntegrityError, match="conflict"): append(path, trace, "started")
    ended = append(path, trace, terminal)
    assert ended["event_version"] == traces.ACTION_EVENT_VERSION and ended["attemptIds"] == []
    for forbidden in ("started", "completed", "abandoned"):
        with pytest.raises(sqlite3.IntegrityError, match="conflict"): append(path, trace, forbidden)
    assert traces.read_action_events(db_path=path, decision_trace_id=trace["id"]) == [started, ended]
    assert facts(path) == before and profile(path, first) == before_profile
    assert profile(path, first)["relevantUnobserved"] is True


@pytest.mark.parametrize("allocation", ["DEFER", "STOP"])
def test_non_action_decisions_cannot_start(world, allocation):
    path, gv, first, *_ = world
    trace = record(path, gv, [candidate(first if allocation == "DEFER" else None, allocation)])
    with pytest.raises(sqlite3.IntegrityError, match="no executable action"): append(path, trace, "started")


@pytest.mark.parametrize("kind", ["supporting", "counter", "unjudgeable", "excluded"])
def test_completion_references_ordinary_attempts_without_interpreting_them(world, kind):
    path, gv, first, *_ = world
    q = question(path, first)
    trace = record(path, gv, [candidate(first)])
    append(path, trace, "started")
    result = seed_historical_performance(q.id, q.answer if kind in ("supporting", "unjudgeable") else "无关" if kind == "counter" else "",
                                         action="skip" if kind == "excluded" else "answer", db_path=path)
    attempt_id = result.attempt_id
    if kind == "unjudgeable":
        # Insert a distinct historical performance with unknown delivery facts;
        # do not rewrite the ordinary Attempt used as a fixture template.
        with closing(database.get_connection(path)) as conn, conn:
            row = dict(conn.execute("SELECT * FROM answer_attempts WHERE id=?", (attempt_id,)).fetchone())
            row["id"] = attempt_id = "imported_unknown_delivery"
            context = json.loads(row["observation_context_json"])
            context.pop("appDeliveryFacts")
            row["observation_context_json"] = json.dumps(context)
            raw_insert(conn, "answer_attempts", row)
    before, before_profile = facts(path), profile(path, first)
    event = append(path, trace, "completed", [attempt_id])
    assert event["attemptIds"] == [attempt_id]
    assert facts(path) == before and profile(path, first) == before_profile
    key = {"supporting": "supportingAttemptIds", "counter": "counterAttemptIds",
           "unjudgeable": "unjudgeableRecords", "excluded": "excludedRecords"}[kind]
    assert before_profile[key]
    assert traces.get_decision_trace(db_path=path, decision_trace_id=trace["id"]) == trace
    with closing(database.get_connection(path)) as conn:
        original = dict(conn.execute("SELECT * FROM answer_attempts WHERE id=?", (attempt_id,)).fetchone())
        with pytest.raises(sqlite3.IntegrityError, match="referenced"): conn.execute("DELETE FROM answer_attempts WHERE id=?", (attempt_id,))
        with pytest.raises(sqlite3.IntegrityError, match="referenced"): conn.execute("UPDATE answer_attempts SET id='changed' WHERE id=?", (attempt_id,))
        with pytest.raises(sqlite3.IntegrityError, match="referenced"): raw_insert(conn, "answer_attempts", original, replace=True)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_missing_duplicate_or_started_attempt_references_are_rejected(world):
    path, gv, first, *_ = world
    trace = record(path, gv, [candidate(first)])
    with pytest.raises(ValueError): append(path, trace, "started", ["missing"])
    append(path, trace, "started")
    with pytest.raises(ValueError): append(path, trace, "completed", ["missing", "missing"])
    with pytest.raises(sqlite3.IntegrityError, match="Attempts must exist"): append(path, trace, "completed", ["missing"])
    assert len(traces.read_action_events(db_path=path, decision_trace_id=trace["id"])) == 1


@pytest.mark.parametrize("table", ["decision_traces", "action_events"])
def test_immutable_history_blocks_update_delete_replace(world, table):
    path, gv, first, *_ = world
    trace = record(path, gv, [candidate(first)])
    event = append(path, trace, "started")
    with closing(database.get_connection(path)) as conn:
        row = dict(conn.execute(f"SELECT * FROM {table}").fetchone())
        for query in (f"UPDATE {table} SET created_at='later'", f"DELETE FROM {table}"):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"): conn.execute(query)
        with pytest.raises(sqlite3.IntegrityError, match="already exists"): raw_insert(conn, table, row, replace=True)
        if table == "action_events":
            row["id"] = "different_id"
            with pytest.raises(sqlite3.IntegrityError, match="conflict"): raw_insert(conn, table, row, replace=True)
    assert traces.get_decision_trace(db_path=path, decision_trace_id=trace["id"]) == trace
    assert traces.read_action_events(db_path=path, decision_trace_id=trace["id"]) == [event]


@pytest.mark.parametrize("mutation", ["target", "projection", "duplicate", "missing_selection", "basis_members", "basis_version", "basis_current", "candidate_structure"])
def test_database_guards_protect_direct_inserts(world, mutation):
    path, gv, first, *_ = world
    trace = record(path, gv, [candidate(first)])
    raw = raw_trace(path, trace["id"])
    raw["id"] = "invalid_copy"
    if mutation == "target": raw["target_objective_version_id"] = "unknown"
    if mutation == "projection": raw["intervention"] = "DIAGNOSE"
    if mutation == "duplicate": raw["candidates_json"] = json.dumps([candidate(first), candidate(first)])
    if mutation == "missing_selection": raw["selected_candidate_id"] = "absent"
    if mutation.startswith("basis_"):
        basis = json.loads(raw["basis_json"])
        if mutation == "basis_members": basis["objectives"] = basis["objectives"][:1]
        elif mutation == "basis_version": basis["basisVersion"] = "future"
        else: basis["runtimeContext"]["currentObjectiveVersionId"] = "outside_goal"
        raw["basis_json"] = json.dumps(basis)
    if mutation == "candidate_structure":
        altered = candidate(first); altered["intervention"] = None
        raw["candidates_json"] = json.dumps([altered])
    with closing(database.get_connection(path)) as conn:
        with pytest.raises(sqlite3.IntegrityError): raw_insert(conn, "decision_traces", raw)
    assert traces.read_decision_history(db_path=path, goal_version_id=gv["id"]) == [trace]


def test_competing_terminal_writers_can_only_append_one_terminal(world):
    path, gv, first, *_ = world
    trace = record(path, gv, [candidate(first)])
    append(path, trace, "started")
    before = facts(path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        completed = pool.submit(append, path, trace, "completed")
        abandoned = pool.submit(append, path, trace, "abandoned")
        outcomes = []
        for writer in (completed, abandoned):
            try:
                outcomes.append(writer.result(timeout=10))
            except sqlite3.IntegrityError:
                outcomes.append(None)
    assert sum(outcome is not None for outcome in outcomes) == 1
    history = traces.read_action_events(db_path=path, decision_trace_id=trace["id"])
    assert len(history) == 2 and history[0]["event_type"] == "started"
    assert history[1]["event_type"] in ("completed", "abandoned")
    assert facts(path) == before


def test_runtime_change_stales_basis_and_empty_goal_does_not_invent_objectives(db):
    gv = goal(db)
    prepared = prepare(db, gv)
    assert prepared["basis"]["objectives"] == []
    with pytest.raises(traces.StaleDecisionBasisError):
        record(db, gv, [candidate(None, "STOP")], context=runtime(availableMinutes=0), prepared=prepared)
    trace = record(db, gv, [candidate(None, "STOP")], prepared=prepared)
    assert trace["basis"]["objectives"] == []


def test_action_kind_is_opaque_and_read_history_does_not_reaggregate(world, monkeypatch):
    path, gv, first, *_ = world
    value = candidate(first)
    value["actionSpec"] = {"formatVersion": 1, "kind": "caller_defined_activity", "payload": {"nested": [1, None, True]}}
    trace = record(path, gv, [value])
    event = append(path, trace, "started")
    def forbidden(*args, **kwargs):
        raise AssertionError("history must not recompute current profiles")
    monkeypatch.setattr(traces, "claim_profile_in_connection", forbidden)
    original = path.read_bytes()
    assert traces.get_decision_trace(db_path=path, decision_trace_id=trace["id"]) == trace
    assert traces.read_decision_history(db_path=path, goal_version_id=gv["id"]) == [trace]
    assert traces.read_action_events(db_path=path, decision_trace_id=trace["id"]) == [event]
    assert traces.get_decision_trace(db_path=path, decision_trace_id="missing") is None
    assert traces.read_decision_history(db_path=path, goal_version_id="missing") == []
    assert path.read_bytes() == original


def test_reprocess_and_reopen_leave_snapshot_and_evidence_unchanged(live):
    path, root, doc, unit, prepared, _ = live
    ov = typed_objective(path, prepared)
    q = question(path, ov, unit)
    gv = goal(path, ov, document_ids=[doc])
    before_basis = prepare(path, gv)
    trace = record(path, gv, [candidate(ov)], prepared=before_basis)
    append(path, trace, "started")
    attempt = answer_service.submit_answer(q.id, q.answer, db_path=path)
    terminal = append(path, trace, "completed", [attempt.attempt_id])
    before_profile = profile(path, ov)
    historical = facts(path, ["questions", "answer_attempts", "goal_versions", "objective_versions", "goal_objective_bindings"])
    assert document_processor.reprocess_document(doc, db_path=path, data_dir=root).error_message is None
    database.init_database(path)
    assert facts(path, list(historical)) == historical
    assert profile(path, ov) == before_profile
    assert traces.get_decision_trace(db_path=path, decision_trace_id=trace["id"]) == trace
    assert traces.read_action_events(db_path=path, decision_trace_id=trace["id"])[-1] == terminal
    assert record(path, gv, [candidate(ov)])["basis"]["objectives"][0]["claimProfile"] == before_profile


@pytest.mark.parametrize("kind", ["manual", "test", "policy", "user_override"])
def test_producer_provenance_is_explicit_without_semantic_inference(world, kind):
    path, gv, first, *_ = world
    trace = record(path, gv, [candidate(first)], producer={**PRODUCER, "kind": kind})
    assert trace["provenance"] == {**PRODUCER, "kind": kind}
    assert trace["reasonCodes"] == ["caller_choice"]


@pytest.mark.parametrize("value", [float("nan"), {1: "invalid"}, {"x": object()}, (1, 2)])
def test_canonical_data_rejects_non_json(value):
    with pytest.raises(ValueError): traces.canonical_json(value)


@pytest.mark.parametrize("context", [{}, {"formatVersion": 2, "currentObjectiveVersionId": None, "constraints": {}}, runtime("missing"), {**runtime(), "mood": "invented"}])
def test_runtime_contract_rejects_unsupported_shape_or_focus(world, context):
    path, gv, *_ = world
    with pytest.raises(ValueError): prepare(path, gv, context)


def test_fresh_and_pre_3a_upgrade_paths_preserve_existing_facts(world, tmp_path):
    path, gv, first, *_ = world
    q = question(path, first)
    answer_service.submit_answer(q.id, q.answer, db_path=path)
    old_facts = facts(path)
    # Reconstruct an actual pre-3A DB from the canonical pre-3A schema and rows.
    old_schema = Path(database.__file__).with_name("schema.sql").read_text().split("-- Slice 3A:")[0]
    legacy = tmp_path / "pre3a.sqlite3"
    with closing(database.get_connection(path)) as conn:
        rows = {table: [dict(row) for row in conn.execute(f'SELECT * FROM "{table}"')]
                for table in old_facts if not table.startswith("chunks_fts")}
    with sqlite3.connect(legacy) as conn:
        conn.executescript(old_schema)
        conn.execute("PRAGMA foreign_keys=OFF")
        # Sealed-version insert guards are for normal writes, not historical fixture restoration.
        guards = conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()
        for (guard,) in guards: conn.execute(f'DROP TRIGGER "{guard}"')
        # Tables introduced after the pre-3A schema (the 3A tables and later
        # migrations) did not exist in that database and must not be restored.
        legacy_tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, records in rows.items():
            if table not in legacy_tables:
                continue
            for row in records: raw_insert(conn, table, row)

    def legacy_facts():
        """Facts the pre-3A schema can hold; later tables are asserted separately."""
        return {table: rows for table, rows in facts(legacy).items()
                if table in legacy_tables and not table.startswith("chunks_fts")}

    expected_facts = {table: old_facts[table] for table in legacy_tables
                      if table in old_facts and not table.startswith("chunks_fts")}
    assert legacy_facts() == expected_facts
    for _ in range(2):
        database.init_database(legacy)
        assert legacy_facts() == expected_facts
        with closing(database.get_connection(legacy)) as conn:
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
            for table in ("decision_traces", "action_events"):
                assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
                assert all(row[5] == row[6] == "RESTRICT" for row in conn.execute(f"PRAGMA foreign_key_list({table})"))
    trace = record(legacy, gv, [candidate(first)])
    append(legacy, trace, "started")
    append(legacy, trace, "completed")
    database.init_database(legacy)
    assert traces.get_decision_trace(db_path=legacy, decision_trace_id=trace["id"]) == trace
    with closing(database.get_connection(path)) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    with sqlite3.connect(":memory:") as conn:
        conn.executescript(old_schema)
        previous_tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    # The upgrade adds exactly the 3A tables, the migration ledger and every
    # table later migrations create - no accidental extras.
    assert tables - previous_tables == {
        "decision_traces", "action_events", "schema_migrations",
        *ACTIVITY_TABLES, *GOAL_PLANNING_TABLES,
    }
