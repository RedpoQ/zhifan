"""``note.create`` / ``note.patch`` / ``activity.record_external`` (contracts §7).

What these tests protect:

* a wired tool returns the *stored* id and revision — never a "done" without one
  (§7.1 rule 3), and the row is readable through the owning domain service;
* the arguments the tool layer must not swallow are refused instead of dropped:
  a ``goalIds`` key (§7.2) and any ``patch`` key other than ``title`` / ``body``
  (§7.3). Since #503 the refusal is the declared ``input_schema`` at the execution
  edge and nowhere else; no handler keeps a second copy of those rules;
* the idempotency key has exactly one source — ``command.idempotency_key`` — and
  it reaches the domain as ``idempotency_key`` / ``dedupe_key`` (§7.1 rule 2);
* a domain refusal travels untouched: ``note.patch`` on a stale revision raises
  the domain's ``REVISION_CONFLICT``, the tool layer neither rewrites nor
  swallows it (§7.3);
* ``note.link`` stays unavailable (§7.4): links are derived from the body by one
  writer, so this batch must not add a second one;
* no new event is announced (§7.1 rule 4) and no new error code is invented
  (§7.1 rule 5).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.services import activity_service, note_service
from app.services.agent.action_dispatcher import WriteCommand, fingerprint_of
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.run_events import read_page
from app.services.agent.runtime_adapter import EventType
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolNotAllowed,
    build_default_catalog,
)
from app.storage import init_database
from tests.agent_support import default_profile, make_services

NOTE_CREATE = "note.create"
NOTE_PATCH = "note.patch"
NOTE_LINK = "note.link"
EXTERNAL = "activity.record_external"

TITLE = "二分查找的边界条件"
BODY = "记住：循环不变量是 `[lo, hi)`。"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


def _table(db_path: Path, sql: str) -> list[dict]:
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(sql)]


def _notes(db_path: Path) -> list[dict]:
    return _table(db_path, "SELECT * FROM notes")


def _external_records(db_path: Path) -> list[dict]:
    return _table(db_path, "SELECT * FROM external_learning_records")


class Harness:
    """A running run plus the real composition, against a real database file."""

    def __init__(
        self,
        db_path: Path,
        *,
        catalog: ToolCatalog | None = None,
        tool: str = NOTE_CREATE,
    ) -> None:
        self.db_path = db_path
        self.tool = tool
        self.services, self.store, self.clock = make_services(
            db_path=db_path, catalog=catalog
        )
        self.runs = self.services.runs
        self.dispatcher = self.services.dispatcher
        runtime = FakeRuntime(mode="hang")
        record = self.runs.create_run(
            conversation_id="conv-note",
            user_input="记一条笔记",
            runtime_kind=runtime.kind,
            config=default_profile().snapshot(),
            selected_tools=self.services.catalog.names(),
        )
        self.runs.start_run(record.id, adapter=runtime)
        self.run_id = record.id

    def command(
        self,
        *,
        tool: str | None = None,
        key: str = "idem-1",
        command_id: str = "cmd-1",
        payload: dict | None = None,
    ) -> WriteCommand:
        name = tool or self.tool
        if payload is None:
            payload = (
                {"title": TITLE, "body": BODY}
                if name == NOTE_CREATE
                else {"verbatim": "读了 45 分钟《算法导论》", "occurredAt": "2026-11-04"}
            )
        return WriteCommand(
            command_id=command_id, idempotency_key=key, payload=payload
        )

    def grant(self, command: WriteCommand, *, tool: str | None = None) -> str:
        name = tool or self.tool
        grant = self.services.authorizations.issue(
            run_id=self.run_id,
            action_category=name,
            scope={
                "runId": self.run_id,
                "tool": name,
                "fingerprint": fingerprint_of(name, command),
            },
        )
        return grant.ref

    def granted(
        self, command: WriteCommand, *, tool: str | None = None
    ) -> WriteCommand:
        return WriteCommand(
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            payload=command.payload,
            target=command.target,
            authorization_ref=self.grant(command, tool=tool),
        )

    def dispatch(
        self, command: WriteCommand, *, tool: str | None = None
    ):
        name = tool or self.tool
        return self.dispatcher.dispatch(
            run_id=self.run_id, tool_name=name, command=command
        )

    def events(self, *, event_type: str | None = None) -> list:
        page = read_page(self.store, self.run_id)
        return [
            event
            for event in page.events
            if event_type is None or event.type == event_type
        ]


# ---------------------------------------------------------------------------
# note.create (§7.2)
# ---------------------------------------------------------------------------


def test_create_returns_the_stored_id_and_revision(db_path: Path) -> None:
    harness = Harness(db_path)

    result = harness.dispatch(harness.granted(harness.command()))

    assert result.status == "applied"
    assert len(result.resource_ids) == 1
    note_id = result.resource_ids[0]
    assert note_id.startswith("note-")
    assert dict(result.revisions) == {note_id: 1}

    stored = note_service.get_note(note_id, db_path=db_path)
    assert stored["title"] == TITLE
    assert stored["bodyMarkdown"] == BODY
    assert stored["revision"] == 1
    assert stored["goalIds"] == []
    assert [row["id"] for row in _notes(db_path)] == [note_id]


def test_create_schema_does_not_advertise_goal_ids() -> None:
    """The schema must not offer a knob the handler refuses (audit #143 §2.4-1).

    A property the model can see and cannot use is worse than a missing one: the
    model fills it, gets refused, and reads the refusal as "creating notes does
    not work". §7.2 says ``create_note`` has no goal-link parameter, so the
    declaration now says the same thing and names the step that does work.
    """

    spec = build_default_catalog().require(NOTE_CREATE)

    properties = spec.input_schema["properties"]
    assert isinstance(properties, dict)
    assert "goalIds" not in properties
    assert "goal" in spec.description.lower()


def test_create_still_refuses_goal_ids_from_an_old_prompt(db_path: Path) -> None:
    """The schema lost the property; an older caller is still refused.

    A refusal is still the only honest answer (creating the note without the
    link would let the caller believe it exists). Since #484 the refusal comes
    from the schema gate on the execution edge, so this entry answers exactly
    what the MCP entry has answered since #479 - ``additionalProperties``. #503
    deleted the handler's ``_reject_goal_ids`` guard because that gate had made
    it unreachable from every edge; the rule is now stated once, in the schema.
    The step that does work is still in the tool description the model is shown,
    which is why the guidance does not depend on this message alone.
    """

    harness = Harness(db_path)
    command = harness.command(
        payload={"title": TITLE, "body": BODY, "goalIds": ["goal-1"]}
    )

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.granted(command))

    assert excinfo.value.code == "MODEL_CAPABILITY_UNSUPPORTED"
    assert excinfo.value.detail["reason"] == "invalid_arguments"
    assert excinfo.value.detail["field"] == "goalIds"
    assert excinfo.value.detail["rule"] == "additionalProperties"
    # Refused, not "created without the link": nothing was written.
    assert _notes(db_path) == []


def test_create_refuses_goal_ids_even_when_empty(db_path: Path) -> None:
    """An empty list is refused too: the schema refuses the *key*.

    The handler guard tolerated ``[]`` (only a non-empty list was a lie), so this
    entry used to accept it while the MCP entry already refused it. One schema
    cannot mean two things, so the gate wins: the same input now gets the same
    answer on both entries (#484).
    """

    harness = Harness(db_path)
    command = harness.command(payload={"title": TITLE, "body": BODY, "goalIds": []})

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.granted(command))

    assert excinfo.value.detail["reason"] == "invalid_arguments"
    assert excinfo.value.detail["field"] == "goalIds"
    assert excinfo.value.detail["rule"] == "additionalProperties"
    assert _notes(db_path) == []


def test_create_accepts_an_empty_body(db_path: Path) -> None:
    """A title-only note is allowed: that rule belongs to the note service."""

    harness = Harness(db_path)
    command = harness.command(payload={"title": TITLE, "body": ""})

    result = harness.dispatch(harness.granted(command))

    note_id = result.resource_ids[0]
    assert note_service.get_note(note_id, db_path=db_path)["bodyMarkdown"] == ""


# ---------------------------------------------------------------------------
# note.patch (§7.3)
# ---------------------------------------------------------------------------


def _create_note(harness: Harness, db_path: Path) -> str:
    harness.tool = NOTE_CREATE
    result = harness.dispatch(harness.granted(harness.command()))
    return result.resource_ids[0]


def test_patch_appends_a_revision_and_reports_the_new_number(
    db_path: Path,
) -> None:
    harness = Harness(db_path)
    note_id = _create_note(harness, db_path)

    harness.tool = NOTE_PATCH
    command = harness.command(
        key="idem-2",
        command_id="cmd-2",
        payload={
            "noteId": note_id,
            "expectedRevision": 1,
            "patch": {"body": "循环不变量改成 `(lo, hi]`。"},
        },
    )
    result = harness.dispatch(harness.granted(command, tool=NOTE_PATCH))

    assert result.status == "applied"
    assert result.resource_ids == (note_id,)
    assert dict(result.revisions) == {note_id: 2}

    stored = note_service.get_note(note_id, db_path=db_path)
    assert stored["revision"] == 2
    assert stored["bodyMarkdown"] == "循环不变量改成 `(lo, hi]`。"
    # A patch that omits the title keeps the previous one.
    assert stored["title"] == TITLE


def test_patch_refuses_an_unknown_key_and_leaves_the_revision(
    db_path: Path,
) -> None:
    harness = Harness(db_path)
    note_id = _create_note(harness, db_path)

    harness.tool = NOTE_PATCH
    command = harness.command(
        key="idem-2",
        command_id="cmd-2",
        payload={
            "noteId": note_id,
            "expectedRevision": 1,
            "patch": {"title": "改个名", "folderId": "folder-1", "revision": 7},
        },
    )

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.granted(command, tool=NOTE_PATCH))

    assert excinfo.value.detail["reason"] == "invalid_arguments"
    # The schema declares the whitelist (#479), so the gate names the key it
    # refuses. The handler's own whitelist check -- which listed every unknown
    # key at once -- was deleted in #503: the gate had made it unreachable.
    assert excinfo.value.detail["field"] == "patch.folderId"
    assert excinfo.value.detail["rule"] == "additionalProperties"
    assert "folderId" in str(excinfo.value)

    stored = note_service.get_note(note_id, db_path=db_path)
    assert stored["revision"] == 1
    assert stored["title"] == TITLE


def test_patch_propagates_the_domain_revision_conflict(db_path: Path) -> None:
    harness = Harness(db_path)
    note_id = _create_note(harness, db_path)

    harness.tool = NOTE_PATCH
    applied = harness.command(
        key="idem-2",
        command_id="cmd-2",
        payload={"noteId": note_id, "expectedRevision": 1, "patch": {"title": "一"}},
    )
    harness.dispatch(harness.granted(applied, tool=NOTE_PATCH))
    stale = harness.command(
        key="idem-3",
        command_id="cmd-3",
        payload={"noteId": note_id, "expectedRevision": 1, "patch": {"title": "二"}},
    )

    with pytest.raises(note_service.NoteError) as excinfo:
        harness.dispatch(harness.granted(stale, tool=NOTE_PATCH))

    # Untouched domain code, not a tool-layer rewrite.
    assert excinfo.value.code == "REVISION_CONFLICT"
    assert excinfo.value.status == 409
    assert note_service.get_note(note_id, db_path=db_path)["revision"] == 2


def test_patch_only_accepts_the_declared_keys() -> None:
    # The whitelist has exactly one owner: the declared ``patch`` schema. A second
    # copy in Python would be a rule nothing enforces and everything can drift
    # from, so #503 removed the handler's and this pins the remaining one.
    spec = build_default_catalog().require(NOTE_PATCH)
    properties = spec.input_schema["properties"]
    assert isinstance(properties, dict)
    patch = properties["patch"]
    assert isinstance(patch, dict)
    assert patch["additionalProperties"] is False
    assert sorted(patch["properties"]) == ["body", "title"]


# ---------------------------------------------------------------------------
# activity.record_external (§7.5)
# ---------------------------------------------------------------------------


def test_record_external_stores_the_words_and_the_parsed_duration(
    db_path: Path,
) -> None:
    harness = Harness(db_path, tool=EXTERNAL)
    command = harness.command(
        payload={
            "verbatim": "早上读了 45 分钟《算法导论》第 3 章",
            "occurredAt": "2026-11-04",
            "durationMinutes": 45,
        }
    )

    result = harness.dispatch(harness.granted(command))

    assert result.status == "applied"
    activity_id, record_id = result.resource_ids
    rows = _external_records(db_path)
    assert [row["id"] for row in rows] == [record_id]
    assert rows[0]["activity_id"] == activity_id
    # The learner's own words are stored verbatim (§7.5).
    assert rows[0]["raw_text"] == "早上读了 45 分钟《算法导论》第 3 章"
    # The number goes into ``parsed``, not into the text.
    assert json.loads(rows[0]["parsed_json"]) == {"durationMinutes": 45}
    assert rows[0]["occurred_on"] == "2026-11-04"
    assert rows[0]["dedupe_key"] == "idem-1"
    activity = activity_service.get_activity(activity_id, db_path=db_path)
    assert activity["activityKind"] == "external"
    assert activity["status"] == "completed"
    assert activity["resources"] == []
    assert activity["goalIds"] == []
    assert _table(db_path, "SELECT * FROM learning_observations") == []
    assert _table(
        db_path, "SELECT * FROM learning_activities WHERE activity_kind = 'teaching'"
    ) == []
    # An activity has no revision counter, so none is reported.
    assert dict(result.revisions) == {}


def test_record_external_payload_is_the_domain_projection(db_path: Path) -> None:
    """The tool reports what the domain stored, including its own labels."""

    harness = Harness(db_path, tool=EXTERNAL)
    command = harness.command()
    handler = harness.services.catalog.require(EXTERNAL).handler
    assert handler is not None

    result = handler(
        ToolContext(db_path=db_path, idempotency_key=command.idempotency_key),
        dict(command.payload),
    )

    record = result.payload["record"]
    assert record["rawText"] == "读了 45 分钟《算法导论》"
    # No ``durationMinutes`` in this call, so nothing is invented for ``parsed``.
    assert record["parsed"] == {}
    assert record["occurredOn"] == "2026-11-04"
    # The domain owns the "unverified user report" labels, not this layer (§7.5).
    assert record["sourceType"] == "user_report"
    assert record["verification"] == "not_verified"
    assert record["dedupeKey"] == command.idempotency_key
    assert result.resource_ids == (result.payload["activity"]["id"], record["id"])


def test_record_external_replay_on_the_same_key_writes_nothing_new(
    db_path: Path,
) -> None:
    harness = Harness(db_path, tool=EXTERNAL)
    command = harness.command(key="idem-ext-1")

    first = harness.dispatch(harness.granted(command))
    # A retry needs no grant and must not reach the domain at all.
    replay = harness.dispatch(harness.command(key="idem-ext-1"))

    assert replay.status == "already_applied"
    assert replay.resource_ids == first.resource_ids
    assert replay.action_id == first.action_id
    assert len(_external_records(db_path)) == 1


def test_record_external_dedupe_key_is_the_command_key(db_path: Path) -> None:
    """A second dispatch in another run still dedupes in the domain (§7.1)."""

    harness = Harness(db_path, tool=EXTERNAL)
    handler = harness.services.catalog.require(EXTERNAL).handler
    assert handler is not None
    payload = {
        "verbatim": "看了 30 分钟视频课",
        "occurredAt": "2026-11-04",
        "durationMinutes": 30,
    }
    context = ToolContext(db_path=db_path, idempotency_key="idem-ext-7")

    first = handler(context, payload)
    second = handler(context, payload)

    assert second.payload["status"] == "already_applied"
    assert second.resource_ids == first.resource_ids
    assert len(_external_records(db_path)) == 1
    assert first.payload["record"]["parsed"] == {"durationMinutes": 30}


@pytest.mark.parametrize(
    "occurred_at", ["2026/11/04", "2026-11-04T09:00:00", "昨天", "2026-11-4"]
)
def test_record_external_refuses_a_non_calendar_day(
    db_path: Path, occurred_at: str
) -> None:
    harness = Harness(db_path, tool=EXTERNAL)
    command = harness.command(
        payload={"verbatim": "读了 45 分钟", "occurredAt": occurred_at}
    )

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.granted(command))

    detail = excinfo.value.detail
    assert detail["reason"] == "invalid_arguments"
    assert detail["field"] == "occurredAt"
    assert detail["fix"].strip()
    assert "rule" not in detail
    assert _external_records(db_path) == []


# ---------------------------------------------------------------------------
# The declaration the model sees, and the tool that must stay off (§7.4)
# ---------------------------------------------------------------------------


def test_the_three_wired_tools_declare_no_remaining_gap() -> None:
    catalog = build_default_catalog()

    for name in (NOTE_CREATE, NOTE_PATCH, EXTERNAL):
        spec = catalog.get(name)
        assert spec is not None, name
        assert spec.available is True
        assert spec.depends_on is None
        assert spec.unavailable_reason is None
        view = spec.public_view()
        assert view["available"] is True
        assert view["dependsOn"] is None

    # Read-only paths cannot perform these writes.
    assert catalog.get(NOTE_CREATE).risk.value == "write"
    assert catalog.get(EXTERNAL).risk.value == "write"
    assert catalog.get(NOTE_PATCH).risk.value == "propose"


def test_note_link_stays_unavailable() -> None:
    catalog = build_default_catalog()
    spec = catalog.get(NOTE_LINK)
    assert spec is not None

    assert spec.available is False
    assert spec.depends_on == "W4-04"
    assert spec.unavailable_reason
    with pytest.raises(ToolNotAllowed) as excinfo:
        catalog.require(NOTE_LINK)
    assert excinfo.value.detail["reason"] == "dependency_not_ready"

    # The handler refuses instead of writing a second time what the body owns.
    assert spec.handler is not None
    with pytest.raises(ToolNotAllowed):
        spec.handler(
            ToolContext(db_path="unused", idempotency_key="idem-1"),
            {"fromNoteId": "note-a", "toNoteId": "note-b"},
        )


@pytest.mark.parametrize(
    ("tool", "payload"),
    [
        (NOTE_CREATE, {"title": TITLE, "body": BODY}),
        (
            NOTE_PATCH,
            {"noteId": "note-a", "expectedRevision": 1, "patch": {"title": "t"}},
        ),
        (EXTERNAL, {"verbatim": "读了 45 分钟", "occurredAt": "2026-11-04"}),
    ],
)
def test_a_write_without_a_dispatch_key_is_refused(
    db_path: Path, tool: str, payload: dict
) -> None:
    """No key, no write — and never a locally minted one (§7.1 rule 2)."""

    catalog = build_default_catalog()
    handler = catalog.get(tool).handler
    assert handler is not None

    with pytest.raises(ToolNotAllowed) as excinfo:
        handler(ToolContext(db_path=db_path), payload)

    assert excinfo.value.detail == {"reason": "dependency_not_ready", "tool": tool}
    assert _notes(db_path) == []
    assert _external_records(db_path) == []


def test_no_event_is_announced_by_this_batch(db_path: Path) -> None:
    harness = Harness(db_path, tool=NOTE_CREATE)

    harness.dispatch(harness.granted(harness.command()))

    # §7.1 rule 4: ``tool_result`` is enough; nothing here needs a new event.
    types = {str(event.type) for event in harness.events()}
    assert EventType.ARTIFACT_READY not in types
