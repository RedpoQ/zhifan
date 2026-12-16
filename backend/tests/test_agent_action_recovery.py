"""A06: draft / pending-confirmation / committed phases and safe recovery.

All tests use the real SQLite store and the real dispatcher/run owners on an
isolated ``tmp_path`` database. No model is called and no real data is touched.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.agent import wiring
from app.services.agent.action_dispatcher import IdempotencyConflict, WriteCommand
from app.services.agent.action_recovery import (
    PHASE_COMMITTED,
    PHASE_DRAFT,
    PHASE_PENDING_CONFIRMATION,
    PHASE_UNCONFIRMED,
    RETRY_IDEMPOTENT_REPLAY,
    RETRY_NO_AUTOMATIC_RETRY,
    iter_run_events,
    project_run_actions,
)
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.run_errors import RunNotActive
from app.services.agent.run_service import RunLimits
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RunHandle,
    RuntimeOutcome,
)
from app.services.agent.runtime_registry import ConfigurableRuntimeProvider
from app.services.agent.tools import build_default_catalog
from app.services.agent.usage_service import ProviderProfileRegistry
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.storage import init_database
from tests.agent_support import CounterIds, default_profile, make_services
from tests.support.database_bytes import checkpointed_bytes

TITLE_A = "第一步：循环不变量"
TITLE_B = "第二步：边界条件"
TITLE_C = "修改后的要求：只记边界"


def _services(db_path: Path):
    init_database(db_path)
    store = build_store(db_path)
    catalog = build_default_catalog()
    services, resolved_store, clock = make_services(
        store=store, db_path=db_path, catalog=catalog
    )
    return services, resolved_store, catalog, clock


class _DeferredRuntime:
    kind = "dsh"

    def __init__(self) -> None:
        self.callbacks = None

    def start(self, request, callbacks):
        self.callbacks = callbacks
        return RunHandle(run_id=request.run_id, kind=self.kind, native_id="deferred")

    def cancel(self, handle, *, reason: str) -> None:
        pass

    def close(self, handle, *, timeout_seconds: float) -> None:
        pass

    def is_alive(self, _handle) -> bool:
        return True


def _new_run(services, *, conversation_id: str | None = None, adapter=None):
    conversation = (
        services.conversations.create(title="A06")
        if conversation_id is None
        else services.conversations.get(conversation_id)
    )
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="把这一节记成笔记",
        runtime_kind="dsh",
        config=default_profile().snapshot(),
        selected_tools=("note.create", "note.patch"),
    )
    services.runs.start_run(
        record.id,
        adapter=adapter if adapter is not None else FakeRuntime(mode="hang"),
    )
    return services.runs.get_run(record.id)


def _command(run_id: str, key: str, title: str) -> WriteCommand:
    return WriteCommand(
        command_id=key,
        idempotency_key=f"{run_id}:{key}",
        payload={"title": title, "body": "由隔离测试写入的正文。"},
    )


def _propose(services, run_id: str, command: WriteCommand):
    return services.dispatcher.propose(
        run_id=run_id, tool_name="note.create", command=command
    )


def _confirm(services, run, action_id: str) -> None:
    services.dispatcher.confirm(
        action_id, run_id=run.id, conversation_id=run.conversation_id
    )


def _complete(services, run_id: str, action_id: str, command: WriteCommand):
    return services.dispatcher.complete_native_proposal(
        action_id, run_id=run_id, tool_name="note.create", command=command
    )


def _projection(services, store, catalog, run_id: str):
    return project_run_actions(
        run=services.runs.get_run(run_id),
        events=store.list_events(run_id, after_seq=0, limit=10_000),
        catalog=catalog,
    )


def _by_id(projection) -> dict[str, dict[str, object]]:
    return {str(item["actionId"]): item for item in projection["actions"]}


def _notes(db_path: Path) -> list[dict[str, object]]:
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        return [
            dict(row)
            for row in conn.execute(
                "SELECT n.id, n.current_revision, r.title, r.body_markdown"
                " FROM notes n JOIN note_revisions r"
                " ON r.note_id = n.id AND r.revision = n.current_revision"
                " ORDER BY n.rowid"
            )
        ]


def test_phases_distinguish_draft_pending_and_committed(tmp_path: Path) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    run = _new_run(services)
    command = _command(run.id, "step-1", TITLE_A)

    proposal = _propose(services, run.id, command)
    draft = _by_id(_projection(services, store, catalog, run.id))[proposal.id]
    assert draft["status"] == "proposed"
    assert draft["phase"] == PHASE_DRAFT
    assert draft["committed"] is False
    assert draft["canConfirm"] is False
    assert draft["retry"] == RETRY_NO_AUTOMATIC_RETRY

    services.dispatcher.enter_native_wait(run.id)
    pending = _by_id(_projection(services, store, catalog, run.id))[proposal.id]
    assert pending["phase"] == PHASE_PENDING_CONFIRMATION
    assert pending["canConfirm"] is True
    assert pending["canReject"] is True
    assert pending["committed"] is False

    _confirm(services, run, proposal.id)
    unconfirmed = _by_id(_projection(services, store, catalog, run.id))[proposal.id]
    assert unconfirmed["status"] == "confirmed"
    assert unconfirmed["phase"] == PHASE_UNCONFIRMED
    assert unconfirmed["committed"] is False
    assert unconfirmed["canConfirm"] is False
    assert _notes(db_path) == []

    result = _complete(services, run.id, proposal.id, command)
    assert result.resource_ids
    committed = _by_id(_projection(services, store, catalog, run.id))[proposal.id]
    assert committed["status"] == "applied"
    assert committed["phase"] == PHASE_COMMITTED
    assert committed["committed"] is True
    assert committed["retry"] == RETRY_IDEMPOTENT_REPLAY
    assert list(committed["resourceIds"]) == list(result.resource_ids)
    assert committed["revisions"] == dict(result.revisions)
    assert len(_notes(db_path)) == 1


def test_committed_retry_replays_and_a_conflicting_key_writes_nothing(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, _catalog, _clock = _services(db_path)
    run = _new_run(services)
    command = _command(run.id, "step-1", TITLE_A)
    proposal = _propose(services, run.id, command)
    services.dispatcher.enter_native_wait(run.id)
    _confirm(services, run, proposal.id)
    _complete(services, run.id, proposal.id, command)
    assert len(_notes(db_path)) == 1

    replay = _complete(services, run.id, proposal.id, command)
    assert replay.payload.get("status") == "already_applied"
    assert len(_notes(db_path)) == 1

    with pytest.raises(IdempotencyConflict):
        _propose(
            services,
            run.id,
            WriteCommand(
                command_id="step-1",
                idempotency_key=command.idempotency_key,
                payload={"title": "换了一份内容", "body": "不应写入"},
            ),
        )
    assert len(_notes(db_path)) == 1
    actions = _by_id(_projection(services, store, build_default_catalog(), run.id))
    assert len(actions) == 1


def test_restart_keeps_the_committed_step_and_leaves_the_unanswered_one_a_draft(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, _store, catalog, clock = _services(db_path)
    run = _new_run(services)

    first = _command(run.id, "step-1", TITLE_A)
    proposal_a = _propose(services, run.id, first)
    services.dispatcher.enter_native_wait(run.id)
    _confirm(services, run, proposal_a.id)
    _complete(services, run.id, proposal_a.id, first)
    services.dispatcher.leave_native_wait(run.id)

    second = _command(run.id, "step-2", TITLE_B)
    proposal_b = _propose(services, run.id, second)
    services.dispatcher.enter_native_wait(run.id)
    assert services.runs.get_run(run.id).state == "awaiting_confirmation"
    assert [note["title"] for note in _notes(db_path)] == [TITLE_A]

    restarted_store = build_store(db_path)
    restarted = build_services(
        store=restarted_store,
        db_path=db_path,
        clock=clock,
        id_factory=CounterIds("restart"),
        profiles=ProviderProfileRegistry(),
        runtimes=ConfigurableRuntimeProvider(),
        catalog=catalog,
    )
    resolved_store = restarted_store
    converged = restarted.runs.reconcile_after_restart()
    assert [record.id for record in converged] == [run.id]
    settled = restarted.runs.get_run(run.id)
    assert settled.state == "interrupted"

    before = checkpointed_bytes(db_path)
    projection = _projection(restarted, resolved_store, catalog, run.id)
    actions = _by_id(projection)
    assert projection["runTerminal"] is True
    assert actions[proposal_a.id]["phase"] == PHASE_COMMITTED
    assert actions[proposal_a.id]["committed"] is True
    assert actions[proposal_b.id]["phase"] == PHASE_DRAFT
    assert actions[proposal_b.id]["committed"] is False
    assert actions[proposal_b.id]["canConfirm"] is False

    with pytest.raises(RunNotActive):
        restarted.dispatcher.reject(
            proposal_b.id, run_id=run.id, conversation_id=run.conversation_id
        )
    assert checkpointed_bytes(db_path) == before
    assert [note["title"] for note in _notes(db_path)] == [TITLE_A]

    retried = _new_run(restarted, conversation_id=run.conversation_id)
    modified = _command(retried.id, "step-2-retry", TITLE_C)
    proposal_c = _propose(restarted, retried.id, modified)
    restarted.dispatcher.enter_native_wait(retried.id)
    _confirm(restarted, retried, proposal_c.id)
    _complete(restarted, retried.id, proposal_c.id, modified)
    restarted.dispatcher.leave_native_wait(retried.id)

    assert [note["title"] for note in _notes(db_path)] == [TITLE_A, TITLE_C]
    old_projection = _by_id(
        _projection(restarted, resolved_store, catalog, run.id)
    )
    assert old_projection[proposal_b.id]["committed"] is False
    new_projection = _by_id(
        _projection(restarted, resolved_store, catalog, retried.id)
    )
    assert new_projection[proposal_c.id]["phase"] == PHASE_COMMITTED


def test_a_confirmed_action_without_receipt_is_not_committed_and_never_auto_retried(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    run = _new_run(services)
    command = _command(run.id, "step-1", TITLE_A)
    proposal = _propose(services, run.id, command)
    services.dispatcher.enter_native_wait(run.id)
    _confirm(services, run, proposal.id)
    services.runs.cancel(run.id, reason="user")

    projection = _by_id(_projection(services, store, catalog, run.id))[proposal.id]
    assert projection["status"] == "confirmed"
    assert projection["phase"] == PHASE_UNCONFIRMED
    assert projection["committed"] is False
    assert projection["retry"] == RETRY_NO_AUTOMATIC_RETRY
    with pytest.raises(RunNotActive):
        _complete(services, run.id, proposal.id, command)
    assert _notes(db_path) == []


def test_read_only_endpoint_projects_without_writing_and_never_leaks_scope(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, _store, catalog, _clock = _services(db_path)
    run = _new_run(services)
    command = _command(run.id, "step-1", TITLE_A)
    proposal = _propose(services, run.id, command)
    services.dispatcher.enter_native_wait(run.id)

    app = FastAPI()
    from app.api import agent_actions

    app.include_router(agent_actions.router, prefix="/api")
    wiring.configure(services)
    try:
        before = checkpointed_bytes(db_path)
        client = TestClient(app)
        response = client.get(f"/api/agent/runs/{run.id}/actions")
        assert response.status_code == 200, response.text
        assert checkpointed_bytes(db_path) == before
        body = response.json()
        assert body["runState"] == "awaiting_confirmation"
        assert body["runTerminal"] is False
        assert body["actions"][0]["actionId"] == proposal.id
        assert body["actions"][0]["phase"] == PHASE_PENDING_CONFIRMATION
        text = json.dumps(body, ensure_ascii=False)
        assert str(db_path) not in text
        assert "secret://" not in text

        missing = client.get("/api/agent/runs/run_unknown/actions")
        assert missing.status_code == 404
        assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    finally:
        wiring.reset()


def test_projection_reads_past_the_runtime_event_budget(tmp_path: Path) -> None:
    """A receipt appended after 5000 runtime events is still projected (PR #860 W1).

    The runtime event budget counts only what ``RunEventWriter`` appends, while
    the dispatcher and ledger append decision and receipt events directly. A run
    that already spent the budget and then proposes/confirms/applies must not be
    reported as an unexecuted draft just because the receipt sits past 5001.
    """

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, clock = _services(db_path)
    run = _new_run(services)

    budget = RunLimits().max_events
    filler = budget - store.count_events(run.id)
    assert filler > 0
    with store.write_transaction() as txn:
        for index in range(filler):
            txn.append_event(
                run_id=run.id,
                event_type=EventType.TEXT_DELTA,
                timestamp=clock(),
                payload={"text": f"runtime-{index}"},
            )
    assert store.count_events(run.id) == budget

    command = _command(run.id, "step-1", TITLE_A)
    proposal = _propose(services, run.id, command)
    services.dispatcher.enter_native_wait(run.id)
    _confirm(services, run, proposal.id)
    result = _complete(services, run.id, proposal.id, command)
    assert store.count_events(run.id) > budget + 1
    assert len(_notes(db_path)) == 1

    app = FastAPI()
    from app.api import agent_actions

    app.include_router(agent_actions.router, prefix="/api")
    wiring.configure(services)
    try:
        client = TestClient(app)
        response = client.get(f"/api/agent/runs/{run.id}/actions")
        assert response.status_code == 200, response.text
        body = response.json()
        action = _by_id(body)[proposal.id]
        assert action["status"] == "applied"
        assert action["phase"] == PHASE_COMMITTED
        assert action["committed"] is True
        assert action["retry"] == RETRY_IDEMPOTENT_REPLAY
        assert list(action["resourceIds"]) == list(result.resource_ids)
        assert action["revisions"] == dict(result.revisions)
    finally:
        wiring.reset()

    direct = _by_id(
        project_run_actions(
            run=services.runs.get_run(run.id),
            events=iter_run_events(store, run.id),
            catalog=catalog,
        )
    )
    assert direct[proposal.id]["phase"] == PHASE_COMMITTED


def test_a_provider_failure_after_the_first_commit_keeps_only_that_commit(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    runtime = _DeferredRuntime()
    run = _new_run(services, adapter=runtime)
    command = _command(run.id, "step-1", TITLE_A)
    proposal = _propose(services, run.id, command)
    services.dispatcher.enter_native_wait(run.id)
    _confirm(services, run, proposal.id)
    _complete(services, run.id, proposal.id, command)
    services.dispatcher.leave_native_wait(run.id)
    assert [note["title"] for note in _notes(db_path)] == [TITLE_A]

    runtime.callbacks.on_finished(
        RuntimeOutcome(
            finish_reason=FinishReason.ERROR,
            error_code="PROVIDER_UNAVAILABLE",
            error_message="连不上模型 Provider；这次没有生成结果。",
            http_status=502,
        )
    )
    settled = services.runs.get_run(run.id)
    assert settled.state == "failed"
    assert settled.finish_reason == "error"
    assert settled.error_code == "PROVIDER_UNAVAILABLE"

    projection = _projection(services, store, catalog, run.id)
    actions = _by_id(projection)
    assert projection["runTerminal"] is True
    assert actions[proposal.id]["phase"] == PHASE_COMMITTED
    assert actions[proposal.id]["committed"] is True
    assert [note["title"] for note in _notes(db_path)] == [TITLE_A]
    messages = services.conversations.list_messages(run.conversation_id).messages
    assert [message.role for message in messages if message.role == "assistant"] == []
