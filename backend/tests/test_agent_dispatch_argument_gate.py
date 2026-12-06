"""The declared ``input_schema`` is a gate on the execution entry too (#484).

#479 put ``validate_tool_arguments`` on the MCP transport. That is a transport,
not the owner of execution: ``ActionDispatcher`` is the only module that calls a
handler, and ``POST /api/agent/actions/dispatch`` reaches it without ever
passing the MCP door. The three cases below were real writes made that way before
this slice:

* an ``artifact.create`` carrying an extra key the schema does not declare was
  refused by MCP and stored by the dispatch entry;
* ``document.search`` with ``topK=1000`` was refused by MCP and answered
  ``applied`` here, with the retriever silently clamping to 20;
* a grant-bearing write only failed *after* the one-shot confirmation was spent.

The dispatch entry now calls the same ``validate_tool_arguments`` (the rule lives
once, in ``tools/spec.py``) before the idempotency read and before the grant, so
the refusal is the one the model already knows: ``reason=invalid_arguments`` with
the field, the rule and the next step. No new error code is invented here.

What this slice deliberately does **not** change is the artifact normalization
order. ``execute_artifact`` normalizes the model's blocks before it dispatches;
this entry has no normalization step and stores what it was given. Closing that
asymmetry is either a schema change (the block envelope is the frontend
decoder's contract) or a behavior change on a second write entry, and both are
separate tickets. ``test_the_artifact_normalization_edge_is_unchanged`` pins the
current semantics so a silent change trips it instead of shipping.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.services.agent.action_dispatcher import WriteCommand, fingerprint_of
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.tools import (
    ToolNotAllowed,
    build_default_catalog,
    validate_tool_arguments,
)
from app.services.agent.tools.artifacts import normalize_artifact_arguments
from app.storage import init_database
from tests.agent_support import default_profile, make_services

ARTIFACT_TOOL = "artifact.create"
ACTIVITY_TOOL = "activity.record_external"
SEARCH_TOOL = "document.search"
NOTE_CREATE = "note.create"
NOTE_PATCH = "note.patch"
TITLE = "教我二分查找"
BLOCKS = [
    {"id": "intro", "component": "markdown", "props": {"text": "先看正文"}},
    {"id": "step", "component": "hint", "props": {"summary": "提示", "body": "先看左边界"}},
]
ACTIVITY_PAYLOAD = {"verbatim": "读了 45 分钟", "occurredAt": "2026-11-04"}


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


def _rows(db_path: Path, table: str) -> list[dict]:
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(f"SELECT * FROM {table}")]


class Harness:
    """A running run plus the real composition, against a real database file."""

    def __init__(
        self, db_path: Path, *, tool: str, selected_tools: tuple[str, ...] | None = None
    ) -> None:
        self.tool = tool
        self.services, self.store, self.clock = make_services(db_path=db_path)
        self.runs = self.services.runs
        self.dispatcher = self.services.dispatcher
        self.authorizations = self.services.authorizations
        runtime = FakeRuntime(mode="hang")
        record = self.runs.create_run(
            conversation_id="conv-gate",
            user_input=TITLE,
            runtime_kind=runtime.kind,
            config=default_profile().snapshot(),
            selected_tools=selected_tools if selected_tools is not None else (tool,),
        )
        self.runs.start_run(record.id, adapter=runtime)
        self.run_id = record.id

    def command(self, *, key: str, payload: dict) -> WriteCommand:
        return WriteCommand(command_id=f"cmd-{key}", idempotency_key=key, payload=payload)

    def granted(self, command: WriteCommand) -> WriteCommand:
        scope = {
            "runId": self.run_id,
            "tool": self.tool,
            "fingerprint": fingerprint_of(self.tool, command),
        }
        grant = self.authorizations.issue(
            run_id=self.run_id, action_category=self.tool, scope=scope
        )
        return WriteCommand(
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            payload=command.payload,
            target=command.target,
            authorization_ref=grant.ref,
        )

    def dispatch(self, command: WriteCommand):
        return self.dispatcher.dispatch(
            run_id=self.run_id, tool_name=self.tool, command=command
        )

    def receipt(self, key: str):
        return self.store.find_action(run_id=self.run_id, idempotency_key=key)


def _refusal(excinfo: pytest.ExceptionInfo[ToolNotAllowed]) -> dict:
    error = excinfo.value
    # The frozen tool code, the same one #479's MCP refusal carries.
    assert error.code == "MODEL_CAPABILITY_UNSUPPORTED"
    detail = error.detail
    assert detail["reason"] == "invalid_arguments"
    # No invented code and no fabricated domain refusal: the schema refused.
    assert "domainCode" not in detail
    assert detail["nextStep"].strip()
    return detail


# ---------------------------------------------------------------------------
# Case 1: an extra key the schema does not declare
# ---------------------------------------------------------------------------


def test_dispatch_refuses_an_extra_key_and_stores_nothing(db_path: Path) -> None:
    harness = Harness(db_path, tool=ARTIFACT_TOOL)
    # MCP refused exactly this payload (#479, #484 audit §2.2); the dispatch
    # entry used to store it, because it read the HTTP body straight into the
    # handler.
    command = harness.command(
        key="extra-key", payload={"title": TITLE, "blocks": BLOCKS, "goalIds": ["goal-1"]}
    )

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(command)

    detail = _refusal(excinfo)
    assert detail["argument"] == "goalIds"
    assert detail["rule"] == "additionalProperties"
    # Nothing was written and nothing is replayable: the refusal came first.
    assert _rows(db_path, "artifacts") == []
    assert harness.receipt("extra-key") is None


# ---------------------------------------------------------------------------
# Case 2: an argument above the declared maximum
# ---------------------------------------------------------------------------


def test_dispatch_refuses_top_k_above_the_maximum_instead_of_clamping(
    db_path: Path,
) -> None:
    harness = Harness(db_path, tool=SEARCH_TOOL)
    # ``local_retrieval`` clamps ``top_k`` to 20, so this used to come back as
    # fewer hits and ``status=applied`` - a truncation the caller could not see.
    command = harness.command(
        key="top-k", payload={"query": "binary search", "topK": 1000}
    )

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(command)

    detail = _refusal(excinfo)
    assert detail["argument"] == "topK"
    assert detail["rule"] == "maximum"
    assert harness.receipt("top-k") is None


def test_the_read_entry_refuses_the_same_argument(db_path: Path) -> None:
    """``execute_read`` is the second handler edge; MCP validates before it."""

    harness = Harness(db_path, tool=SEARCH_TOOL)

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatcher.execute_read(
            run_id=harness.run_id,
            tool_name=SEARCH_TOOL,
            arguments={"query": "binary search", "topK": 1000},
        )

    detail = _refusal(excinfo)
    assert detail["argument"] == "topK"
    assert detail["rule"] == "maximum"


def test_the_read_entry_keeps_its_own_refusal_for_a_write_tool(db_path: Path) -> None:
    """A write tool sent to the read entry still reads as a wrong entry.

    The schema gate sits after that refusal on purpose: an argument mistake must
    not be reported for a call this entry will not execute anyway.
    """

    harness = Harness(
        db_path, tool=SEARCH_TOOL, selected_tools=(SEARCH_TOOL, ACTIVITY_TOOL)
    )

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatcher.execute_read(
            run_id=harness.run_id,
            tool_name=ACTIVITY_TOOL,
            arguments={**ACTIVITY_PAYLOAD, "goalIds": ["goal-1"]},
        )

    assert excinfo.value.detail["reason"] == "not_a_read_tool"


# ---------------------------------------------------------------------------
# The acceptance criterion: one input, one answer on both entries
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "payload"),
    [
        (ARTIFACT_TOOL, {"title": TITLE, "blocks": BLOCKS, "goalIds": ["goal-1"]}),
        (SEARCH_TOOL, {"query": "binary search", "topK": 1000}),
        (SEARCH_TOOL, {"query": "binary search", "topK": 0}),
    ],
)
def test_both_entries_refuse_the_same_input_identically(
    db_path: Path, tool: str, payload: dict
) -> None:
    """The MCP entry refuses at the transport; this entry must refuse the same way.

    Same input, same ``reason`` / ``argument`` / ``rule`` / ``nextStep``, and the
    same message text -- the model must not be able to tell which door its call
    came through.
    """

    harness = Harness(db_path, tool=tool)
    # The same declaration both edges read: one catalog, one rule.
    spec = build_default_catalog().require(tool)
    command = harness.command(key="same-input", payload=payload)

    with pytest.raises(ToolNotAllowed) as transport:
        validate_tool_arguments(spec, payload)
    with pytest.raises(ToolNotAllowed) as dispatch:
        harness.dispatch(command)

    assert dispatch.value.detail == transport.value.detail
    assert str(dispatch.value) == str(transport.value)


# ---------------------------------------------------------------------------
# Case 3: the refusal must not spend the confirmation
# ---------------------------------------------------------------------------


def test_refusal_happens_before_the_grant_is_spent(db_path: Path) -> None:
    harness = Harness(db_path, tool=ACTIVITY_TOOL)
    command = harness.granted(
        harness.command(
            key="spends-grant",
            payload={**ACTIVITY_PAYLOAD, "goalIds": ["goal-1"]},
        )
    )

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(command)

    detail = _refusal(excinfo)
    assert detail["argument"] == "goalIds"
    # The one-shot confirmation is still usable and nothing was recorded: the
    # refusal happened before step 6 instead of leaving a half-failed write.
    grant = harness.store.get_grant(command.authorization_ref)
    assert grant is not None
    assert grant.consumed_at is None
    assert _rows(db_path, "learning_activities") == []
    assert harness.receipt("spends-grant") is None


# ---------------------------------------------------------------------------
# The semantics this slice keeps: normalization stays at the MCP edge
# ---------------------------------------------------------------------------


def test_the_artifact_normalization_edge_is_unchanged(db_path: Path) -> None:
    """This entry validates and stores; it still does not normalize.

    A block is a bare ``object`` in the schema (its envelope belongs to the
    frontend ``decodeOpenUIArtifact``), so the gate has nothing to refuse here,
    and the row keeps the legacy fields verbatim while ``execute_artifact``
    normalizes the same input first. Narrowing the schema or normalizing on this
    entry would each change a contract this slice is not authorized to change;
    the asymmetry is recorded, not silently re-decided.
    """

    harness = Harness(db_path, tool=ARTIFACT_TOOL)
    legacy_blocks = [{"component": "hint", "title": "提示", "text": "先看左边界"}]
    command = harness.command(
        key="legacy-blocks", payload={"title": TITLE, "blocks": legacy_blocks}
    )

    result = harness.dispatch(command)

    assert result.status == "applied"
    stored = _rows(db_path, "artifacts")
    assert len(stored) == 1
    assert json.loads(stored[0]["raw"]) == legacy_blocks
    # The other entry (execute_artifact) would have rewritten these blocks.
    assert normalize_artifact_arguments(command.payload)["blocks"] != legacy_blocks


# ---------------------------------------------------------------------------
# The per-handler shape checks #503 deleted, refused by the schema instead
# ---------------------------------------------------------------------------

#: One row per check #503 removed from a handler: the tool, an input that
#: handler used to refuse on its own, and the schema constraint that refuses it
#: now. ``rule`` is set only by the gate (``tools/spec.py``); a handler-side
#: refusal carries ``reason`` and ``argument`` and never a ``rule``, so asserting
#: it here is what proves the deleted branch is not reached instead of merely
#: unused.
DELETED_HANDLER_CHECKS = (
    # ``notes._reject_goal_ids`` (§7.2): the key is not declared at all.
    pytest.param(
        NOTE_CREATE,
        {"title": TITLE, "body": "正文", "goalIds": ["goal-1"]},
        "goalIds",
        "additionalProperties",
        id="create-non-empty-goal-ids",
    ),
    pytest.param(
        NOTE_CREATE,
        {"title": TITLE, "body": "正文", "goalIds": []},
        "goalIds",
        "additionalProperties",
        id="create-empty-goal-ids",
    ),
    pytest.param(
        NOTE_CREATE,
        {"title": TITLE, "body": "正文", "goalIds": "goal-1"},
        "goalIds",
        "additionalProperties",
        id="create-goal-ids-not-an-array",
    ),
    # ``notes._note_patch_plan``: the ``patch`` whitelist and its value types.
    pytest.param(
        NOTE_PATCH,
        {"noteId": "note-a", "expectedRevision": 1, "patch": {"folderId": "f-1"}},
        "patch.folderId",
        "additionalProperties",
        id="patch-unknown-key",
    ),
    pytest.param(
        NOTE_PATCH,
        {"noteId": "note-a", "expectedRevision": 1, "patch": "title"},
        "patch",
        "type",
        id="patch-not-an-object",
    ),
    pytest.param(
        NOTE_PATCH,
        {"noteId": "note-a", "expectedRevision": 1, "patch": {"title": 7}},
        "patch.title",
        "type",
        id="patch-title-not-a-string",
    ),
    # ``notes._note_patch_plan``: ``expectedRevision`` is a positive integer.
    pytest.param(
        NOTE_PATCH,
        {"noteId": "note-a", "expectedRevision": 0, "patch": {"title": "t"}},
        "expectedRevision",
        "minimum",
        id="patch-revision-zero",
    ),
    pytest.param(
        NOTE_PATCH,
        {"noteId": "note-a", "expectedRevision": "1", "patch": {"title": "t"}},
        "expectedRevision",
        "type",
        id="patch-revision-not-an-integer",
    ),
    # ``activity.optional_positive_int``: ``durationMinutes`` >= 1.
    pytest.param(
        ACTIVITY_TOOL,
        {**ACTIVITY_PAYLOAD, "durationMinutes": 0},
        "durationMinutes",
        "minimum",
        id="activity-duration-zero",
    ),
    pytest.param(
        ACTIVITY_TOOL,
        {**ACTIVITY_PAYLOAD, "durationMinutes": True},
        "durationMinutes",
        "type",
        id="activity-duration-boolean",
    ),
    pytest.param(
        ACTIVITY_TOOL,
        {**ACTIVITY_PAYLOAD, "durationMinutes": "45"},
        "durationMinutes",
        "type",
        id="activity-duration-not-an-integer",
    ),
    # ``artifacts._artifact_blocks`` / ``kind`` / ``_artifact_sources`` /
    # ``ephemeral``: every one of these is a declared constraint.
    pytest.param(
        ARTIFACT_TOOL,
        {"title": TITLE, "blocks": "not-an-array"},
        "blocks",
        "type",
        id="artifact-blocks-not-an-array",
    ),
    pytest.param(
        ARTIFACT_TOOL,
        {"title": TITLE, "blocks": ["not-an-object"]},
        "blocks[0]",
        "type",
        id="artifact-blocks-item-not-an-object",
    ),
    pytest.param(
        ARTIFACT_TOOL,
        {"title": TITLE, "blocks": BLOCKS, "kind": "chat"},
        "kind",
        "enum",
        id="artifact-kind-not-in-the-enum",
    ),
    pytest.param(
        ARTIFACT_TOOL,
        {"title": TITLE, "blocks": BLOCKS, "kind": 3},
        "kind",
        "type",
        id="artifact-kind-not-a-string",
    ),
    pytest.param(
        ARTIFACT_TOOL,
        {"title": TITLE, "blocks": BLOCKS, "sources": "doc-1"},
        "sources",
        "type",
        id="artifact-sources-not-an-array",
    ),
    pytest.param(
        ARTIFACT_TOOL,
        {"title": TITLE, "blocks": BLOCKS, "ephemeral": "yes"},
        "ephemeral",
        "type",
        id="artifact-ephemeral-not-a-boolean",
    ),
    # ``reads.optional_positive_int``: ``topK`` is a positive integer in range.
    pytest.param(
        SEARCH_TOOL, {"query": "binary", "topK": 0}, "topK", "minimum",
        id="search-top-k-zero",
    ),
    pytest.param(
        SEARCH_TOOL, {"query": "binary", "topK": "5"}, "topK", "type",
        id="search-top-k-not-an-integer",
    ),
)


@pytest.mark.parametrize(
    ("tool", "payload", "argument", "rule"), DELETED_HANDLER_CHECKS
)
def test_the_schema_refuses_what_the_deleted_handler_check_used_to(
    db_path: Path, tool: str, payload: dict, argument: str, rule: str
) -> None:
    """The execution edge refuses each input exactly once (#503).

    Before #503 every row here was refused twice: once by the schema gate at the
    execution edge (§484) and once by a hand-written copy inside the handler. The
    copy could not be reached from any entry, so it was deleted and the schema
    is the only statement of the rule. The refusal is unchanged in what matters
    to a caller — ``MODEL_CAPABILITY_UNSUPPORTED`` with
    ``reason=invalid_arguments``, the field at fault and nothing written.
    """

    harness = Harness(db_path, tool=tool)

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.command(key="deleted-check", payload=payload))

    detail = _refusal(excinfo)
    assert (detail["argument"], detail["rule"]) == (argument, rule)
    # Nothing was written, nothing is replayable and no grant was spent.
    assert _rows(db_path, "artifacts") == []
    assert _rows(db_path, "notes") == []
    assert _rows(db_path, "learning_activities") == []
    assert _rows(db_path, "external_learning_records") == []
    assert harness.receipt("deleted-check") is None
