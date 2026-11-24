"""Fixtures for the Native ``note.create`` / ``note.patch`` proposal slice (QA L2).

The approved slice (user-approved, implemented by Backend in ``wsl/t15y``) makes
the two note tools **proposal-only**: the model may ask, the user confirms, and
only then does one SQLite write happen. This module gives the QA tests a real
RunService + real dispatcher + real SQLite file + a loopback model fixture, so
"the side effect actually happened / did not happen" is read from the database
and not from a return value.

Two hard rules, matching the QA contract for this round:

* no real provider: the model is ``tests/support/fake_openai_provider.py`` on a
  loopback port assigned by the OS (no 8010/5173/3199);
* no fabricated recovery: nothing here re-opens a run or "resumes" it behind the
  product's back. Interrupt/restart tests ask the product to reconcile and then
  assert the refusal.
"""

from __future__ import annotations

import os
import sqlite3
import time as _time
from dataclasses import dataclass
from pathlib import Path

from app.services.agent.native_runtime import NativeOpenAIRuntime
from app.services.agent import wiring
from app.services.agent.run_events import read_page
from app.services.agent.runtime_adapter import EventType, RunState
from app.services.agent.tools import ToolContext, build_default_catalog
from app.services.agent_store_sqlite import build_store
from app.storage import init_database
from tests.agent_support import make_services
from tests.support.fake_openai_provider import FakeOpenAIProvider, text_reply, tool_call_reply
from tests.support.runtime_fixtures import FakeCredentials, snapshot, wait_terminal

NOTE_CREATE = "note.create"
NOTE_PATCH = "note.patch"
TITLE = "中序遍历的边界条件"
BODY = "循环不变量：处理完根之后，左子树一定已经遍历完。"


STRICT_ENV = "ZHIFAN_QA_STRICT"


def strict_mode() -> bool:
    """``ZHIFAN_QA_STRICT=1`` turns every "capability absent" skip into a failure.

    The final candidate is verified in this mode: an absent slice, an
    unadvertised tool, or an unreachable confirm→apply seam must fail the run
    instead of being filtered out of it.
    """

    return os.environ.get(STRICT_ENV, "").strip() == "1"


def unavailable(reason: str):
    """Skip while preparing; fail once the slice is a release gate."""

    import pytest

    if strict_mode():
        pytest.fail(f"[strict] note proposal slice is not verifiable: {reason}", pytrace=False)
    pytest.skip(reason)


def wire_tool_names(bodies: list[dict]) -> set[str]:
    if not bodies:
        return set()
    return {item["function"]["name"] for item in bodies[0].get("tools", [])}


class RunHandle:
    """A started run plus the waits a proposal needs."""

    def __init__(self, harness: "NoteProposalHarness", record) -> None:
        self.harness = harness
        self.record = record
        self.run_id = record.id
        self.conversation_id = record.conversation_id

    def events(self) -> list[dict]:
        page = read_page(self.harness.store, self.run_id, after=0, limit=200)
        return [event.to_wire() for event in page.events]

    def state(self) -> str:
        return str(self.harness.services.runs.get_run(self.run_id).state)

    def wait_first_request(self, *, timeout: float = 10.0) -> list[dict]:
        """Wait for the runtime to post its first model request (the wire)."""

        deadline = _time.monotonic() + timeout
        while _time.monotonic() < deadline:
            bodies = self.bodies()
            if bodies:
                return bodies
            _time.sleep(0.01)
        raise TimeoutError(
            f"the runtime posted no model request; state={self.state()} events={self.events()}")

    def wait_proposal(self, *, timeout: float = 10.0) -> dict:
        deadline = _time.monotonic() + timeout
        while _time.monotonic() < deadline:
            for event in self.events():
                payload = event.get("payload") or {}
                if event.get("type") == str(EventType.TOOL_PROPOSED) and payload.get("actionId"):
                    return payload
            _time.sleep(0.02)
        raise TimeoutError(
            f"no proposal was recorded; state={self.state()} events={self.events()}")

    def wait_terminal(self, *, timeout: float = 15.0):
        return wait_terminal(self.harness.services.runs, self.run_id, timeout=timeout)

    def bodies(self) -> list[dict]:
        return self.harness.provider.capture.chat_bodies()

    def tool_messages(self, *, round_index: int) -> list[dict]:
        body = self.bodies()[round_index]
        return [message for message in body.get("messages", []) if message.get("role") == "tool"]


