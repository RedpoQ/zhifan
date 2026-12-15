"""Query authorization boundary: global and local learning scope (#803).

The policy snapshot freezes whether a run may read the learner's whole learning
workspace (Today's global scope) or only one verified unit and/or study-thread
revision. Every detail access compares its identifiers against that frozen
server-side scope, so a model-supplied id can never widen it.
"""

from __future__ import annotations

from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services.agent import wiring
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.learning_context import (
    LearningContext,
    MaterialContext,
    ThreadContext,
)
from app.services.agent.policy_snapshot import (
    ATTEMPT_DETAIL_TOOL,
    ATTEMPT_SEARCH_TOOL,
    THREAD_PRACTICE_TOOL,
    UNIT_READ_TOOL,
    AuthorizedReadScope,
    LearningScopeKind,
    ToolPolicyReason,
    ToolPolicySnapshot,
    create_tool_policy_snapshot,
)
from app.services.agent.run_service import RunNotActive
from app.services.agent.tools import (
    ToolContext,
    ToolNotAllowed,
    ToolRisk,
    build_default_catalog,
    require_authorized_thread,
    require_authorized_unit,
)
from app.services.agent_store_sqlite import build_store
from app.storage import database
from app.storage.database import init_database
from tests.agent_support import default_profile, make_services
from tests.support.database_bytes import checkpointed_bytes


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


class DshFake(FakeRuntime):
    kind = "dsh"

    @property
    def supports_native_skills(self):
        return True


def _material(*, revision: str = "rev-a") -> MaterialContext:
    return MaterialContext(
        document_id="doc-a",
        learning_unit_id="unit-a",
        content_revision_id=revision,
        document_title="Document A",
        unit_title="Unit A",
        excerpt="excerpt",
        char_count=7,
        truncated=False,
        unit_status="RESOLVED",
        fingerprint="fp",
    )


def _read_tool_names() -> tuple[str, ...]:
    return tuple(
        spec.name
        for spec in build_default_catalog().all()
        if spec.risk is ToolRisk.READ
    )


def test_snapshot_scope_kinds_round_trip_and_catalog_exposure_agrees() -> None:
    catalog = build_default_catalog()
    selected = _read_tool_names()
    global_snapshot = create_tool_policy_snapshot(
        catalog,
        selected_tools=selected,
        source="test",
        runtime_kind="dsh",
        authorized_global_scope=True,
    )
    local_material = create_tool_policy_snapshot(
        catalog,
        selected_tools=selected,
        source="test",
        runtime_kind="dsh",
        authorized_material=_material(),
    )
    local_thread = create_tool_policy_snapshot(
        catalog,
        selected_tools=selected,
        source="test",
        runtime_kind="dsh",
        authorized_thread_id=" thread-a ",
        authorized_thread_revision=3,
    )
    none_snapshot = create_tool_policy_snapshot(
        catalog,
        selected_tools=selected,
        source="test",
        runtime_kind="dsh",
    )

    assert global_snapshot.authorized_learning_scope is LearningScopeKind.GLOBAL
    assert local_material.authorized_learning_scope is LearningScopeKind.LOCAL
    assert local_thread.authorized_learning_scope is LearningScopeKind.LOCAL
    assert none_snapshot.authorized_learning_scope is LearningScopeKind.NONE
    for snapshot in (global_snapshot, local_material, local_thread, none_snapshot):
        restored = ToolPolicySnapshot.from_wire(snapshot.to_wire())
        assert restored.authorized_learning_scope is snapshot.authorized_learning_scope
        assert restored.to_wire() == snapshot.to_wire()
        decisions = frozenset(
            decision.tool_name for decision in snapshot.decisions if decision.allowed
        )
        assert snapshot.allowed_tools == decisions
        assert snapshot.allowed_tools <= frozenset(catalog.names())
    attempt_tools = frozenset({ATTEMPT_SEARCH_TOOL, ATTEMPT_DETAIL_TOOL})
    assert global_snapshot.allowed_tools == attempt_tools
    assert local_material.allowed_tools == frozenset({UNIT_READ_TOOL, *attempt_tools})
    assert local_thread.allowed_tools == frozenset(
        {THREAD_PRACTICE_TOOL, *attempt_tools}
    )
    assert none_snapshot.allowed_tools == frozenset()


