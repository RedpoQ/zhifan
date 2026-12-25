"""``artifact.create``: the one wired write, and the event it announces.

Contracts §6.4 / §6.5. What these tests protect:

* the write returns the *stored* id and revision, never a "done" without an id;
* the row says what the model said: ``document`` is ``blocks`` unchanged, ``raw``
  is that array as JSON text, and the envelope versions are the constants this
  slice writes — the backend does not decompose the tree (§6.4);
* ``artifact_ready`` is appended exactly once, only on a real creation: a replay
  (``already_applied``) must not announce the same artifact twice;
* the handler knows which run it writes for, while every other tool keeps the
  context it had (``run_id`` is opt-in on ``ToolContext``);
* refusals reuse the frozen error codes and store nothing.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest

from app.services import artifact_service
from app.services.agent.action_dispatcher import WriteCommand, fingerprint_of
from app.services.agent.learning_context import MaterialContext
from app.services.agent.policy_snapshot import (
    NATIVE_RUNTIME_KIND,
    create_tool_policy_snapshot,
)
from app.services.agent.authorization import AuthorizationError
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.run_events import read_page
from app.services.agent.runtime_adapter import EventType
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolGroup,
    ToolNotAllowed,
    ToolResult,
    ToolRisk,
    ToolSpec,
    build_default_catalog,
)
from app.services.agent.tools.artifacts import (
    ARTIFACT_CATALOG_VERSION,
    ARTIFACT_SCHEMA_VERSION,
)
from app.storage import init_database
from app.services.agent_store_sqlite import build_store
from tests.agent_support import default_profile, make_services

ARTIFACT_TOOL = "artifact.create"
ARTIFACT_ID = re.compile(r"^art_[0-9a-f]{32}$")
TITLE = "教我二分查找"

#: A valid catalog v2 component tree; it must round-trip exactly.
BLOCKS = [
    {"id": "intro", "component": "markdown", "props": {"text": "先看正文"}},
    {"id": "split", "component": "steps", "props": {"steps": ["第一步"]}},
]

READY_KEYS = {"artifactId", "kind", "rendererKind", "title", "revision"}


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


def _stored_rows(db_path: Path) -> list[dict]:
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute("SELECT * FROM artifacts")]


class Harness:
    """A running run plus the real composition, against a real database file.

    ``store`` defaults to the in-memory one, which is what the existing cases
    need. A case that exercises a handler inserting through the dispatch
    transaction passes ``build_store(db_path)`` instead: a memory store's
    transaction has no connection to hand a domain service.
    """

    def __init__(
        self,
        db_path: Path,
        *,
        catalog: ToolCatalog | None = None,
        tool: str = ARTIFACT_TOOL,
        store=None,
    ) -> None:
        self.db_path = db_path
        self.tool = tool
        self.services, self.store, self.clock = make_services(
            db_path=db_path, catalog=catalog, store=store
        )
        self.runs = self.services.runs
        self.dispatcher = self.services.dispatcher
        runtime = FakeRuntime(mode="hang")
        conversation_id = "conv-artifact"
        if store is not None:
            from app.services.agent.conversation_service import ConversationService

            conversation_id = str(ConversationService(self.store).create(title=TITLE).id)
        record = self.runs.create_run(
            conversation_id=conversation_id,
            user_input=TITLE,
            runtime_kind=runtime.kind,
            config=default_profile().snapshot(),
            selected_tools=(self.tool,),
        )
        self.runs.start_run(record.id, adapter=runtime)
        self.run_id = record.id

    def command(
        self, *, key: str = "idem-1", payload: dict | None = None
    ) -> WriteCommand:
        return WriteCommand(
            command_id="cmd-1",
            idempotency_key=key,
            payload={"title": TITLE, "blocks": BLOCKS} if payload is None else payload,
        )

    def grant(self, command: WriteCommand) -> str:
        grant = self.services.authorizations.issue(
            run_id=self.run_id,
            action_category=self.tool,
            scope={
                "runId": self.run_id,
                "tool": self.tool,
                "fingerprint": fingerprint_of(self.tool, command),
            },
        )
        return grant.ref

    def granted(self, command: WriteCommand) -> WriteCommand:
        return WriteCommand(
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            payload=command.payload,
            target=command.target,
            authorization_ref=self.grant(command),
        )

    def dispatch(self, command: WriteCommand, policy=None):
        return self.dispatcher.dispatch(
            run_id=self.run_id, tool_name=self.tool, command=command, policy=policy
        )

    def events(self, *, event_type: str | None = None) -> list:
        page = read_page(self.store, self.run_id)
        return [
            event
            for event in page.events
            if event_type is None or event.type == event_type
        ]


# ---------------------------------------------------------------------------
# The write itself
# ---------------------------------------------------------------------------


def test_create_returns_the_stored_id_and_revision(db_path: Path) -> None:
    harness = Harness(db_path)

    result = harness.dispatch(harness.granted(harness.command()))

    assert result.status == "applied"
    assert len(result.resource_ids) == 1
    artifact_id = result.resource_ids[0]
    assert ARTIFACT_ID.fullmatch(artifact_id), artifact_id
    assert dict(result.revisions) == {artifact_id: 1}

    view = artifact_service.get_artifact(artifact_id, db_path=db_path)
    assert view["document"] == BLOCKS
    assert view["raw"] == json.dumps(BLOCKS, ensure_ascii=False)
    assert view["kind"] == "openui"
    assert view["rendererKind"] == "openui"
    assert view["schemaVersion"] == ARTIFACT_SCHEMA_VERSION == 1
    assert view["catalogVersion"] == ARTIFACT_CATALOG_VERSION == 2
    assert view["sources"] == []
    assert view["ephemeral"] is False
    assert view["revision"] == 1
    # The row records the run that produced it (§6.1), which is only possible
    # because the dispatcher hands the handler a context carrying the run id.
    assert view["runId"] == harness.run_id
    assert [row["run_id"] for row in _stored_rows(db_path)] == [harness.run_id]


def test_optional_arguments_are_honoured(db_path: Path) -> None:
    harness = Harness(db_path)
    sources = [{"kind": "document", "id": "doc-1", "contentRevisionId": "rev-1"}]
    command = harness.command(
        payload={
            "title": TITLE,
            "blocks": BLOCKS,
            "kind": "lesson",
            "sources": sources,
            "ephemeral": True,
        }
    )

    result = harness.dispatch(harness.granted(command))

    view = artifact_service.get_artifact(result.resource_ids[0], db_path=db_path)
    assert view["kind"] == "lesson"
    assert view["rendererKind"] == "lesson"
    # The model's ``sources`` argument is never echoed back as provenance: this
    # run was approved no material, so there is no identity to record either
    # (#519, #531).
    assert view["sources"] == []
    assert view["ephemeral"] is True
    assert view["document"] == BLOCKS


# ---------------------------------------------------------------------------
# Sources (#519, #531): identity only - a card records no passage
# ---------------------------------------------------------------------------

DOC_ID = "doc-artifact-sources"
REVISION = "rev-artifact-sources"
UNIT_ID = "doc-artifact-sources-rev-artifact-sources-lu-0001"
CHUNK_ID = "chunk-artifact-sources"
THREAD_ID = "thread-artifact-sources"
CHUNK_BODY = "分层架构的价值不在分了几层，而在于依赖方向只能从外层指向内层。"
#: A real sentence of the approved chunk. Whether a card shows it, and in which
#: prop, is exactly what the backend may not decide (#531).
SHOWN = "依赖方向只能从外层指向内层"
CLAIM = {"chunkId": CHUNK_ID, "page": 1, "excerpt": SHOWN}

LEARNING_UNIT_SOURCE = {
    "kind": "learning_unit",
    "id": UNIT_ID,
    "documentId": DOC_ID,
    "contentRevisionId": REVISION,
}


def _seed_material(db_path: Path) -> None:
    timestamp = "2026-12-06T00:00:00+00:00"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (DOC_ID, "分层架构", "layers.md", "/tmp/layers.md", timestamp, timestamp, REVISION),
        )
        connection.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,'[]','[]',?,?, 'active',?,?)",
            (UNIT_ID, DOC_ID, "分层架构与依赖方向", "摘要",
             json.dumps([{"chunkId": CHUNK_ID}], ensure_ascii=False), REVISION,
             timestamp, timestamp),
        )
        connection.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?,?,1,1,?,?,10,?)",
            (CHUNK_ID, DOC_ID, "分层架构与依赖方向", CHUNK_BODY, timestamp),
        )


def _material_policy(harness: Harness, *, thread: bool = False):
    return create_tool_policy_snapshot(
        harness.services.catalog,
        selected_tools=(ARTIFACT_TOOL,),
        source="test",
        runtime_kind=NATIVE_RUNTIME_KIND,
        authorized_material=MaterialContext(
            document_id=DOC_ID,
            learning_unit_id=UNIT_ID,
            content_revision_id=REVISION,
            document_title="分层架构",
            unit_title="分层架构与依赖方向",
            excerpt=CHUNK_BODY,
            char_count=len(CHUNK_BODY),
            truncated=False,
            unit_status="RESOLVED",
        ),
        authorized_thread_id=THREAD_ID if thread else None,
        authorized_thread_revision=3 if thread else None,
    )


#: Blocks whose props each put the same real sentence somewhere. Every one of
#: them used to be "the card's text" under some prop-name rule: the envelope
#: ``id``, ``bindSliderId``, ``diagram.edges[].from``, and plain displayed text.
#: A card stores no passage for any of them (#531).
CARD_SHAPES = {
    "envelope_id": [
        {"id": SHOWN, "component": "markdown", "props": {"text": "先看正文"}},
    ],
    "bind_slider_id": [
        {
            "id": "param",
            "component": "slider",
            "props": {"label": "层数", "min": 1, "max": 5, "step": 1},
        },
        {
            "id": SHOWN,
            "component": "slider",
            "props": {"label": SHOWN, "min": 1, "max": 5, "step": 1},
        },
        {
            "id": "trace",
            "component": "codeTrace",
            "props": {
                "title": "代码轨迹",
                "code": "for layer in layers: pass",
                "steps": [{"line": 1, "note": "遍历"}],
                "bindSliderId": SHOWN,
            },
        },
    ],
    "diagram_edge_from": [
        {
            "id": "map",
            "component": "diagram",
            "props": {
                "title": "分层结构",
                "layout": "flow",
                "nodes": [{"id": SHOWN, "label": "内层"}, {"id": "n2", "label": "外层"}],
                "edges": [{"from": SHOWN, "to": "n2", "label": "依赖"}],
            },
        }
    ],
    "displayed_prop": [
        {"id": "intro", "component": "markdown", "props": {"text": f"原文：{SHOWN}。"}},
    ],
}


@pytest.mark.parametrize("shape", sorted(CARD_SHAPES))
def test_a_card_records_no_chunk_passage_whatever_its_props_say(
    db_path: Path, shape: str
) -> None:
    """(d) The material sentence is in the card, and still not a citation.

    A chunk citation a card cannot prove it shows is a false citation the reader
    finds by looking. Which props are drawn is owned by the frontend catalog, so
    the card path records the identity it was made in and no passage at all
    (#531) - including for plain displayed text, which no prop-name rule could
    have settled either.
    """
    _seed_material(db_path)
    harness = Harness(db_path)
    command = harness.command(payload={
        "title": TITLE,
        "blocks": CARD_SHAPES[shape],
        "sources": [CLAIM],
    })

    result = harness.dispatch(command, policy=_material_policy(harness))

    assert result.status == "applied"
    view = artifact_service.get_artifact(result.resource_ids[0], db_path=db_path)
    assert view["sources"] == [LEARNING_UNIT_SOURCE]
    assert [ref["kind"] for ref in view["sources"]] == ["learning_unit"]


def test_a_card_in_a_thread_records_the_thread_and_the_chapter_it_was_made_in(
    db_path: Path,
) -> None:
    """The write entry hands the handler the run's authorized thread and material.

    The dispatcher now fills ``authorized_thread_id`` / revision for the
    transactional write entry too, so the stored identity is the thread followed
    by the chapter at its content revision.
    """
    _seed_material(db_path)
    harness = Harness(db_path)
    command = harness.command(payload={
        "title": TITLE,
        "blocks": CARD_SHAPES["displayed_prop"],
        "sources": [CLAIM],
    })

    result = harness.dispatch(command, policy=_material_policy(harness, thread=True))

    view = artifact_service.get_artifact(result.resource_ids[0], db_path=db_path)
    assert view["sources"] == [
        {"kind": "study_thread", "id": THREAD_ID},
        LEARNING_UNIT_SOURCE,
    ]


def test_a_card_without_material_records_no_source(db_path: Path) -> None:
    """No approved chapter is no identity to point at, claims or not."""
    harness = Harness(db_path)
    command = harness.command(payload={
        "title": TITLE,
        "blocks": CARD_SHAPES["displayed_prop"],
        "sources": [CLAIM],
    })

    result = harness.dispatch(command, policy=_material_policy_threadless(harness))

    view = artifact_service.get_artifact(result.resource_ids[0], db_path=db_path)
    assert view["sources"] == []


def test_a_practice_question_without_material_is_bound_to_no_unit(db_path: Path) -> None:
    """#742: a material-free run can still be given something to practise.

    The coach could not hand out a single question without imported material,
    which left the material-free path (#724) half-built: the pack existed, the
    coach could not write one. A question bound to no unit is the honest shape --
    it is the same ``learning_unit_id IS NULL`` row an objective-backed pack item
    writes (migration 0285), not a pointer to a document nobody imported.
    """
    harness = Harness(db_path, store=build_store(db_path))
    stem = "导数在一点的几何意义是什么？"
    command = harness.command(payload={
        "title": "当场练一题",
        "blocks": [
            {"component": "markdown", "props": {"text": "先做这一题"}},
            {"component": "choice", "props": {"hint": "选一个"}},
        ],
        "practiceQuestion": {
            "type": "single_choice",
            "stem": stem,
            "options": [
                {"key": "A", "text": "该点切线的斜率"},
                {"key": "B", "text": "该点下方的面积"},
            ],
            "correctKeys": ["A"],
        },
    })

    result = harness.dispatch(command, policy=_material_policy_threadless(harness))

    assert result.status == "applied"
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("select learning_unit_id, stem from questions").fetchall()
    assert len(rows) == 1
    assert rows[0][0] is None
    assert rows[0][1] == stem


def _material_policy_threadless(harness: Harness):
    """A run with neither material nor a thread: nothing to record."""
    return create_tool_policy_snapshot(
        harness.services.catalog,
        selected_tools=(ARTIFACT_TOOL,),
        source="test",
        runtime_kind=NATIVE_RUNTIME_KIND,
    )


# ---------------------------------------------------------------------------
# Grant-free write (BA-2) + the guarded default for every other WRITE tool
# ---------------------------------------------------------------------------


def test_artifact_create_is_grant_free(db_path: Path) -> None:
    harness = Harness(db_path)

    # No ``authorization_ref`` at all: the dispatch must still apply.
    result = harness.dispatch(harness.command())

    assert result.status == "applied"
    assert len(result.resource_ids) == 1
    view = artifact_service.get_artifact(result.resource_ids[0], db_path=db_path)
    assert view["kind"] == "openui"
    assert view["runId"] == harness.run_id


def test_a_default_write_tool_still_requires_a_grant(db_path: Path) -> None:
    """The guarded default: only ``artifact.create`` is grant-free.

    A WRITE tool that leaves ``requires_grant`` at the ``ToolSpec`` default of
    ``False`` must still be refused without a grant, so forgetting the flag can
    never silently open a future WRITE tool.
    """
    calls: list[dict] = []

    def handler(context: ToolContext, arguments: dict) -> ToolResult:
        calls.append(dict(arguments))
        return ToolResult(
            payload={"saved": True},
            resource_ids=("note-1",),
            revisions={"note-1": 1},
        )

    catalog = ToolCatalog()
    catalog.register(
        ToolSpec(
            name="test.write",
            group=ToolGroup.NOTE,
            risk=ToolRisk.WRITE,
            description="test-only write with the default requires_grant",
            input_schema={"type": "object", "additionalProperties": True},
            handler=handler,
        )
    )
    harness = Harness(db_path, catalog=catalog, tool="test.write")

    with pytest.raises(AuthorizationError) as excinfo:
        harness.dispatch(harness.command())

    assert excinfo.value.detail["reason"] == "missing"
    assert calls == []


# ---------------------------------------------------------------------------
# The event
# ---------------------------------------------------------------------------


def test_artifact_ready_is_emitted_once_with_the_frozen_payload(
    db_path: Path,
) -> None:
    harness = Harness(db_path)

    result = harness.dispatch(harness.granted(harness.command()))

    ready = harness.events(event_type=EventType.ARTIFACT_READY)
    assert len(ready) == 1
    payload = dict(ready[0].payload)
    assert payload == {
        "artifactId": result.resource_ids[0],
        "kind": "openui",
        "rendererKind": "openui",
        "title": TITLE,
        "revision": 1,
    }
    assert set(payload) == READY_KEYS


def test_replay_does_not_announce_the_artifact_a_second_time(db_path: Path) -> None:
    harness = Harness(db_path)
    command = harness.command()

    first = harness.dispatch(harness.granted(command))
    # A replay needs no grant and must not call the handler or announce again.
    replay = harness.dispatch(harness.command())

    assert replay.status == "already_applied"
    assert replay.resource_ids == first.resource_ids
    assert replay.action_id == first.action_id
    assert len(harness.events(event_type=EventType.ARTIFACT_READY)) == 1
    assert len(_stored_rows(db_path)) == 1


def test_a_confirmed_proposal_announces_the_artifact_once(db_path: Path) -> None:
    harness = Harness(db_path)
    command = harness.command()

    record = harness.dispatcher.propose(
        run_id=harness.run_id, tool_name=ARTIFACT_TOOL, command=command
    )
    grant = harness.dispatcher.confirm(record.id)

    result = harness.dispatch(
        WriteCommand(
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            payload=command.payload,
            authorization_ref=str(grant["authorizationRef"]),
        )
    )

    assert result.status == "applied"
    assert result.action_id == record.id
    assert len(harness.events(event_type=EventType.ARTIFACT_READY)) == 1
    assert len(_stored_rows(db_path)) == 1


# ---------------------------------------------------------------------------
# Refusals: nothing stored, no new code
# ---------------------------------------------------------------------------


def test_blocks_that_are_not_an_object_array_are_refused(db_path: Path) -> None:
    harness = Harness(db_path)
    command = harness.command(payload={"title": TITLE, "blocks": ["not-an-object"]})

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.granted(command))

    assert excinfo.value.code == "MODEL_CAPABILITY_UNSUPPORTED"
    assert excinfo.value.detail["reason"] == "invalid_arguments"
    assert _stored_rows(db_path) == []
    assert harness.events(event_type=EventType.ARTIFACT_READY) == []


def test_an_unsupported_kind_is_refused(db_path: Path) -> None:
    harness = Harness(db_path)
    command = harness.command(
        payload={"title": TITLE, "blocks": BLOCKS, "kind": "chat"}
    )

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.granted(command))

    assert excinfo.value.detail["field"] == "kind"
    assert _stored_rows(db_path) == []


def test_a_missing_title_is_refused(db_path: Path) -> None:
    harness = Harness(db_path)
    command = harness.command(payload={"blocks": BLOCKS})

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.granted(command))

    assert excinfo.value.detail["field"] == "title"
    assert _stored_rows(db_path) == []


def test_an_unknown_component_is_refused_before_any_write(db_path: Path) -> None:
    harness = Harness(db_path)
    blocks = [{"id": "b1", "component": "spreadsheet", "props": {}}]
    command = harness.command(payload={"title": TITLE, "blocks": blocks})

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.granted(command))

    detail = excinfo.value.detail
    assert detail["reason"] == "invalid_arguments"
    assert detail["field"] == "blocks[0].component"
    assert "spreadsheet" in detail["message"]
    assert detail["fix"].strip()
    assert _stored_rows(db_path) == []
    assert harness.events(event_type=EventType.ARTIFACT_READY) == []


def test_an_unknown_prop_is_refused_with_the_prop_path(db_path: Path) -> None:
    harness = Harness(db_path)
    blocks = [
        {"id": "m1", "component": "markdown", "props": {"text": "正文", "extra": 1}}
    ]
    command = harness.command(payload={"title": TITLE, "blocks": blocks})

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.granted(command))

    detail = excinfo.value.detail
    assert detail["reason"] == "invalid_arguments"
    assert detail["field"] == "blocks[0].props.extra"
    assert "extra" in detail["message"]
    assert detail["fix"].strip()
    assert _stored_rows(db_path) == []


def test_a_wrong_prop_type_is_refused_with_the_prop_path(db_path: Path) -> None:
    harness = Harness(db_path)
    blocks = [{"id": "m1", "component": "markdown", "props": {"text": 42}}]
    command = harness.command(payload={"title": TITLE, "blocks": blocks})

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.granted(command))

    detail = excinfo.value.detail
    assert detail["reason"] == "invalid_arguments"
    assert detail["field"] == "blocks[0].props.text"
    assert detail["fix"].strip()
    assert _stored_rows(db_path) == []


def test_an_invalid_slider_reference_is_refused(db_path: Path) -> None:
    harness = Harness(db_path)
    blocks = [
        {
            "id": "p1",
            "component": "plot",
            "props": {
                "xMin": 0,
                "xMax": 10,
                "yMin": 0,
                "yMax": 10,
                "points": [{"x": 1, "y": 1}],
                "bindSliderId": "ghost",
            },
        }
    ]
    command = harness.command(payload={"title": TITLE, "blocks": blocks})

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(harness.granted(command))

    detail = excinfo.value.detail
    assert detail["field"] == "blocks[0].props.bindSliderId"
    assert "ghost" in detail["message"]
    assert _stored_rows(db_path) == []


def test_valid_diagram_plot_and_code_trace_cards_still_create(db_path: Path) -> None:
    harness = Harness(db_path)
    blocks = [
        {
            "id": "map",
            "component": "diagram",
            "props": {
                "layout": "flow",
                "nodes": [{"id": "a", "label": "甲"}, {"id": "b", "label": "乙"}],
                "edges": [{"from": "a", "to": "b"}],
            },
        },
        {
            "id": "curve",
            "component": "plot",
            "props": {
                "xMin": 0,
                "xMax": 10,
                "yMin": 0,
                "yMax": 10,
                "points": [{"x": 1, "y": 2}],
            },
        },
        {
            "id": "trace",
            "component": "codeTrace",
            "props": {
                "code": "x = 1\ny = 2",
                "steps": [{"line": 1, "note": "赋值"}],
            },
        },
    ]
    command = harness.command(payload={"title": TITLE, "blocks": blocks})

    result = harness.dispatch(harness.granted(command))

    assert result.status == "applied"
    view = artifact_service.get_artifact(result.resource_ids[0], db_path=db_path)
    assert view["document"] == blocks


# ---------------------------------------------------------------------------
# The declaration the model sees
# ---------------------------------------------------------------------------


def test_the_model_facing_declaration_is_honest() -> None:
    catalog = build_default_catalog()
    spec = catalog.get(ARTIFACT_TOOL)
    assert spec is not None

    assert spec.available is True
    assert spec.unavailable_reason is None
    # Neither field still describes a gap: the dependency landed with this tool.
    assert spec.depends_on is None
    assert spec.requires_grant is False
    assert spec.public_view()["available"] is True

    schema = spec.input_schema
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["title"]
    assert set(schema["properties"]) == {
        "title",
        "blocks",
        "kind",
        "sources",
        "ephemeral",
        "questionId",
        "practiceQuestion",
        "learningIntent",
        "recommendedMedium",
        "visualization",
        "svg",
        "steps",
        "summaryMarkdown",
        "textAlternative",
    }
    assert schema["properties"]["kind"]["default"] == "openui"
    assert schema["properties"]["ephemeral"]["default"] is False
    # The practice binding is optional: a diagnostic card that no stored question
    # owns stays legal, it just cannot become weakness evidence.
    assert schema["properties"]["questionId"]["type"] == "string"
    # A card may also write the question it asks (#518). Its type set is the
    # closed one the question owner admits, not an open string.
    practice_question = schema["properties"]["practiceQuestion"]
    assert practice_question["required"] == ["type", "stem"]
    assert practice_question["properties"]["type"]["enum"] == [
        "single_choice",
        "multiple_choice",
        "open_discussion",
    ]

    # The write tools this slice did not wire are unchanged: still declared,
    # still refusing. ``note.create`` / ``note.patch`` /
    # ``activity.record_external`` moved out with contracts §7, and the three
    # contracts §9 goal tools moved out with the goal-plan wiring.
    for name in ("note.link",):
        other = catalog.get(name)
        assert other is not None
        assert other.available is False
        assert other.unavailable_reason


# ---------------------------------------------------------------------------
# The run id reaches the handler and nothing else changes
# ---------------------------------------------------------------------------


def test_the_handler_receives_the_run_id_and_other_tools_do_not_emit_events(
    db_path: Path,
) -> None:
    seen: dict[str, object] = {}

    def handler(context: ToolContext, arguments: dict) -> ToolResult:
        seen["run_id"] = context.run_id
        seen["db_path"] = context.db_path
        return ToolResult(
            payload={"saved": True}, resource_ids=("x-1",), revisions={"x-1": 1}
        )

    catalog = ToolCatalog()
    catalog.register(
        ToolSpec(
            name="test.write",
            group=ToolGroup.NOTE,
            risk=ToolRisk.WRITE,
            description="test-only write",
            input_schema={"type": "object", "additionalProperties": True},
            handler=handler,
            requires_grant=True,
        )
    )
    harness = Harness(db_path, catalog=catalog, tool="test.write")
    before = harness.store.count_events(harness.run_id)

    result = harness.dispatch(harness.granted(harness.command()))

    assert result.status == "applied"
    assert seen == {"run_id": harness.run_id, "db_path": db_path}
    # A tool without ``on_commit`` announces nothing (behaviour unchanged).
    assert harness.store.count_events(harness.run_id) == before
    assert ToolContext(db_path=db_path).run_id is None