@dataclass
class RunOutcome:
    record: object
    settled: object
    bodies: list[dict]
    events: list[dict]
    harness: "NoteProposalHarness"

    def events_of(self, event_type: EventType) -> list[dict]:
        return [event for event in self.events if event["type"] == str(event_type)]

    def tool_messages(self, *, round_index: int = 1) -> list[dict]:
        body = self.bodies[round_index]
        return [message for message in body.get("messages", []) if message.get("role") == "tool"]


class NoteProposalHarness:
    """One conversation, one real database, one loopback model script."""

    def __init__(self, tmp_path: Path, *, conversation_id: str = "conv-note-proposal") -> None:
        self.tmp_path = Path(tmp_path)
        self.db_path = self.tmp_path / "data" / "index" / "zhifan.sqlite3"
        init_database(self.db_path)
        store = build_store(self.db_path)
        self.services, self.store, self.clock = make_services(
            store=store, db_path=self.db_path)
        self.catalog = self.services.catalog
        self.conversation_id = self.services.conversations.create(
            title="笔记提议").id
        self.provider = FakeOpenAIProvider()
        self.provider.__enter__()
        # The proposal path lives in the execution owner, so the runtime must be
        # wired exactly like production assembly: with the dispatcher.
        self.runtime = NativeOpenAIRuntime(
            providers=FakeCredentials(),
            catalog=self.catalog,
            context=ToolContext(db_path=self.db_path),
            dispatcher=self.services.dispatcher,
        )
        self.services.runtimes.register(self.runtime)

    # -- lifecycle --------------------------------------------------------
    def close(self) -> None:
        self.provider.__exit__(None, None, None)

    # -- database reads ---------------------------------------------------
    def table(self, name: str, *, order: str = "rowid") -> list[dict]:
        with sqlite3.connect(self.db_path) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(f"SELECT * FROM {name} ORDER BY {order}")]

    def notes(self) -> list[dict]:
        return self.table("notes")

    def note_revisions(self, note_id: str) -> list[dict]:
        with sqlite3.connect(self.db_path) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(
                "SELECT * FROM note_revisions WHERE note_id = ? ORDER BY revision", (note_id,))]

    def action(self, action_id: str) -> dict:
        record = self.services.dispatcher.get_action(action_id)
        return {
            "id": record.id, "run_id": record.run_id, "tool": record.tool_name,
            "command_id": record.command_id, "idempotency_key": record.idempotency_key,
            "status": record.status, "resource_ids": list(record.resource_ids),
            "revisions": dict(record.revisions),
        }

    def confirm_internally(self, action_id: str, run_id: str, conversation_id: str) -> dict:
        """Owner-level confirm with the paired scope the native path requires."""

        return dict(self.services.dispatcher.confirm(
            action_id, run_id=run_id, conversation_id=conversation_id))

    def active_run(self, *, conversation_id: str | None = None) -> str:
        """A running run with no model call (for owner-level dispatcher checks)."""

        from app.services.agent.fake_runtime import FakeRuntime

        runtime = FakeRuntime(mode="hang")
        record = self.services.runs.create_run(
            conversation_id=conversation_id or self.conversation_id,
            user_input="（所有者层夹具：不调用模型）",
            runtime_kind=runtime.kind,
            config=snapshot(self.provider.base_url),
            selected_tools=tuple(self.catalog.names()),
        )
        self.services.runs.start_run(record.id, adapter=runtime)
        return record.id

    def propose_internally(self, run_id: str, *, tool: str = NOTE_CREATE,
                           payload: dict | None = None,
                           command_id: str = "cmd-internal", key: str = "idem-internal"):
        """Owner-level proposal (NOT the user path): no model, no wire."""

        from app.services.agent.action_dispatcher import WriteCommand

        body = payload if payload is not None else {"title": TITLE, "body": BODY}
        command = WriteCommand(command_id=command_id, idempotency_key=key, payload=body)
        record = self.services.dispatcher.propose(
            run_id=run_id, tool_name=tool, command=command)
        return record, command

    # -- run --------------------------------------------------------------
    def start(
        self,
        script: list[dict],
        *,
        user_input: str = "把这条笔记记下来。",
        selected_tools: tuple[str, ...] | None = None,
        note_binding: tuple[str, int] | None = None,
    ) -> "RunHandle":
        """Start a run without waiting: a proposal keeps the worker waiting."""

        self.provider.capture.script = list(script)
        self.provider.capture.requests.clear()
        context: dict[str, object] = {
            "history": {"omitted": 0, "truncated": False, "hasOlder": False}}
        if note_binding is not None:
            # The server-written stamp the run API freezes after require_same_context.
            context["learningContext"] = {"stamp": {
                "noteId": note_binding[0], "noteRevision": note_binding[1],
                "threadRevision": 3}}
        config = snapshot(self.provider.base_url)
        record = self.services.runs.create_run(
            conversation_id=self.conversation_id,
            user_input=user_input,
            runtime_kind=self.runtime.kind,
            config=config,
            context=context,
            selected_tools=tuple(selected_tools if selected_tools is not None
                                 else self.catalog.names()),
        )
        self.services.runs.start_run(record.id, adapter=self.runtime, conversation=())
        return RunHandle(self, record)

    def run(self, script: list[dict], **kwargs) -> RunOutcome:
        """Convenience for scripts that settle without waiting for a decision."""

        handle = self.start(script, **kwargs)
        settled = handle.wait_terminal()
        return RunOutcome(
            record=handle.record,
            settled=settled,
            bodies=self.provider.capture.chat_bodies(),
            events=handle.events(),
            harness=self,
        )