def test_global_scope_cannot_be_combined_with_local_identities() -> None:
    catalog = build_default_catalog()
    with pytest.raises(ValueError):
        create_tool_policy_snapshot(
            catalog,
            selected_tools=(),
            source="test",
            runtime_kind="dsh",
            authorized_material=_material(),
            authorized_global_scope=True,
        )
    with pytest.raises(ValueError):
        create_tool_policy_snapshot(
            catalog,
            selected_tools=(),
            source="test",
            runtime_kind="dsh",
            authorized_thread_id="thread-a",
            authorized_thread_revision=1,
            authorized_global_scope=True,
        )
    local = create_tool_policy_snapshot(
        catalog,
        selected_tools=(),
        source="test",
        runtime_kind="dsh",
        authorized_material=_material(),
    )
    mixed = local.to_wire()
    mixed["authorizedLearningScope"] = LearningScopeKind.GLOBAL.value
    with pytest.raises(ValueError):
        ToolPolicySnapshot.from_wire(mixed)
    invalid = local.to_wire()
    invalid["authorizedLearningScope"] = "bogus"
    with pytest.raises(ValueError):
        ToolPolicySnapshot.from_wire(invalid)


def test_authorized_read_scope_rejects_cross_scope_and_stale_versions() -> None:
    local = AuthorizedReadScope(
        kind=LearningScopeKind.LOCAL,
        document_id="doc-a",
        learning_unit_id="unit-a",
        content_revision_id="rev-a",
        thread_id="thread-a",
        thread_revision=3,
    )

    assert local.allows_unit("doc-a", "unit-a") is True
    assert local.allows_unit("doc-a", "unit-a", content_revision_id="rev-a") is True
    assert local.allows_unit("doc-b", "unit-a") is False
    assert local.allows_unit("doc-a", "unit-b") is False
    assert local.allows_unit("doc-a", "unit-a", content_revision_id="rev-old") is False
    assert local.allows_thread("thread-a", revision=3) is True
    assert local.allows_thread("thread-a", revision=2) is False
    assert local.allows_thread("thread-b", revision=3) is False
    assert local.allows_thread("") is False

    global_scope = AuthorizedReadScope(kind=LearningScopeKind.GLOBAL)
    assert global_scope.allows_unit("doc-any", "unit-any") is True
    assert global_scope.allows_thread("thread-any", revision=9) is True

    none_scope = AuthorizedReadScope()
    assert none_scope.allows_unit("doc-a", "unit-a") is False
    assert none_scope.allows_thread("thread-a") is False


def test_read_scope_helpers_refuse_model_supplied_out_of_scope_ids() -> None:
    context = ToolContext(
        db_path="unused",
        authorized_learning_scope=LearningScopeKind.LOCAL,
        authorized_material=_material(),
        authorized_thread_id="thread-a",
        authorized_thread_revision=3,
    )
    require_authorized_unit(context, "doc-a", "unit-a")
    require_authorized_thread(context, "thread-a", revision=3)

    with pytest.raises(ToolNotAllowed) as wrong_unit:
        require_authorized_unit(context, "doc-b", "unit-b")
    assert (
        wrong_unit.value.detail["reason"]
        == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
    )
    with pytest.raises(ToolNotAllowed) as stale_thread:
        require_authorized_thread(context, "thread-a", revision=2)
    assert (
        stale_thread.value.detail["reason"]
        == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
    )
    with pytest.raises(ToolNotAllowed) as wrong_thread:
        require_authorized_thread(context, "thread-b")
    assert (
        wrong_thread.value.detail["reason"]
        == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
    )

    global_context = ToolContext(
        db_path="unused",
        authorized_learning_scope=LearningScopeKind.GLOBAL,
    )
    require_authorized_unit(global_context, "doc-b", "unit-b")
    require_authorized_thread(global_context, "thread-b", revision=9)


