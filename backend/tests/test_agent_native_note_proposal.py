"""Native ``note.create`` / ``note.patch`` are proposals, executed once on confirm.

What these tests protect (ADJACENT-01):

* the model-facing call writes **nothing** to ``notes``: it records a proposal
  and a ``tool_proposed`` event whose payload is exactly the validated visible
  arguments plus the target revision - no run id, no authorization reference;
* the live run waits. Only after the user confirms, and only after the execution
  transaction commits, does the model receive the stored note and start its next
  turn (no fake resume, no second run);
* execution re-checks the confirmed action, its fingerprint and the run's active
  state in the write transaction; the note owner re-reads the target revision
  there too. A stale revision writes nothing and becomes a terminal ``failed``
  ``tool_result`` (the row keeps ``confirmed``: the frozen status set has no
  ``failed``), and the same confirmation is never executed twice;
* the public ``POST /agent/actions/dispatch`` cannot execute these actions, so a
  confirmed reference cannot be turned into an HTTP-recomposed write;
* cancel/restart follow the existing interruption contract: nothing is written
  and no pending proposal continues by itself.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.services import note_service
from app.services.agent.action_dispatcher import (
    ActionDispatcher,
    InvalidTransition,
    WriteCommand,
    WriteTarget,
)
from app.services.agent.native_runtime import NativeOpenAIRuntime
from app.services.agent.provider_service import (
    CREDENTIAL_OK,
    CredentialResolution,
)
from app.services.agent.run_service import RunNotActive, RunService
from app.services.agent.runtime_adapter import EventType
from app.services.agent.tools import build_default_catalog
from app.services.agent_store_sqlite import build_store
from app.storage import init_database
from tests.agent_support import default_profile, make_services

TITLE = "二分查找的循环不变量"
BODY = "保持 `[lo, hi)` 不变，退出时看 lo。"
BASE_URL = "https://api.example.invalid/v1"


# ---------------------------------------------------------------------------
# A provider that only plays the two rounds each test needs
# ---------------------------------------------------------------------------


class FakeCredentials:
    def __init__(self, secret: str | None = "sk-native-proposal") -> None:
        self._resolution = CredentialResolution(status=CREDENTIAL_OK, secret=secret)

    def resolve_credential(self, provider_id: str, *, base_url: str) -> CredentialResolution:
        return self._resolution


class FakeResponse:
    def __init__(self, body: object) -> None:
        self.status_code = 200
        self._body = body
        self.text = json.dumps(body, ensure_ascii=False)

    def json(self) -> Any:
        return self._body


class ToolCallClient:
    """Records every request and replays a fixed list of assistant messages."""

    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self._messages = messages
        self.requests: list[dict[str, Any]] = []
        self._index = 0

    def __call__(self, *args, **kwargs):
        factory = self

        class _Client:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def close(self) -> None:
                pass

            def post(self, url: str, *, headers=None, json=None):
                factory.requests.append({"url": url, "json": dict(json or {})})
                index = min(factory._index, len(factory._messages) - 1)
                factory._index += 1
                return FakeResponse(
                    {
                        "choices": [{"message": factory._messages[index]}],
                    }
                )

        return _Client()


def _tool_call_message(tool: str, arguments: dict[str, object], call_id: str = "call_1"):
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": tool.replace(".", "_"), "arguments": json.dumps(arguments)},
            }
        ],
    }


def _final_message(text: str) -> dict[str, Any]:
    return {"role": "assistant", "content": text}


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


def _services(db_path: Path):
    init_database(db_path)
    store = build_store(db_path)
    catalog = build_default_catalog()
    services, _, clock = make_services(store=store, db_path=db_path, catalog=catalog)
    return services, store, catalog, clock


def _run(services, *, context: dict[str, object] | None = None):
    conversation = services.conversations.create(title="笔记提议")
    return services.runs.create_run(
        conversation_id=conversation.id,
        user_input="把循环不变量记成一篇笔记",
        runtime_kind="native",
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


def _native(services, catalog, client) -> NativeOpenAIRuntime:
    return NativeOpenAIRuntime(
        providers=FakeCredentials(),
        catalog=catalog,
        context=services.context,
        http_client=client,
        dispatcher=services.dispatcher,
    )


def _notes(db_path: Path) -> list[dict[str, object]]:
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("SELECT * FROM notes")]


def _events(store, run_id: str):
    return list(store.list_events(run_id, after_seq=0, limit=200))


def _proposal(store, run_id: str) -> dict[str, object]:
    """Wait (bounded) for the proposal event, failing on a settled run."""

    for _ in range(500):
        for event in _events(store, run_id):
            if str(event.type) == EventType.TOOL_PROPOSED:
                return dict(event.payload)
        if store.get_run(run_id).state in {"completed", "failed", "cancelled", "interrupted"}:
            raise AssertionError("the run settled before proposing")
        time.sleep(0.01)
    raise AssertionError("no proposal was recorded")


def _wait_state(runs: RunService, run_id: str, state: str) -> str:
    """Wait (bounded) for the worker to reach the state the UI reads."""

    for _ in range(500):
        current = runs.get_run(run_id).state
        if str(current) == state:
            return str(current)
        if str(current) in {"completed", "failed", "cancelled", "interrupted"}:
            return str(current)
        time.sleep(0.01)
    raise AssertionError(f"run did not reach {state}")


def _wait_terminal(runs: RunService, run_id: str):
    for _ in range(1000):
        record = runs.get_run(run_id)
        if record.state in {"completed", "failed", "cancelled", "interrupted"}:
            return record
        time.sleep(0.01)
    raise AssertionError("the run did not settle")


def _decision_events(store, run_id: str) -> list[dict[str, object]]:
    return [
        dict(event.payload)
        for event in _events(store, run_id)
        if str(event.type) == EventType.TOOL_RESULT
        and "actionId" in event.payload
    ]


def _stored_note(db_path: Path, note_id: str) -> dict[str, Any]:
    return note_service.get_note(note_id, db_path=db_path)


# ---------------------------------------------------------------------------
# create: propose -> confirm -> one write -> the model gets the stored note
# ---------------------------------------------------------------------------


def test_create_is_a_proposal_and_the_confirmed_write_reaches_the_model_once(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    client = ToolCallClient(
        [
            _tool_call_message(
                "note.create", {"title": TITLE, "body": BODY, "goalIds": []}
            ),
            _final_message("记好了，先复习循环不变量。"),
        ]
    )
    run = _run(services)
    services.runs.start_run(run.id, adapter=_native(services, catalog, client))

    payload = _proposal(store, run.id)
    assert _wait_state(services.runs, run.id, "awaiting_confirmation") == "awaiting_confirmation"
    action_id = str(payload["actionId"])
    assert payload["tool"] == "note.create"
    assert payload["arguments"] == {"title": TITLE, "body": BODY}
    assert "target" not in payload
    # Nothing internal travels in the preview, and nothing was written yet.
    assert not {"runId", "authorizationRef", "fingerprint"} & set(payload)
    assert _notes(db_path) == []
    assert store.get_action(action_id).status == "proposed"

    services.dispatcher.confirm(
        action_id, run_id=run.id, conversation_id=run.conversation_id
    )
    settled = _wait_terminal(services.runs, run.id)

    assert settled.state == "completed"
    notes = _notes(db_path)
    assert len(notes) == 1
    note_id = str(notes[0]["id"])
    stored = _stored_note(db_path, note_id)
    assert (stored["title"], stored["bodyMarkdown"], stored["revision"]) == (
        TITLE,
        BODY,
        1,
    )
    receipt = store.get_action(action_id)
    assert receipt.status == "applied"
    assert receipt.resource_ids == (note_id,)
    assert receipt.revisions == {note_id: 1}

    decisions = _decision_events(store, run.id)
    assert [item["status"] for item in decisions] == ["confirmed", "applied"]
    applied = decisions[-1]
    assert applied["resourceIds"] == [note_id]
    assert applied["revisions"] == {note_id: 1}

    # The model's next turn received the stored note, not the arguments.
    second = client.requests[1]["json"]["messages"]
    tool_messages = [message for message in second if message.get("role") == "tool"]
    assert len(tool_messages) == 1
    result = json.loads(tool_messages[0]["content"])
    assert result["note"]["id"] == note_id
    assert result["note"]["revision"] == 1
    assert result["status"] == "applied"

    # A second confirmation is refused; the note was written exactly once.
    with pytest.raises(InvalidTransition) as excinfo:
        services.dispatcher.confirm(
            action_id, run_id=run.id, conversation_id=run.conversation_id
        )
    assert excinfo.value.detail["reason"] == "not_proposed"
    assert len(_notes(db_path)) == 1


# ---------------------------------------------------------------------------
# patch: the proposal binds the reviewed revision, and the domain re-reads it
# ---------------------------------------------------------------------------


def test_patch_preview_binds_the_revision_and_the_domain_writes_the_next_one(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    created = note_service.create_note(db_path=db_path, title=TITLE, body_markdown=BODY)
    note_id = str(created["note"]["id"])
    client = ToolCallClient(
        [
            _tool_call_message(
                "note.patch",
                {
                    "noteId": note_id,
                    "expectedRevision": 1,
                    "patch": {"body": "保持 `(lo, hi]` 不变。"},
                },
            ),
            _final_message("改好了。"),
        ]
    )
    run = _run(services, context=_learning_binding(note_id, 1))
    services.runs.start_run(run.id, adapter=_native(services, catalog, client))

    payload = _proposal(store, run.id)
    assert _wait_state(services.runs, run.id, "awaiting_confirmation") == "awaiting_confirmation"
    action_id = str(payload["actionId"])
    assert payload["arguments"] == {
        "noteId": note_id,
        "expectedRevision": 1,
        "patch": {"body": "保持 `(lo, hi]` 不变。"},
    }
    assert payload["target"] == {"resourceId": note_id, "expectedRevision": 1}
    assert _stored_note(db_path, note_id)["revision"] == 1

    services.dispatcher.confirm(
        action_id, run_id=run.id, conversation_id=run.conversation_id
    )
    settled = _wait_terminal(services.runs, run.id)

    assert settled.state == "completed"
    stored = _stored_note(db_path, note_id)
    assert stored["revision"] == 2
    assert stored["bodyMarkdown"] == "保持 `(lo, hi]` 不变。"
    assert store.get_action(action_id).revisions == {note_id: 2}
    assert _decision_events(store, run.id)[-1]["revisions"] == {note_id: 2}


# ---------------------------------------------------------------------------
# a stale confirmed patch: nothing written, terminal failed event, no retry
# ---------------------------------------------------------------------------


def test_a_stale_confirmed_patch_fails_terminal_and_never_retries(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    created = note_service.create_note(db_path=db_path, title=TITLE, body_markdown=BODY)
    note_id = str(created["note"]["id"])
    client = ToolCallClient(
        [
            _tool_call_message(
                "note.patch",
                {
                    "noteId": note_id,
                    "expectedRevision": 1,
                    "patch": {"title": "提议时看到的一版"},
                },
            ),
            _final_message("这次没有改成。"),
        ]
    )
    run = _run(services, context=_learning_binding(note_id, 1))
    services.runs.start_run(run.id, adapter=_native(services, catalog, client))

    payload = _proposal(store, run.id)
    assert _wait_state(services.runs, run.id, "awaiting_confirmation") == "awaiting_confirmation"
    action_id = str(payload["actionId"])
    # Someone else edits the note after the user saw revision 1.
    note_service.update_note(
        note_id,
        expected_revision=1,
        idempotency_key="elsewhere-1",
        db_path=db_path,
        title="别处改成的一版",
    )

    services.dispatcher.confirm(
        action_id, run_id=run.id, conversation_id=run.conversation_id
    )
    settled = _wait_terminal(services.runs, run.id)

    assert settled.state == "completed"
    stored = _stored_note(db_path, note_id)
    assert stored["revision"] == 2
    assert stored["title"] == "别处改成的一版"
    # The proposal never landed: the row keeps the user's confirmation and the
    # event stream carries the terminal failure the UI can render.
    assert store.get_action(action_id).status == "confirmed"
    decisions = _decision_events(store, run.id)
    statuses = [item["status"] for item in decisions]
    assert statuses == ["confirmed", "failed"]
    failure = decisions[-1]
    assert failure["error"]["code"] == "REVISION_CONFLICT"
    assert "applied" not in statuses

    # Re-running the same confirmation must not execute the domain a second time.
    command = WriteCommand(
        command_id="call_1",
        idempotency_key=f"{run.id}:call_1",
        payload=payload["arguments"],
        target=WriteTarget(resource_id=note_id, expected_revision=1),
    )
    with pytest.raises(InvalidTransition) as excinfo:
        services.dispatcher.complete_native_proposal(
            action_id, run_id=run.id, tool_name="note.patch", command=command
        )
    assert excinfo.value.detail["reason"] == "execution_failed"
    assert _stored_note(db_path, note_id)["revision"] == 2


def test_a_committed_write_is_returned_even_if_the_call_still_raises(tmp_path: Path) -> None:
    """A lost commit acknowledgement must not be reported as a failed write."""

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    conversation = services.conversations.create(title="笔记提议")
    run = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="记一条笔记",
        runtime_kind="native",
        config=default_profile(
            protocol="openai-compatible",
            credential_ref="secret:agent/profile-test",
        ).snapshot(),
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
    services.dispatcher.confirm(
        proposal.id, run_id=run.id, conversation_id=run.conversation_id
    )

    class _CommitThenRaise:
        """Commits the dispatch transaction, then reports a lost response."""

        def __init__(self, inner) -> None:
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        @contextlib.contextmanager
        def write_transaction(self):
            inner = self._inner.write_transaction()
            txn = inner.__enter__()
            try:
                yield txn
            finally:
                inner.__exit__(None, None, None)
                raise RuntimeError("commit acknowledgement lost")

    dispatcher = ActionDispatcher(
        store=_CommitThenRaise(store),
        runs=services.runs,
        authorizations=services.authorizations,
        catalog=catalog,
        context=services.context,
        clock=lambda: datetime.now(UTC),
        id_factory=lambda: "act_unused",
    )
    result = dispatcher.complete_native_proposal(
        proposal.id, run_id=run.id, tool_name="note.create", command=command
    )

    assert result.payload["status"] == "already_applied"
    assert len(_notes(db_path)) == 1
    assert store.get_action(proposal.id).status == "applied"
    assert [item["status"] for item in _decision_events(store, run.id)] == [
        "confirmed",
        "applied",
    ]


# ---------------------------------------------------------------------------
# reject: a real result for the model, no write
# ---------------------------------------------------------------------------


def test_a_rejected_proposal_returns_the_decision_to_the_model_without_writing(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    client = ToolCallClient(
        [
            _tool_call_message("note.create", {"title": TITLE, "body": BODY}),
            _final_message("好的，这次不写。"),
        ]
    )
    run = _run(services)
    services.runs.start_run(run.id, adapter=_native(services, catalog, client))

    payload = _proposal(store, run.id)
    assert _wait_state(services.runs, run.id, "awaiting_confirmation") == "awaiting_confirmation"
    action_id = str(payload["actionId"])
    services.dispatcher.reject(
        action_id, run_id=run.id, conversation_id=run.conversation_id
    )
    settled = _wait_terminal(services.runs, run.id)

    assert settled.state == "completed"
    assert _notes(db_path) == []
    assert store.get_action(action_id).status == "rejected"
    assert [item["status"] for item in _decision_events(store, run.id)] == ["rejected"]
    second = client.requests[1]["json"]["messages"]
    tool_messages = [message for message in second if message.get("role") == "tool"]
    assert json.loads(tool_messages[0]["content"])["status"] == "rejected"


# ---------------------------------------------------------------------------
# scope, cancel and restart
# ---------------------------------------------------------------------------


def test_a_native_proposal_is_decided_with_its_run_and_conversation(tmp_path: Path) -> None:
    from app.services.agent.action_dispatcher import ActionNotFound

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

    for decision in ("confirm", "reject"):
        method = getattr(services.dispatcher, decision)
        with pytest.raises(ActionNotFound):
            method(proposal.id)
        with pytest.raises(ActionNotFound):
            method(proposal.id, run_id=run.id)
        with pytest.raises(ActionNotFound):
            method(proposal.id, conversation_id=run.conversation_id)
        with pytest.raises(ActionNotFound):
            method(
                proposal.id,
                run_id=run.id,
                conversation_id="another-conversation",
            )
    assert store.get_action(proposal.id).status == "proposed"
    assert _notes(db_path) == []


def test_cancel_before_execution_writes_nothing_and_keeps_the_confirmation(
    tmp_path: Path,
) -> None:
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
    services.dispatcher.confirm(
        proposal.id, run_id=run.id, conversation_id=run.conversation_id
    )
    services.runs.cancel(run.id)

    with pytest.raises(RunNotActive):
        services.dispatcher.complete_native_proposal(
            proposal.id, run_id=run.id, tool_name="note.create", command=command
        )

    assert _notes(db_path) == []
    assert store.get_action(proposal.id).status == "confirmed"
    # The run is terminal, so the failed announcement is refused by the store:
    # only the decision fact exists, and no "applied" event was ever written.
    assert [item["status"] for item in _decision_events(store, run.id)] == ["confirmed"]


def test_a_write_that_landed_before_the_cancel_stays_committed(tmp_path: Path) -> None:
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
    services.dispatcher.confirm(
        proposal.id, run_id=run.id, conversation_id=run.conversation_id
    )
    services.dispatcher.complete_native_proposal(
        proposal.id, run_id=run.id, tool_name="note.create", command=command
    )
    services.runs.cancel(run.id)

    assert len(_notes(db_path)) == 1
    assert store.get_action(proposal.id).status == "applied"
    assert [item["status"] for item in _decision_events(store, run.id)] == [
        "confirmed",
        "applied",
    ]


def test_restart_interrupts_the_run_and_never_continues_a_pending_proposal(
    tmp_path: Path,
) -> None:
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

    converged = services.runs.reconcile_after_restart()

    assert [record.id for record in converged] == [run.id]
    assert services.runs.get_run(run.id).state == "interrupted"
    assert store.get_action(proposal.id).status == "proposed"
    assert _notes(db_path) == []


# ---------------------------------------------------------------------------
# the public dispatch endpoint cannot execute a native proposal
# ---------------------------------------------------------------------------


def test_public_dispatch_refuses_the_native_note_tools(tmp_path: Path) -> None:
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


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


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


def test_cancel_while_the_worker_waits_writes_nothing_and_ends_the_run(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    client = ToolCallClient(
        [
            _tool_call_message("note.create", {"title": TITLE, "body": BODY}),
            _final_message("不应该走到这一轮。"),
        ]
    )
    run = _run(services)
    services.runs.start_run(run.id, adapter=_native(services, catalog, client))

    payload = _proposal(store, run.id)
    assert _wait_state(services.runs, run.id, "awaiting_confirmation") == "awaiting_confirmation"
    services.runs.cancel(run.id)
    settled = _wait_terminal(services.runs, run.id)

    assert settled.state == "cancelled"
    assert _notes(db_path) == []
    assert store.get_action(str(payload["actionId"])).status == "proposed"
    assert [item["status"] for item in _decision_events(store, run.id)] == []
    assert len(client.requests) == 1


# ---------------------------------------------------------------------------
# the generic dispatch entry cannot become a second Native execution path
# ---------------------------------------------------------------------------


def test_generic_dispatch_cannot_execute_a_native_note_on_a_native_run(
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


def test_the_native_guard_keeps_other_callers_working(tmp_path: Path) -> None:
    """Only Native runs + the two note tools are closed; a fake run still writes."""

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
