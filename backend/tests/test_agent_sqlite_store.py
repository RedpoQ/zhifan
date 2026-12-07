"""SQLite-only properties of the agent store: constraints, races, durability.

The shared behaviour lives in `tests/test_agent_store_contract.py` and runs
against both stores. Everything here is something only the database can give:

* the migration registers 0004 and is repeatable;
* the design's invariants hold even for SQL statements that bypass the store
  (one terminal event per run, no event after it, monotonic ``last_seq``,
  "unknown usage is not zero", non-negative tokens);
* foreign keys keep the family consistent (a run needs its conversation, and
  deleting a conversation cascades only inside the agent tables);
* two writers racing a compare-and-set produce exactly one winner;
* a restart converges active runs to ``interrupted`` through the real services.
"""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services.agent.agent_store import (
    ActionRecord,
    AgentStoreError,
    ConversationBusy,
    ConversationRecord,
    GrantRecord,
    ProviderCallRecord,
    RunRecord,
)
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.run_service import RunService
from app.services.agent.runtime_adapter import EventType, RunState
from app.services.agent_store_sqlite import build_store
from app.storage import database, migrations
from app.storage.repositories import insert_document

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture()
def store(db_path: Path):
    return build_store(db_path)


def _conversation(store, conversation_id: str = "conv-1") -> ConversationRecord:
    return store.create_conversation(
        ConversationRecord(
            id=conversation_id, title="对话", created_at=NOW, updated_at=NOW
        )
    )


def _run(store, run_id: str = "run-1", *, conversation_id: str = "conv-1") -> RunRecord:
    return store.insert_run(
        RunRecord(
            id=run_id,
            conversation_id=conversation_id,
            state=RunState.QUEUED,
            runtime_kind="fake",
            config={},
            user_input="x",
            created_at=NOW,
            updated_at=NOW,
        )
    )


def _rows(path: Path, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    with closing(database.get_connection(path)) as conn:
        return conn.execute(sql, params).fetchall()


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_migration_0004_registers_and_is_repeatable(db_path: Path) -> None:
    versions = [row["version"] for row in _rows(db_path, "SELECT version FROM schema_migrations ORDER BY version")]

    assert "0004_agent_tables" in versions
    assert versions == list(migrations.baseline_and_steps())

    database.init_database(db_path)
    database.init_database(db_path)

    assert [
        row["version"] for row in _rows(db_path, "SELECT version FROM schema_migrations ORDER BY version")
    ] == versions
    assert migrations.created_tables() >= {
        "conversations",
        "messages",
        "agent_runs",
        "run_events",
        "agent_actions",
        "agent_authorizations",
        "provider_calls",
    }


def test_partial_unique_index_and_triggers_exist(db_path: Path) -> None:
    objects = {
        row["name"]: row["sql"]
        for row in _rows(
            db_path,
            "SELECT name, sql FROM sqlite_master WHERE type IN ('index', 'trigger') AND name IN "
            "('uq_run_events_terminal', 'run_events_no_events_after_terminal', "
            " 'agent_runs_last_seq_monotonic', 'idx_agent_runs_active')",
        )
    }

    assert "WHERE type = 'terminal'" in objects["uq_run_events_terminal"]
    assert "WHERE state IN" in objects["idx_agent_runs_active"]
    assert set(objects) >= {
        "run_events_no_events_after_terminal",
        "agent_runs_last_seq_monotonic",
    }


# ---------------------------------------------------------------------------
# Database-enforced invariants (bypassing the store on purpose)
# ---------------------------------------------------------------------------


def test_database_allows_only_one_terminal_event(store, db_path: Path) -> None:
    _conversation(store)
    _run(store)

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO run_events (run_id, seq, type, timestamp, payload_json)"
            " VALUES ('run-1', 1, 'terminal', 't', '{}')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO run_events (run_id, seq, type, timestamp, payload_json)"
                " VALUES ('run-1', 2, 'terminal', 't', '{}')"
            )
        conn.rollback()


def test_database_refuses_events_after_the_terminal_event(store, db_path: Path) -> None:
    _conversation(store)
    _run(store)

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO run_events (run_id, seq, type, timestamp, payload_json)"
            " VALUES ('run-1', 1, 'terminal', 't', '{}')"
        )
        with pytest.raises(sqlite3.IntegrityError, match="terminal event"):
            conn.execute(
                "INSERT INTO run_events (run_id, seq, type, timestamp, payload_json)"
                " VALUES ('run-1', 2, 'usage', 't', '{}')"
            )
        conn.rollback()


def test_last_seq_cannot_move_backwards(store, db_path: Path) -> None:
    _conversation(store)
    _run(store)
    store.append_event(run_id="run-1", event_type=EventType.USAGE, timestamp=NOW, payload={})

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="last_seq"):
            conn.execute("UPDATE agent_runs SET last_seq = 0 WHERE id = 'run-1'")