def test_thread_run_cannot_read_a_unit_by_model_supplied_id() -> None:
    catalog = build_default_catalog()
    runtime = FakeRuntime(mode="hang")
    services, _store, _clock = make_services(runtime=runtime, catalog=catalog)
    record = services.runs.create_run(
        conversation_id="conv-thread-only",
        user_input="继续",
        runtime_kind="dsh",
        config=default_profile().snapshot(),
        selected_tools=(UNIT_READ_TOOL,),
        authorized_thread_id="thread-a",
        authorized_thread_revision=2,
    )
    services.runs.start_run(record.id, adapter=runtime)
    policy = services.runs.tool_policy_for(record.id)
    assert policy is not None
    assert policy.authorized_learning_scope is LearningScopeKind.LOCAL
    assert policy.allowed_tools == frozenset()

    with pytest.raises(ToolNotAllowed) as excinfo:
        services.dispatcher.execute_read(
            run_id=record.id,
            tool_name=UNIT_READ_TOOL,
            arguments={"documentId": "doc-a", "unitId": "unit-a"},
            policy=policy,
        )

    assert excinfo.value.detail["reason"] == ToolPolicyReason.OUTSIDE_READ_SCOPE.value


def test_frozen_material_revision_is_not_replaced_by_newer_unit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.agent.tools import reads

    catalog = build_default_catalog()
    runtime = FakeRuntime(mode="hang")
    services, _store, _clock = make_services(runtime=runtime, catalog=catalog)
    record = services.runs.create_run(
        conversation_id="conv-stale-revision",
        user_input="读这一节",
        runtime_kind="dsh",
        config=default_profile().snapshot(),
        selected_tools=(UNIT_READ_TOOL,),
        authorized_material=_material(revision="rev-a"),
    )
    services.runs.start_run(record.id, adapter=runtime)
    policy = services.runs.tool_policy_for(record.id)
    assert policy is not None
    monkeypatch.setattr(
        reads.document_query_service,
        "read_unit",
        lambda *_args, **_kwargs: {
            "documentId": "doc-a",
            "learningUnitId": "unit-a",
            "contentRevisionId": "rev-b",
            "status": "RESOLVED",
            "segment": {"index": 1},
            "outline": [],
        },
    )

    with pytest.raises(ToolNotAllowed) as excinfo:
        services.dispatcher.execute_read(
            run_id=record.id,
            tool_name=UNIT_READ_TOOL,
            arguments={"documentId": "doc-a", "unitId": "unit-a"},
            policy=policy,
        )

    assert excinfo.value.detail["reason"] == ToolPolicyReason.OUTSIDE_READ_SCOPE.value