def _record_field(record: object, *names: str):
    for name in names:
        value = getattr(record, name, None)
        if value is not None:
            return value
    return None


def command_from_action(harness: "NoteProposalHarness", action_id: str, *, authorization_ref: str):
    """Rebuild the exact dispatch command from what the product stored.

    Discovery, not assumption: the record field names are tried in order, and a
    missing payload means the seam is not reachable from the outside (which the
    caller must treat as a gate failure, not as an unfalsifiable skip).
    """

    record = harness.services.dispatcher.get_action(action_id)
    payload = _record_field(record, "payload", "arguments", "command_payload")
    command = _record_field(record, "command")
    if payload is None and isinstance(command, dict):
        payload = command.get("payload")
    if not isinstance(payload, dict):
        return None
    return WriteCommand(
        command_id=str(_record_field(record, "command_id", "commandId") or ""),
        idempotency_key=str(_record_field(record, "idempotency_key", "idempotencyKey") or ""),
        payload=dict(payload),
        authorization_ref=authorization_ref,
    )


def apply_confirmed(harness: "NoteProposalHarness", action_id: str) -> dict:
    """Drive "user confirmed" to "row exists" using only public product behaviour.

    Order of discovery:

    1. ``confirm`` applies in the same call (returns ``status``/``resourceIds``);
    2. a dedicated apply entry point exists on the dispatcher;
    3. the stored action carries the command payload, so the same command can be
       dispatched with the issued grant.

    Returns the applied result (``{"status", "resourceIds", "revisions"}``).
    Raises ``LookupError`` with the reason when none of the three is reachable.
    """

    dispatcher = harness.services.dispatcher
    confirmed = dict(dispatcher.confirm(action_id))
    if confirmed.get("status") in {"applied", "already_applied"}:
        return confirmed

    for name in ("apply", "apply_action", "dispatch_confirmed", "apply_confirmed"):
        method = getattr(dispatcher, name, None)
        if callable(method):
            try:
                result = method(action_id)
            except TypeError:
                continue
            if isinstance(result, dict):
                return result

    ref = str(confirmed.get("authorizationRef") or "")
    command = command_from_action(harness, action_id, authorization_ref=ref)
    if command is None:
        raise LookupError(
            "confirmed proposal exposes no command payload; the confirm→apply seam "
            "is not reachable from the public dispatcher/store surface")
    record = dispatcher.get_action(action_id)
    write = dispatcher.dispatch(
        run_id=record.run_id, tool_name=record.tool_name, command=command)
    return write.to_wire()