def test_unknown_usage_cannot_carry_token_counts(store, db_path: Path) -> None:
    """A26: 'unknown' and 0 are different facts, so unknown must stay NULL."""

    _conversation(store)
    _run(store)

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO provider_calls (id, run_id, provider_profile_id, provider, model_id,"
                " started_at, status, prompt_tokens, completion_tokens, total_tokens,"
                " usage_source) VALUES ('c1', 'run-1', 'p', 'prov', 'm', 't', 'ok',"
                " NULL, NULL, 0, 'unknown')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO provider_calls (id, run_id, provider_profile_id, provider, model_id,"
                " started_at, status, prompt_tokens, completion_tokens, total_tokens,"
                " usage_source) VALUES ('c2', 'run-1', 'p', 'prov', 'm', 't', 'ok',"
                " -1, NULL, NULL, 'provider')"
            )


def test_store_reports_an_active_conversation_for_a_conflicting_insert(store) -> None:
    _conversation(store)
    _run(store)

    with pytest.raises(ConversationBusy):
        _run(store, "conflicting-run")
    assert store.get_run("run-1") is not None
    assert store.get_run("conflicting-run") is None


def test_run_requires_an_existing_conversation(store, db_path: Path) -> None:
    with pytest.raises(AgentStoreError):
        _run(store, conversation_id="conv-missing")

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO agent_runs (id, conversation_id, state, runtime_kind, config_json,"
                " user_input, created_at, updated_at) VALUES"
                " ('r-orphan', 'conv-missing', 'queued', 'fake', '{}', 'x', 't', 't')"
            )


def test_deleting_a_conversation_cascades_only_inside_the_agent_family(
    store, db_path: Path
) -> None:
    with closing(database.get_connection(db_path)) as conn:
        insert_document(
            conn,
            id="doc-1",
            title="资料",
            file_name="a.pdf",
            file_path="/a.pdf",
            page_count=1,
            status="ready",
            created_at="t",
            updated_at="t",
        )
        conn.commit()

    _conversation(store)
    _run(store)
    store.append_event(run_id="run-1", event_type=EventType.USAGE, timestamp=NOW, payload={})
    store.record_action(
        ActionRecord(
            id="action-1",
            run_id="run-1",
            tool_name="note.create",
            command_id="cmd-1",
            idempotency_key="key-1",
            fingerprint="f" * 64,
            status="proposed",
            resource_ids=(),
            revisions={},
            created_at=NOW,
        )
    )
    store.put_grant(
        GrantRecord(
            ref="r" * 40,
            run_id="run-1",
            action_category="note.create",
            scope={},
            issued_at=NOW,
            expires_at=datetime(2026, 11, 5, 12, 5, tzinfo=UTC),
        )
    )
    store.record_provider_call(
        ProviderCallRecord(
            id="call-1",
            run_id="run-1",
            provider_profile_id="p",
            provider="prov",
            model_id="m",
            started_at=NOW,
            ended_at=NOW,
            status="ok",
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            usage_source="unknown",
            cost_estimate=None,
            cost_currency=None,
            price_version=None,
        )
    )

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("DELETE FROM conversations WHERE id = 'conv-1'")
        conn.commit()
        for table in (
            "messages",
            "agent_runs",
            "run_events",
            "agent_actions",
            "agent_authorizations",
            "provider_calls",
        ):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1


def test_runtime_enums_match_the_sql_checks(store, db_path: Path) -> None:
    """The literal CHECK lists must cover exactly the runtime enums."""

    _conversation(store)
    with closing(database.get_connection(db_path)) as conn:
        for index, state in enumerate(RunState):
            conversation_id = f"conv-state-{index}"
            conn.execute(
                "INSERT INTO conversations (id, created_at, updated_at) VALUES (?, 't', 't')",
                (conversation_id,),
            )
            conn.execute(
                "INSERT INTO agent_runs (id, conversation_id, state, runtime_kind, config_json,"
                " user_input, created_at, updated_at) VALUES (?, ?, ?, 'fake', '{}', 'x', 't', 't')",
                (f"run-{index}", conversation_id, str(state)),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO agent_runs (id, conversation_id, state, runtime_kind, config_json,"
                " user_input, created_at, updated_at) VALUES"
                " ('run-bogus', 'conv-1', 'dreaming', 'fake', '{}', 'x', 't', 't')"
            )
        conn.rollback()

    _conversation(store, "conv-2")
    _run(store, "run-events", conversation_id="conv-2")
    for event_type in EventType:
        if event_type is EventType.TERMINAL:
            continue
        store.append_event(
            run_id="run-events", event_type=event_type, timestamp=NOW, payload={}
        )
    store.append_event(
        run_id="run-events", event_type=EventType.TERMINAL, timestamp=NOW, payload={}
    )

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO run_events (run_id, seq, type, timestamp, payload_json)"
                " VALUES ('run-events', 999, 'bogus', 't', '{}')"
            )