def test_global_api_run_freezes_global_scope_without_local_tool_grants(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    runtime = DshFake()
    services, _store, _clock = make_services(
        runtime=runtime, profile=default_profile(), db_path=db_path
    )
    wiring.configure(services)
    client = _client()

    response = client.post(
        "/api/agent/runs",
        json={
            "input": "今天先学什么",
            "runtimeKind": "dsh",
            "context": {"scope": "global"},
        },
    )

    assert response.status_code == 202, response.text
    policy = runtime.start_requests[0].tool_policy
    assert policy is not None
    assert policy.authorized_learning_scope is LearningScopeKind.GLOBAL
    assert policy.read_scope().is_global is True
    assert policy.authorized_material is None
    assert policy.authorized_thread_id is None
    assert UNIT_READ_TOOL not in policy.allowed_tools
    assert THREAD_PRACTICE_TOOL not in policy.allowed_tools
    restored = ToolPolicySnapshot.from_wire(policy.to_wire())
    assert restored.authorized_learning_scope is LearningScopeKind.GLOBAL
    assert restored.read_scope().allows_thread("other-thread") is True


def test_local_api_run_freezes_only_its_thread_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    runtime = DshFake()
    services, _store, _clock = make_services(
        runtime=runtime, profile=default_profile(), db_path=db_path
    )
    wiring.configure(services)
    conversation = services.conversations.create(title="Thread A")
    learning = LearningContext(
        thread=ThreadContext(
            id="thread-a",
            revision=4,
            updated_at=None,
            conversation_id=conversation.id,
            title="Thread A",
            problem_statement="Practice",
            checkpoint_summary=None,
            next_action=None,
            source_state="ready",
            source={"documentId": "doc-a", "learningUnitId": "unit-a"},
            note_id=None,
            note_state="missing",
            note=None,
            checkpoints=(),
            omitted_checkpoints=0,
        ),
        snapshot_at="2026-11-25T00:00:00Z",
    )
    monkeypatch.setattr(
        agent_api.learning_context, "resolve_learning_context", lambda **_: learning
    )
    client = _client()

    response = client.post(
        "/api/agent/runs",
        json={
            "input": "继续",
            "runtimeKind": "dsh",
            "context": {"studyThreadId": "thread-a", **learning.stamp()},
        },
    )

    assert response.status_code == 202, response.text
    policy = runtime.start_requests[0].tool_policy
    assert policy is not None
    assert policy.authorized_learning_scope is LearningScopeKind.LOCAL
    assert policy.authorized_thread_id == "thread-a"
    assert policy.authorized_thread_revision == 4
    assert policy.authorized_material is None
    assert THREAD_PRACTICE_TOOL in policy.allowed_tools
    assert UNIT_READ_TOOL not in policy.allowed_tools
    assert policy.read_scope().allows_thread("thread-b") is False
    assert policy.read_scope().allows_thread("thread-a", revision=3) is False
    restored = ToolPolicySnapshot.from_wire(policy.to_wire())
    assert restored.authorized_learning_scope is LearningScopeKind.LOCAL


def test_cancelled_run_read_is_refused_and_reads_leave_database_unchanged(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    runtime = FakeRuntime(mode="hang")
    services, _store, _clock = make_services(runtime=runtime, db_path=db_path)
    record = services.runs.create_run(
        conversation_id="conv-readonly",
        user_input="列出资料",
        runtime_kind="fake",
        config=default_profile().snapshot(),
        selected_tools=("document.list",),
    )
    services.runs.start_run(record.id, adapter=runtime)
    before = checkpointed_bytes(db_path)

    result = services.dispatcher.execute_read(
        run_id=record.id,
        tool_name="document.list",
        arguments={},
    )

    assert result.payload == {"documents": [], "total": 0}
    assert checkpointed_bytes(db_path) == before

    services.runs.cancel(record.id)
    after_cancel = checkpointed_bytes(db_path)
    with pytest.raises(RunNotActive):
        services.dispatcher.execute_read(
            run_id=record.id,
            tool_name="document.list",
            arguments={},
        )
    assert checkpointed_bytes(db_path) == after_cancel


def test_cancel_during_native_proposal_leaves_no_note_or_grant(tmp_path: Path) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    store = build_store(db_path)
    services, _store, _clock = make_services(
        store=store,
        db_path=db_path,
        catalog=build_default_catalog(),
        confirmation_window_seconds=5.0,
    )
    conversation = services.conversations.create(title="笔记提议")
    run = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="记一条笔记",
        runtime_kind="dsh",
        config=default_profile().snapshot(),
        selected_tools=("note.create",),
    )
    services.runs.start_run(run.id, adapter=FakeRuntime(mode="hang"))
    stop = Event()
    outcome: list[object] = []

    def worker() -> None:
        try:
            outcome.append(
                services.dispatcher.execute_live_proposal(
                    run_id=run.id,
                    tool_name="note.create",
                    call_id="call-1",
                    idempotency_key=f"{run.id}:call-1",
                    arguments={"title": "循环不变量", "body": "保持区间不变。"},
                    policy=services.runs.tool_policy_for(run.id),
                    should_stop=stop.is_set,
                )
            )
        except BaseException as exc:
            outcome.append(exc)

    thread = Thread(target=worker, daemon=True)
    thread.start()
    deadline = monotonic() + 5
    while (
        services.runs.get_run(run.id).state != "awaiting_confirmation"
        and monotonic() < deadline
    ):
        sleep(0.01)
    assert services.runs.get_run(run.id).state == "awaiting_confirmation"

    services.runs.cancel(run.id)
    stop.set()
    thread.join(timeout=5)

    assert not thread.is_alive()
    assert outcome == [None]
    assert services.runs.get_run(run.id).state == "cancelled"
    with database.get_connection(db_path) as connection:
        notes = connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
        grants = connection.execute(
            "SELECT COUNT(*) FROM agent_authorizations"
        ).fetchone()[0]
    assert notes == 0
    assert grants == 0
    action = store.find_action(run_id=run.id, idempotency_key=f"{run.id}:call-1")
    assert action is not None and action.status == "proposed"
