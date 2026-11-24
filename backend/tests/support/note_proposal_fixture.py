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

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from app.services.agent.native_runtime import NativeOpenAIRuntime
from app.services.agent.run_events import read_page
from app.services.agent.runtime_adapter import EventType, RunState
from app.services.agent.tools import ToolContext, ToolRisk, build_default_catalog
from app.storage import init_database
from tests.agent_support import make_services
from tests.support.fake_openai_provider import FakeOpenAIProvider, text_reply, tool_call_reply
from tests.support.runtime_fixtures import FakeCredentials, snapshot, wait_terminal

NOTE_CREATE = "note.create"
NOTE_PATCH = "note.patch"
TITLE = "中序遍历的边界条件"
BODY = "循环不变量：处理完根之后，左子树一定已经遍历完。"


def note_slice_reason(catalog=None) -> str:
    """Why the proposal slice looks unavailable in this build (empty = available).

    Deliberately capability-shaped rather than flag-shaped: the slice is "the
    model can propose a note write and nothing is written until confirmation".
    A build where the tool is not advertised to the model, or where it still
    executes its handler directly, is *not* that slice.
    """

    catalog = catalog or build_default_catalog()
    spec = catalog.get(NOTE_CREATE)
    if spec is None:
        return "note.create is not registered"
    risk = str(spec.risk)
    proposes = risk == str(ToolRisk.PROPOSE) or bool(
        getattr(spec, "propose_only", False) or getattr(spec, "requires_confirmation", False))
    if not proposes:
        return f"note.create risk is {risk!r}: this build writes directly, not via a proposal"
    if not bool(getattr(spec, "wired", True)):
        return "note.create is declared but not wired"
    return ""


def wire_tool_names(bodies: list[dict]) -> set[str]:
    if not bodies:
        return set()
    return {item["function"]["name"] for item in bodies[0].get("tools", [])}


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
        self.services, self.store, self.clock = make_services(db_path=self.db_path)
        self.catalog = self.services.catalog
        self.conversation_id = conversation_id
        self.provider = FakeOpenAIProvider()
        self.provider.__enter__()
        self.runtime = NativeOpenAIRuntime(
            providers=FakeCredentials(),
            catalog=self.catalog,
            context=ToolContext(db_path=self.db_path),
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

    # -- run --------------------------------------------------------------
    def run(
        self,
        script: list[dict],
        *,
        user_input: str = "把这条笔记记下来。",
        selected_tools: tuple[str, ...] | None = None,
    ) -> RunOutcome:
        self.provider.capture.script = list(script)
        self.provider.capture.requests.clear()
        config = snapshot(self.provider.base_url)
        record = self.services.runs.create_run(
            conversation_id=self.conversation_id,
            user_input=user_input,
            runtime_kind=self.runtime.kind,
            config=config,
            context={"history": {"omitted": 0, "truncated": False, "hasOlder": False}},
            selected_tools=tuple(selected_tools if selected_tools is not None
                                 else self.catalog.names()),
        )
        self.services.runs.start_run(record.id, adapter=self.runtime, conversation=())
        settled = wait_terminal(self.services.runs, record.id)
        page = read_page(self.store, record.id, after=0, limit=200)
        return RunOutcome(
            record=record,
            settled=settled,
            bodies=self.provider.capture.chat_bodies(),
            events=[event.to_wire() for event in page.events],
            harness=self,
        )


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


__all__ = [
    "BODY", "NOTE_CREATE", "NOTE_PATCH", "NoteProposalHarness", "RunOutcome", "TITLE",
    "note_slice_reason", "propose_note_create_reply", "propose_note_patch_reply",
    "text_reply", "wire_tool_names",
]