# ---------------------------------------------------------------------------
# Durability and read-only reads
# ---------------------------------------------------------------------------


def test_state_survives_a_new_store_instance(store, db_path: Path) -> None:
    _conversation(store)
    _run(store)

    reopened = build_store(db_path)

    assert reopened.get_conversation("conv-1") == store.get_conversation("conv-1")
    assert reopened.get_run("run-1") == store.get_run("run-1")


def test_reads_never_write_or_create_the_database(store, db_path: Path) -> None:
    _conversation(store)
    _run(store)
    before = db_path.read_bytes()

    assert store.get_conversation("conv-1") is not None
    assert store.get_run("run-1") is not None
    assert store.list_messages("conv-1") == []
    assert store.list_events("run-1") == []
    assert store.count_events("run-1") == 0
    assert store.list_runs_in_states(frozenset({RunState.QUEUED})) != []
    assert store.get_grant("missing" * 5) is None
    assert store.get_action("missing") is None
    assert store.find_action(run_id="run-1", idempotency_key="nope") is None
    assert store.list_provider_calls("run-1") == []

    assert db_path.read_bytes() == before

    missing = db_path.parent / "absent.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        build_store(missing).get_run("run-1")
    assert not missing.exists()


# ---------------------------------------------------------------------------
# Races
# ---------------------------------------------------------------------------


def test_compare_and_set_race_has_exactly_one_winner(store, db_path: Path) -> None:
    _conversation(store)
    _run(store)
    store.transition_run(
        "run-1",
        allowed_from=frozenset({RunState.QUEUED}),
        to_state=RunState.RUNNING,
        now=NOW,
    )

    def complete(target: RunState) -> RunRecord | None:
        return build_store(db_path).transition_run(
            "run-1",
            allowed_from=frozenset({RunState.RUNNING}),
            to_state=target,
            now=NOW,
            fields={"finished_at": NOW},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [
            future.result()
            for future in [
                pool.submit(complete, RunState.COMPLETED),
                pool.submit(complete, RunState.CANCELLED),
            ]
        ]

    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    assert store.get_run("run-1").state == winners[0].state


def test_grant_race_has_exactly_one_winner(store, db_path: Path) -> None:
    _conversation(store)
    _run(store)
    grant = store.put_grant(
        GrantRecord(
            ref="r" * 40,
            run_id="run-1",
            action_category="note.create",
            scope={},
            issued_at=NOW,
            expires_at=datetime(2026, 11, 5, 12, 5, tzinfo=UTC),
        )
    )

    def consume():
        return build_store(db_path).consume_grant(grant.ref, now=NOW)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [future.result() for future in [pool.submit(consume) for _ in range(4)]]

    assert len([result for result in results if result is not None]) == 1
    assert store.get_grant(grant.ref).consumed_at == NOW


# ---------------------------------------------------------------------------
# Restart convergence through the real services
# ---------------------------------------------------------------------------


def test_restart_converges_active_runs_to_interrupted(db_path: Path) -> None:
    from tests.agent_support import MutableClock, default_profile, make_services

    runtime = FakeRuntime(mode="hang")
    clock = MutableClock()
    services, _store, _clock = make_services(
        store=build_store(db_path), db_path=db_path, clock=clock,
        runtime=runtime, profile=default_profile(),
    )
    conversation = services.conversations.create(title="解释二分查找")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="解释二分查找",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    services.runs.start_run(record.id, adapter=runtime)
    assert services.runs.get_run(record.id).state == RunState.RUNNING

    # A new process: same file, brand new store, services and handles.
    restarted_store = build_store(db_path)
    restarted = RunService(restarted_store, clock=clock)
    converged = restarted.reconcile_after_restart()

    assert [item.id for item in converged] == [record.id]
    after = restarted.get_run(record.id)
    assert after.state == RunState.INTERRUPTED
    assert after.error_code == "RUN_INTERRUPTED"
    events = restarted_store.list_events(record.id)
    assert [event.type for event in events].count(str(EventType.TERMINAL)) == 1
    assert restarted_store.get_run(record.id).last_seq == events[-1].seq

    # Running the reconcile again changes nothing and appends nothing.
    assert restarted.reconcile_after_restart() == []
    assert len(restarted_store.list_events(record.id)) == len(events)
    assert restarted.get_run(record.id).state == RunState.INTERRUPTED
