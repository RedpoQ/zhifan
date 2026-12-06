"""Scope, authorization, and replay for live note proposals."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.services.agent.action_dispatcher import WriteCommand
from app.services.agent.runtime_adapter import EventType
from app.services.agent.tools import build_default_catalog
from app.services.agent_store_sqlite import build_store
from app.storage import init_database
from tests.agent_support import default_profile, make_services

TITLE = "二分查找的循环不变量"
BODY = "保持 `[lo, hi)` 不变，退出时看 lo。"


def _services(db_path: Path, *, confirmation_window_seconds: float | None = None):
    init_database(db_path)
    store = build_store(db_path)
    catalog = build_default_catalog()
    services, _, clock = make_services(
        store=store,
        db_path=db_path,
        catalog=catalog,
        confirmation_window_seconds=confirmation_window_seconds,
    )
    return services, store, catalog, clock


def _run(services, *, context: dict[str, object] | None = None):
    conversation = services.conversations.create(title="笔记提议")
    return services.runs.create_run(
        conversation_id=conversation.id,
        user_input="把循环不变量记成一篇笔记",
        runtime_kind="dsh",
        config=default_profile(
            protocol="openai-compatible",
            credential_ref="secret:agent/profile-test",
        ).snapshot(),
        context=context,
        selected_tools=("note.create", "note.patch"),
    )


def _learning_binding(note_id: str, revision: int) -> dict[str, object]:
    """The server-written stamp the run API freezes after require_same_context."""

    return {
        "learningContext": {
            "stamp": {"noteId": note_id, "noteRevision": revision, "threadRevision": 3}
        }
    }


def _notes(db_path: Path) -> list[dict[str, object]]:
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("SELECT * FROM notes")]


def _events(store, run_id: str):
    return list(store.list_events(run_id, after_seq=0, limit=200))


def test_public_dispatch_refuses_live_note_tools(tmp_path: Path) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import agent as agent_api
    from app.services.agent import wiring

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    run = _run(services)
    services.runs.start_run(run.id, adapter=_hang_runtime())
    command = WriteCommand(
        command_id="call_1",
        idempotency_key=f"{run.id}:call_1",
        payload={"title": TITLE, "body": BODY},
    )
    proposal = services.dispatcher.propose(
        run_id=run.id, tool_name="note.create", command=command
    )
    granted = services.dispatcher.confirm(
        proposal.id, run_id=run.id, conversation_id=run.conversation_id
    )

    wiring.configure(services)
    try:
        app = FastAPI()
        app.include_router(agent_api.router, prefix="/api")
        client = TestClient(app)
        response = client.post(
            "/api/agent/actions/dispatch",
            json={
                "runId": run.id,
                "toolName": "note.create",
                "commandId": "call_1",
                "idempotencyKey": command.idempotency_key,
                "payload": {"title": TITLE, "body": BODY},
                "authorizationRef": granted["authorizationRef"],
            },
        )
    finally:
        wiring.reset()

    assert response.status_code == 400
    body = response.json()["detail"]
    assert body["code"] == "MODEL_CAPABILITY_UNSUPPORTED"
    assert body["reason"] == "native_proposal_only"
    assert _notes(db_path) == []
    assert store.get_action(proposal.id).status == "confirmed"


def _hang_runtime():
    from app.services.agent.fake_runtime import FakeRuntime

    return FakeRuntime(mode="hang")


def test_patch_proposal_must_match_the_run_previewed_note_binding() -> None:
    """The model cannot name an arbitrary note id or version (server binding wins)."""

    from app.services.agent.tools import ToolNotAllowed, ToolSpec

    spec: ToolSpec | None = build_default_catalog().get("note.patch")
    assert spec is not None and spec.proposal_plan is not None
    binding = _learning_binding("note-bound", 4)

    # No verified binding: refuse before proposing at all.
    with pytest.raises(ToolNotAllowed) as missing:
        spec.proposal_plan(
            {"noteId": "note-bound", "expectedRevision": 4, "patch": {"title": "t"}},
            {},
        )
    assert missing.value.detail["argument"] == "noteId"

    # A different note, and a different revision, are both refused.
    with pytest.raises(ToolNotAllowed):
        spec.proposal_plan(
            {"noteId": "note-other", "expectedRevision": 4, "patch": {"title": "t"}},
            binding,
        )
    with pytest.raises(ToolNotAllowed) as stale:
        spec.proposal_plan(
            {"noteId": "note-bound", "expectedRevision": 3, "patch": {"title": "t"}},
            binding,
        )
    assert stale.value.detail["boundNoteId"] == "note-bound"
    assert stale.value.detail["boundRevision"] == 4

    plan = spec.proposal_plan(
        {"noteId": "note-bound", "expectedRevision": 4, "patch": {"title": "t"}},
        binding,
    )
    assert plan.target is not None
    assert (plan.target.resource_id, plan.target.expected_revision) == ("note-bound", 4)


def test_the_live_wait_uses_the_run_owner_and_a_cancel_is_never_revived(
    tmp_path: Path,
) -> None:
    """``awaiting_confirmation`` is the RunService state, not a UI inference."""

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    run = _run(services)
    services.runs.start_run(run.id, adapter=_hang_runtime())

    waiting = services.dispatcher.enter_native_wait(run.id)
    assert waiting.state == "awaiting_confirmation"
    resumed = services.dispatcher.leave_native_wait(run.id)
    assert resumed.state == "running"

    services.dispatcher.enter_native_wait(run.id)
    services.runs.cancel(run.id)
    after_cancel = services.dispatcher.leave_native_wait(run.id)
    assert after_cancel.state == "cancelled"


def test_an_unanswered_confirmation_ends_the_run_instead_of_waiting_forever(
    tmp_path: Path,
) -> None:
    """#149 R-04: the wait is bounded by the confirmation window, and the run ends.

    Before the fix the live wait only stopped when a decision appeared or the run
    was cancelled, so nobody answering the panel left the run ``awaiting_confirmation``
    indefinitely (the run budget is only asserted when an event arrives).
    """

    from app.services.agent.run_errors import CONFIRMATION_EXPIRED_MESSAGE

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, _catalog, _clock = _services(db_path, confirmation_window_seconds=0.1)
    run = _run(services)
    services.runs.start_run(run.id, adapter=_hang_runtime())

    result = services.dispatcher.execute_live_proposal(
        run_id=run.id,
        tool_name="note.create",
        call_id="call_1",
        idempotency_key=f"{run.id}:call_1",
        arguments={"title": TITLE, "body": BODY},
        should_stop=lambda: False,
    )

    # Nothing executed, and the caller is told to stop waiting.
    assert result is None
    assert _notes(db_path) == []
    action = store.find_action(run_id=run.id, idempotency_key=f"{run.id}:call_1")
    assert action is not None and action.status == "proposed"

    # The run left ``awaiting_confirmation`` with a named reason the panel shows.
    settled = services.runs.get_run(run.id)
    assert settled.state == "interrupted"
    assert settled.error_code == "RUN_INTERRUPTED"
    assert settled.error_message == CONFIRMATION_EXPIRED_MESSAGE
    terminal = _events(store, run.id)[-1]
    assert terminal.type == EventType.TERMINAL
    assert terminal.payload["reason"] == "confirmation-expired"


def test_generic_dispatch_cannot_execute_a_live_note_on_a_dsh_run(
    tmp_path: Path,
) -> None:
    """A confirmed reference is not a way around the waiting live run."""

    from dataclasses import replace

    from app.services.agent.tools import ToolNotAllowed

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    run = _run(services)
    services.runs.start_run(run.id, adapter=_hang_runtime())
    command = WriteCommand(
        command_id="call_1",
        idempotency_key=f"{run.id}:call_1",
        payload={"title": TITLE, "body": BODY},
    )
    proposal = services.dispatcher.propose(
        run_id=run.id, tool_name="note.create", command=command
    )
    granted = services.dispatcher.confirm(
        proposal.id, run_id=run.id, conversation_id=run.conversation_id
    )

    with pytest.raises(ToolNotAllowed) as excinfo:
        services.dispatcher.dispatch(
            run_id=run.id,
            tool_name="note.create",
            command=replace(command, authorization_ref=str(granted["authorizationRef"])),
        )

    assert excinfo.value.detail["reason"] == "native_proposal_only"
    assert _notes(db_path) == []
    assert store.get_action(proposal.id).status == "confirmed"


def test_the_live_run_guard_keeps_other_callers_working(tmp_path: Path) -> None:
    """The live confirmation guard applies to DSH runs. A fake run can dispatch directly."""

    from dataclasses import replace

    from app.services.agent.action_dispatcher import fingerprint_of

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    conversation = services.conversations.create(title="legacy caller")
    run = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="记一条笔记",
        runtime_kind="fake",
        config=default_profile(protocol="openai-compatible").snapshot(),
        selected_tools=("note.create",),
    )
    services.runs.start_run(run.id, adapter=_hang_runtime())
    command = WriteCommand(
        command_id="call_1",
        idempotency_key=f"{run.id}:call_1",
        payload={"title": TITLE, "body": BODY},
    )
    proposal = services.dispatcher.propose(
        run_id=run.id, tool_name="note.create", command=command
    )
    grant = services.authorizations.issue(
        run_id=run.id,
        action_category="note.create",
        scope={
            "runId": run.id,
            "tool": "note.create",
            "fingerprint": fingerprint_of("note.create", command),
        },
    )
    services.dispatcher.confirm(
        proposal.id, run_id=run.id, conversation_id=run.conversation_id
    )

    result = services.dispatcher.dispatch(
        run_id=run.id,
        tool_name="note.create",
        command=replace(command, authorization_ref=grant.ref),
    )
    assert result.status == "applied"
    assert len(_notes(db_path)) == 1
    assert store.get_action(proposal.id).status == "applied"


def test_a_repeated_provider_call_id_reuses_the_recorded_action(tmp_path: Path) -> None:
    """A replayed assistant message resolves to the same action, not a new card."""

    from app.services.agent.action_dispatcher import IdempotencyConflict

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    run = _run(services)
    services.runs.start_run(run.id, adapter=_hang_runtime())
    command = WriteCommand(
        command_id="call_1",
        idempotency_key=f"{run.id}:call_1",
        payload={"title": TITLE, "body": BODY},
    )

    first = services.dispatcher.propose(
        run_id=run.id, tool_name="note.create", command=command
    )
    second = services.dispatcher.propose(
        run_id=run.id, tool_name="note.create", command=command
    )

    assert second.id == first.id
    proposals = [
        event for event in _events(store, run.id) if str(event.type) == EventType.TOOL_PROPOSED
    ]
    assert len(proposals) == 1
    assert _notes(db_path) == []

    with pytest.raises(IdempotencyConflict):
        services.dispatcher.propose(
            run_id=run.id,
            tool_name="note.create",
            command=WriteCommand(
                command_id="call_1",
                idempotency_key=command.idempotency_key,
                payload={"title": "另一份内容", "body": BODY},
            ),
        )