def propose_note_create_reply(*, call_id: str = "call_note_1", title: str = TITLE, body: str = BODY) -> dict:
    return tool_call_reply(NOTE_CREATE, {"title": title, "body": body}, call_id=call_id)


def propose_note_patch_reply(note_id: str, expected_revision: int, *,
                             call_id: str = "call_note_2", body: str = BODY + "\n补充一句。") -> dict:
    return tool_call_reply(
        NOTE_PATCH,
        {"noteId": note_id, "expectedRevision": expected_revision,
         "patch": {"body": body}},
        call_id=call_id,
    )


class PublicApi:
    """The user path: the Agent HTTP surface, in-process (no port)."""

    def __init__(self, harness: "NoteProposalHarness") -> None:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api import agent as agent_api

        wiring.reset()
        wiring.configure(harness.services)
        app = FastAPI()
        app.include_router(agent_api.router, prefix="/api")
        self._client = TestClient(app)

    def confirm(self, action_id: str, body: dict | None = None):
        return self._client.post(f"/api/agent/actions/{action_id}/confirm", json=body)

    def reject(self, action_id: str, body: dict | None = None):
        return self._client.post(f"/api/agent/actions/{action_id}/reject", json=body)

    def run(self, run_id: str):
        return self._client.get(f"/api/agent/runs/{run_id}")

    def events(self, run_id: str, *, after: int = 0):
        return self._client.get(f"/api/agent/runs/{run_id}/events", params={"after": after})


def wait_for_receipt(
    harness: "NoteProposalHarness", run_id: str, *, timeout: float = 5.0,
) -> dict:
    """Poll the run's event stream until the *real* applied receipt appears.

    The receipt is the product's own record (``TOOL_RESULT`` with ``status`` and
    the stored resource ids/revisions), so an asynchronous confirmation is
    supported by polling rather than by fabricating a dispatch.
    """

    from app.services.agent.runtime_adapter import EventType

    deadline = _time.monotonic() + timeout
    last: list[dict] = []
    while _time.monotonic() < deadline:
        page = read_page(harness.store, run_id, after=0, limit=200)
        last = [event.to_wire() for event in page.events]
        for event in last:
            payload = event.get("payload") or {}
            if event.get("type") == str(EventType.TOOL_RESULT) and payload.get(
                "status"
            ) in {"applied", "already_applied"}:
                return payload
            if event.get("type") == str(EventType.TOOL_RESULT) and payload.get(
                "status"
            ) in {"rejected", "failed"}:
                return payload
        _time.sleep(0.02)
    raise TimeoutError(
        "no applied/rejected receipt event appeared within "
        f"{timeout}s; public confirm did not lead to an application. events={last}")


def wait_for_model_turn(
    harness: "NoteProposalHarness", *, after_requests: int, timeout: float = 5.0,
) -> list[dict]:
    """Wait until the runtime posts another model request (the next round)."""

    deadline = _time.monotonic() + timeout
    while _time.monotonic() < deadline:
        bodies = harness.provider.capture.chat_bodies()
        if len(bodies) > after_requests:
            return bodies[after_requests:]
        _time.sleep(0.02)
    raise TimeoutError(f"the runtime posted no model turn after request #{after_requests}")


__all__ = [
    "BODY", "RunHandle", "NOTE_CREATE", "NOTE_PATCH", "NoteProposalHarness", "RunOutcome", "STRICT_ENV",
    "TITLE", "PublicApi", "apply_confirmed", "command_from_action",
    "propose_note_create_reply", "propose_note_patch_reply", "strict_mode", "text_reply",
    "unavailable", "wait_for_model_turn", "wait_for_receipt", "wire_tool_names",
]
