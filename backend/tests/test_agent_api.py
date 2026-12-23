"""Agent API: 202 run creation, paged events, cancel, confirm/reject, messages."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services import desktop_config_service, desktop_llm_projection, goal_intent_service
from app.services.agent import prompt as agent_prompt
from app.services.agent import wiring
from app.services.agent.learning_context import LearningContext, ThreadContext
from app.services.agent.fake_runtime import FakeRuntime, text, tool_result
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.storage import database
from app.storage.database import init_database
from tests.agent_support import CounterIds, MutableClock, default_profile, make_services


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


def _wire(*, runtime: FakeRuntime | None = None, profile=True, **kwargs):
    services, store, clock = make_services(
        runtime=runtime,
        profile=default_profile() if profile else None,
        **kwargs,
    )
    wiring.configure(services)
    return services, store, clock


def _error(response) -> dict:
    return response.json()["detail"]


def test_learning_context_preview_payload_is_echoed_by_run(tmp_path: Path) -> None:
    db_path = tmp_path / "learning.sqlite3"
    init_database(db_path)
    goal_intent_service.create_goal(
        db_path=db_path,
        goal_id="goal-preview-api",
        name="预览一致性",
        goal_kind="open_learning",
        completion_criteria="能解释状态",
    )
    runtime = FakeRuntime()
    _wire(runtime=runtime, db_path=db_path)
    client = _client()

    preview_response = client.get(
        "/api/agent/learning-context", params={"goalId": "goal-preview-api"}
    )
    assert preview_response.status_code == 200
    preview = preview_response.json()
    assert preview["learningState"]["user_reported"]["completionCriteria"] == "能解释状态"
    assert preview["stamp"]["snapshotAt"]

    run_response = client.post(
        "/api/agent/runs",
        json={
            "input": "检查学习状态",
            "runtimeKind": "fake",
            "context": {"goalId": "goal-preview-api", **preview["stamp"]},
        },
    )
    assert run_response.status_code == 202
    # "实际发送": the run reads back the context it stored, not a fresh resolve.
    sent = run_response.json()["learningContext"]
    assert sent["learningState"] == preview["learningState"]
    assert sent["stamp"] == preview["stamp"]
    reread = client.get(f"/api/agent/runs/{run_response.json()['runId']}").json()
    assert reread["learningContext"] == sent
    run_context = runtime.start_requests[0].context["learningContext"]
    assert sent == run_context
    assert run_context["learningState"] == preview["learningState"]
    assert run_context["stamp"] == preview["stamp"]
    assert agent_prompt.render_context_sections(run_context) == agent_prompt.render_context_sections(
        {
            "goal": preview["goal"],
            "material": preview["material"],
            "learningState": preview["learningState"],
            # The recall projection is part of what the preview showed, so it is
            # part of the bytes the run sends (#487).
            "recall": preview["recall"],
            "personalFacts": preview["personalFacts"],
        }
    )


def test_unwired_composition_reports_source_unavailable() -> None:
    client = _client()

    listing = client.get("/api/agent/runs/anything")
    assert listing.status_code == 503
    assert _error(listing)["code"] == "SOURCE_UNAVAILABLE"

    created = client.post("/api/agent/runs", json={"input": "教我二分查找"})
    assert created.status_code == 503
    assert _error(created)["code"] == "SOURCE_UNAVAILABLE"


def test_run_without_configured_runtime_creates_nothing() -> None:
    services, store, _clock = _wire(runtime=None)
    client = _client()

    response = client.post("/api/agent/runs", json={"input": "教我二分查找"})

    assert response.status_code == 503
    assert _error(response)["code"] == "MODEL_NOT_CONFIGURED"
    assert store.list_runs_in_states(frozenset({"queued", "running"})) == []


def test_run_without_profile_reports_model_not_configured() -> None:
    _wire(runtime=FakeRuntime(), profile=False)
    client = _client()

    response = client.post("/api/agent/runs", json={"input": "教我二分查找"})

    assert response.status_code == 503
    assert _error(response)["code"] == "MODEL_NOT_CONFIGURED"


@pytest.mark.parametrize("with_material", [False, True])
def test_dsh_run_limits_tools_to_a_verified_unit_and_routes_skills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_material: bool,
) -> None:
    class DshFake(FakeRuntime):
        kind = "dsh"

        @property
        def supports_native_skills(self):
            return True

    runtime = DshFake()
    db_path = tmp_path / "learning.sqlite3"
    init_database(db_path)
    _wire(runtime=runtime, db_path=db_path)
    client = _client()
    context = {}
    if with_material:
        monkeypatch.setattr(agent_api.learning_context.document_reading, "read_learning_unit", lambda *args, **kwargs: {
            "documentId": "doc-a",
            "learningUnitId": "unit-a",
            "contentRevisionId": "rev-a",
            "documentTitle": "Document A",
            "unitTitle": "Unit A",
            "status": "RESOLVED",
            "blocks": [{"id": "block-a", "text": "Authorized excerpt", "sources": []}],
            "limitations": [],
        })
        preview = client.get("/api/agent/learning-context", params={
            "documentId": "doc-a", "learningUnitId": "unit-a",
        })
        assert preview.status_code == 200
        context = preview.json()["stamp"]

    created = client.post(
        "/api/agent/runs",
        json={
            "input": "考我", "runtimeKind": "dsh", "teachingMode": "independent_practice",
            "context": context,
        },
    )

    assert created.status_code == 202
    sent = runtime.start_requests[0]
    assert sent.tool_policy is not None
    expected = {"artifact.create", "note.create", "note.patch"}
    if with_material:
        expected.update({"document.read_unit", "attempt.search", "attempt.detail"})
        material = sent.tool_policy.authorized_material
        assert material is not None
        assert (material.document_id, material.learning_unit_id, material.content_revision_id) == (
            "doc-a", "unit-a", "rev-a",
        )
    else:
        assert sent.tool_policy.authorized_material is None
    assert sent.tool_policy.allowed_tools == expected
    route = sent.context["teaching"]["route"]
    assert route["semanticSelection"] == "agent_in_run"
    assert route["candidates"] == ["retrieval-practice"]


def test_dsh_run_freezes_the_verified_thread_for_practice_suggestions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class DshFake(FakeRuntime):
        kind = "dsh"

        @property
        def supports_native_skills(self):
            return True

    runtime = DshFake()
    db_path = tmp_path / "agent.sqlite3"
    init_database(db_path)
    services, _store, _clock = _wire(runtime=runtime, db_path=db_path)
    conversation = services.conversations.create(title="Thread practice")
    learning = LearningContext(
        thread=ThreadContext(
            id="thread-a", revision=1, updated_at=None,
            conversation_id=conversation.id, title="Thread A",
            problem_statement="Practice", checkpoint_summary=None, next_action=None,
            source_state="ready",
            source={"documentId": "doc-a", "learningUnitId": "unit-a"},
            note_id=None, note_state="missing", note=None, checkpoints=(),
            omitted_checkpoints=0,
        ),
        snapshot_at="2026-11-25T00:00:00Z",
    )
    monkeypatch.setattr(
        agent_api.learning_context, "resolve_learning_context", lambda **_: learning,
    )
    client = _client()

    response = client.post(
        "/api/agent/runs",
        json={
            "input": "考我", "runtimeKind": "dsh",
            "context": {"studyThreadId": "thread-a", **learning.stamp()},
        },
    )

    assert response.status_code == 202
    policy = runtime.start_requests[0].tool_policy
    assert policy is not None
    assert policy.authorized_thread_id == "thread-a"
    assert policy.authorized_thread_revision == 1
    assert "study_thread.suggest_practice" in policy.allowed_tools


def test_historical_native_run_is_readable_without_a_native_adapter() -> None:
    services, _store, _clock = _wire()
    conversation = services.conversations.create(title="Historical conversation")
    record = services.runs.create_run(
        conversation_id=conversation.id, user_input="此前的学习问题",
        runtime_kind="native", config=default_profile().snapshot(),
    )
    services.runs.start_run(record.id, adapter=FakeRuntime())

    client = _client()
    saved = client.get(f"/api/agent/runs/{record.id}")
    assert saved.status_code == 200
    assert saved.json()["runtimeKind"] == "native"
    assert saved.json()["state"] == "completed"
    events = client.get(f"/api/agent/runs/{record.id}/events").json()["events"]
    assert sum(event["type"] == "terminal" for event in events) == 1


def test_create_run_returns_202_and_a_paged_event_stream() -> None:
    runtime = FakeRuntime(
        script=[text("二分查找先看中位数"), tool_result("document.list")],
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="二分查找…"
        ),
    )
    _wire(runtime=runtime)
    client = _client()

    created = client.post("/api/agent/runs", json={"input": "教我二分查找"})

    assert created.status_code == 202
    body = created.json()
    assert body["state"] == "completed"
    assert body["runId"].startswith("id_")
    assert created.headers["location"] == f"/api/agent/runs/{body['runId']}"

    run = client.get(f"/api/agent/runs/{body['runId']}")
    assert run.status_code == 200
    assert run.json()["finishReason"] == "completed"
    policy = run.json()["toolPolicy"]
    assert policy["source"] == "run_creation"
    assert any(
        decision["tool"] == "document.list"
        and decision["allowed"] is True
        and decision["reason"] == "allowed"
        for decision in policy["decisions"]
    )

    page = client.get(f"/api/agent/runs/{body['runId']}/events", params={"after": 0})
    assert page.status_code == 200
    payload = page.json()
    assert payload["runId"] == body["runId"]
    assert payload["nextCursor"] == len(payload["events"])
    assert payload["hasMore"] is False
    types = [event["type"] for event in payload["events"]]
    assert types[-1] == "terminal"
    assert types.count("terminal") == 1
    assert [event["seq"] for event in payload["events"]] == list(
        range(1, len(payload["events"]) + 1)
    )
    assert payload["events"][0]["runId"] == body["runId"]
    assert payload["events"][0]["timestamp"]

    tail = client.get(
        f"/api/agent/runs/{body['runId']}/events",
        params={"after": payload["nextCursor"]},
    )
    assert tail.json()["events"] == []


def test_events_for_unknown_run_is_404() -> None:
    _wire(runtime=FakeRuntime())
    client = _client()

    response = client.get("/api/agent/runs/nope/events")

    assert response.status_code == 404
    assert _error(response)["code"] == "RESOURCE_NOT_FOUND"


def test_cancel_is_a_business_action_not_a_request_abort() -> None:
    runtime = FakeRuntime(mode="hang")
    _wire(runtime=runtime)
    client = _client()

    created = client.post("/api/agent/runs", json={"input": "长任务"})
    run_id = created.json()["runId"]
    assert created.json()["state"] == "running"

    cancelled = client.post(f"/api/agent/runs/{run_id}/cancel", json={"reason": "user"})
    assert cancelled.status_code == 200
    assert cancelled.json()["state"] == "cancelled"
    assert runtime.cancel_reasons == ["user"]
    assert runtime.closed == [run_id]

    # A second cancel returns the committed state instead of inventing a rollback.
    again = client.post(f"/api/agent/runs/{run_id}/cancel", json={})
    assert again.json()["state"] == "cancelled"
    assert again.json()["finishReason"] == "cancelled"


def _write_catalog() -> object:
    from app.services.agent.tools import (
        ToolCatalog,
        ToolContext,
        ToolGroup,
        ToolResult,
        ToolRisk,
        ToolSpec,
    )

    catalog = ToolCatalog()
    catalog.register(
        ToolSpec(
            name="test.write",
            group=ToolGroup.NOTE,
            risk=ToolRisk.WRITE,
            description="test-only write",
            input_schema={"type": "object", "additionalProperties": True},
            handler=lambda context, arguments: ToolResult(
                resource_ids=("note-1",), revisions={"note-1": 2}
            ),
            requires_grant=True,
        )
    )
    _ = ToolContext
    return catalog


def test_confirm_issues_a_grant_and_reject_closes_the_proposal() -> None:
    services, _store, _clock = _wire(
        runtime=FakeRuntime(mode="hang"), catalog=_write_catalog()
    )
    record = services.runs.create_run(
        conversation_id=services.conversations.create(title="t").id,
        user_input="写笔记",
        runtime_kind="fake",
        config=default_profile().snapshot(),
        selected_tools=("test.write",),
    )
    services.runs.start_run(record.id, adapter=services.runtimes.get("fake"))
    from app.services.agent.action_dispatcher import WriteCommand

    first = services.dispatcher.propose(
        run_id=record.id,
        tool_name="test.write",
        command=WriteCommand(command_id="c1", idempotency_key="k1", payload={"title": "t"}),
    )
    second = services.dispatcher.propose(
        run_id=record.id,
        tool_name="test.write",
        command=WriteCommand(command_id="c2", idempotency_key="k2", payload={"title": "u"}),
    )
    client = _client()
    proposed_events = client.get(f"/api/agent/runs/{record.id}/events").json()["events"]
    actions = [event["payload"]["actionId"] for event in proposed_events if event["type"] == "tool_proposed"]
    assert actions == [first.id, second.id]
    scope = {"runId": record.id, "conversationId": record.conversation_id}
    wrong_scope = {**scope, "conversationId": "another-conversation"}
    for decision in ("confirm", "reject"):
        foreign = client.post(f"/api/agent/actions/{first.id}/{decision}", json=wrong_scope)
        assert foreign.status_code == 404
        assert _error(foreign)["code"] == "RESOURCE_NOT_FOUND"
    assert services.dispatcher.get_action(first.id).status == "proposed"

    confirmed = client.post(f"/api/agent/actions/{first.id}/confirm", json=scope)
    assert confirmed.status_code == 200
    body = confirmed.json()
    assert body["actionId"] == first.id
    assert body["authorizationRef"]
    assert body["scope"]["fingerprint"] == first.fingerprint

    rejected = client.post(f"/api/agent/actions/{second.id}/reject", json={})
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    decisions = [
        event["payload"] for event in client.get(f"/api/agent/runs/{record.id}/events").json()["events"]
        if event["type"] == "tool_result"
    ]
    assert [(item["actionId"], item["status"]) for item in decisions] == [
        (first.id, "confirmed"), (second.id, "rejected"),
    ]
    assert all("authorizationRef" not in item for item in decisions)

    # A rejected proposal cannot be confirmed afterwards.
    refused = client.post(f"/api/agent/actions/{second.id}/confirm")
    assert refused.status_code == 409
    assert _error(refused)["code"] == "STALE_CONTEXT"

    missing = client.post("/api/agent/actions/nope/confirm")
    assert missing.status_code == 404
    assert _error(missing)["code"] == "RESOURCE_NOT_FOUND"

    # Re-read the receipt through the Run if a dispatch response was lost.
    dispatch = {
        "runId": record.id,
        "toolName": "test.write",
        "commandId": "c1",
        "idempotencyKey": "k1",
        "payload": {"title": "t"},
        "authorizationRef": body["authorizationRef"],
    }
    assert client.post("/api/agent/actions/dispatch", json=dispatch).status_code == 200
    replay = client.post("/api/agent/actions/dispatch", json=dispatch).json()
    assert replay == {"status": "already_applied", "actionId": first.id,
                      "resourceIds": ["note-1"], "revisions": {"note-1": 2}}
    results = client.get(f"/api/agent/runs/{record.id}/events").json()["events"]
    applied = [event["payload"] for event in results if event["payload"].get("status") == "applied"]
    assert applied == [{"actionId": first.id, "tool": "test.write", "status": "applied",
                        "resourceIds": ["note-1"], "revisions": {"note-1": 2}}]


def test_proposing_an_unavailable_write_tool_is_refused() -> None:
    services, _store, _clock = _wire(runtime=FakeRuntime(mode="hang"))
    record = services.runs.create_run(
        conversation_id=services.conversations.create(title="t").id,
        user_input="写笔记",
        runtime_kind="fake",
        config=default_profile().snapshot(),
        selected_tools=("note.link",),
    )
    services.runs.start_run(record.id, adapter=services.runtimes.get("fake"))
    from app.services.agent.action_dispatcher import WriteCommand
    from app.services.agent.tools import ToolNotAllowed

    with pytest.raises(ToolNotAllowed) as excinfo:
        services.dispatcher.propose(
            run_id=record.id,
            # ``note.link`` stays unavailable on purpose (contracts §7.4): links
            # are derived from the note body by one writer, not registered here.
            tool_name="note.link",
            command=WriteCommand(
                command_id="c1",
                idempotency_key="k1",
                payload={"fromNoteId": "note-a", "toNoteId": "note-b"},
            ),
        )
    assert excinfo.value.code == "tool_not_allowed"
    assert excinfo.value.detail["dependsOn"] == "W4-04"


def test_tools_endpoint_reports_availability_honestly() -> None:
    _wire(runtime=FakeRuntime())
    client = _client()

    response = client.get("/api/agent/tools")

    assert response.status_code == 200
    tools = {tool["name"]: tool for tool in response.json()["tools"]}
    assert tools["document.list"]["available"] is True
    assert tools["note.create"]["available"] is True
    assert tools["note.link"]["available"] is False
    assert tools["note.link"]["dependsOn"] == "W4-04"


def test_usage_is_unknown_when_the_provider_reported_nothing() -> None:
    runtime = FakeRuntime()
    _wire(runtime=runtime)
    client = _client()
    run_id = client.post("/api/agent/runs", json={"input": "x"}).json()["runId"]

    summary = client.get(f"/api/agent/runs/{run_id}/usage").json()["summary"]

    assert summary["usageSource"] == "unknown"
    assert summary["promptTokens"] is None
    assert summary["totalTokens"] is None
    assert summary["cost"] is None


def test_messages_are_paged_per_conversation() -> None:
    services, _store, _clock = _wire(runtime=FakeRuntime())
    conversation = services.conversations.create(title="对话")
    for index in range(3):
        services.conversations.append(
            conversation.id, role="assistant", content=f"第{index}条"
        )
    client = _client()

    first = client.get(f"/api/conversations/{conversation.id}/messages", params={"limit": 2})
    assert first.status_code == 200
    page = first.json()
    assert [message["content"] for message in page["messages"]] == ["第0条", "第1条"]
    assert page["hasMore"] is True
    assert page["nextCursor"] == 2

    second = client.get(
        f"/api/conversations/{conversation.id}/messages",
        params={"cursor": page["nextCursor"], "limit": 2},
    )
    assert [message["content"] for message in second.json()["messages"]] == ["第2条"]
    assert second.json()["hasMore"] is False

    unknown = client.get("/api/conversations/nope/messages")
    assert unknown.status_code == 404


def test_run_creation_records_the_user_message() -> None:
    services, _store, _clock = _wire(runtime=FakeRuntime())
    client = _client()

    created = client.post("/api/agent/runs", json={"input": "教我二分查找"}).json()

    messages = services.conversations.list_messages(created["conversationId"]).to_wire()
    assert messages["messages"][0]["role"] == "user"
    assert messages["messages"][0]["content"] == "教我二分查找"


def test_dispatch_endpoint_refuses_without_confirmation() -> None:
    services, _store, _clock = _wire(runtime=FakeRuntime(mode="hang"))
    record = services.runs.create_run(
        conversation_id=services.conversations.create(title="t").id,
        user_input="x",
        runtime_kind="fake",
        config=default_profile().snapshot(),
    )
    services.runs.start_run(record.id, adapter=services.runtimes.get("fake"))
    client = _client()

    response = client.post(
        "/api/agent/actions/dispatch",
        json={
            "runId": record.id,
            # ``note.link`` stays unavailable on purpose (contracts §7.4), so it
            # is the write tool that still proves this refusal path.
            "toolName": "note.link",
            "commandId": "c1",
            "idempotencyKey": "k1",
            "payload": {"fromNoteId": "note-a", "toNoteId": "note-b"},
        },
    )

    assert response.status_code == 400
    assert _error(response)["code"] == "tool_not_allowed"
    assert _error(response)["reason"] == "dependency_not_ready"
    assert _error(response)["dependsOn"] == "W4-04"
    assert _error(response)["message"] == "本次运行策略不允许使用此工具。"


# ---------------------------------------------------------------------------
# W2-07: provider detail in the run view, paginated usage, profiles
# ---------------------------------------------------------------------------


def test_run_view_and_terminal_event_expose_the_gateway_status() -> None:
    runtime = FakeRuntime(
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.ERROR,
            error_code="AUTH_INVALID",
            error_message='401: {"message":"the API key is not enabled"}',
            provider_code="AUTH",
            http_status=401,
        )
    )
    _wire(runtime=runtime)
    client = _client()

    created = client.post("/api/agent/runs", json={"input": "ping"})
    run_id = created.json()["runId"]
    assert created.status_code == 202

    view = client.get(f"/api/agent/runs/{run_id}").json()
    assert view["state"] == "failed"
    assert view["errorCode"] == "AUTH_INVALID"
    assert view["httpStatus"] == 401
    assert view["providerCode"] == "AUTH"

    events = client.get(f"/api/agent/runs/{run_id}/events").json()["events"]
    terminal = [event for event in events if event["type"] == "terminal"]
    assert len(terminal) == 1
    payload = terminal[0]["payload"]
    assert payload["errorCode"] == "AUTH_INVALID"
    assert payload["httpStatus"] == 401
    assert payload["providerCode"] == "AUTH"


def test_usage_endpoint_is_paginated_and_reports_unknown() -> None:
    services, store, _clock = _wire(runtime=FakeRuntime())
    from app.services.agent.agent_store import ProviderCallRecord
    from datetime import UTC, datetime, timedelta

    start = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
    for index in range(3):
        store.record_provider_call(
            ProviderCallRecord(
                id=f"call-{index}",
                run_id="run-usage",
                provider_profile_id="profile-test",
                provider="magpie",
                model_id="opencode-go/deepseek-v4.1-flash",
                started_at=start + timedelta(seconds=index),
                ended_at=start + timedelta(seconds=index, milliseconds=10),
                status="completed",
                prompt_tokens=None if index == 2 else 5,
                completion_tokens=None if index == 2 else 5,
                total_tokens=None if index == 2 else 10,
                usage_source="unknown" if index == 2 else "provider",
                cost_estimate=None,
                cost_currency=None,
                price_version=None,
            )
        )
    # The endpoint checks that the run exists first; the store is the source.
    run = services.runs.create_run(
        conversation_id="conv-usage",
        user_input="x",
        runtime_kind="fake",
        config=default_profile().snapshot(),
        run_id="run-usage",
    )
    client = _client()

    first = client.get(f"/api/agent/runs/{run.id}/usage", params={"limit": 2}).json()
    assert [call["id"] for call in first["calls"]] == ["call-0", "call-1"]
    assert first["hasMore"] is True
    assert first["nextCursor"]
    # One unmeasured call keeps the run total unknown rather than partial.
    assert first["summary"]["promptTokens"] is None
    assert first["summary"]["partial"] is True

    second = client.get(
        f"/api/agent/runs/{run.id}/usage",
        params={"cursor": first["nextCursor"], "limit": 2},
    ).json()
    assert [call["id"] for call in second["calls"]] == ["call-2"]
    assert second["hasMore"] is False
    assert second["calls"][0]["usageSource"] == "unknown"
    assert second["calls"][0]["totalTokens"] is None
    assert second["calls"][0]["durationMs"] == 10


def test_profiles_endpoint_exposes_configuration_without_credentials() -> None:
    services, _store, _clock = _wire(runtime=FakeRuntime(), profile=False)
    from app.services.agent.usage_service import ProviderProfile

    services.profiles.register(
        ProviderProfile(
            profile_id="magpie-mac",
            provider="magpie",
            model_id="opencode-go/deepseek-v4.1-flash",
            base_url="http://192.168.1.173:3425/v1",
            protocol="openai-compatible",
            api_key_env="MAGPIE_GATEWAY_KEY",
            credential_ref="secret://magpie/gateway",
        )
    )
    client = _client()

    body = client.get("/api/agent/profiles").json()

    assert len(body["profiles"]) == 1
    entry = body["profiles"][0]
    assert entry["provider"] == "magpie"
    assert entry["modelId"] == "opencode-go/deepseek-v4.1-flash"
    assert entry["baseUrl"] == "http://192.168.1.173:3425/v1"
    assert entry["apiKeyEnv"] == "MAGPIE_GATEWAY_KEY"
    assert entry["hasCredentialRef"] is True
    serialized = json.dumps(body)
    assert "sk-" not in serialized
    assert "secret://magpie/gateway" not in serialized  # only a boolean is exposed


# ---------------------------------------------------------------------------
# P0-F: the three readiness facts are reported separately, and a 503 says which
# one is missing. Today "no runtime is wired" and "no credential" are both
# 503 MODEL_NOT_CONFIGURED with no machine-readable difference, so the UI can
# only guess (and guesses "ready" as soon as a key exists).
# ---------------------------------------------------------------------------


def _isolate_desktop_config(tmp_path: Path, monkeypatch, *, api_key: str | None):
    """Point the desktop config at a temp file so no real key is ever read."""

    from app.services import config_dir

    # One patch: desktop_config_service reads CONFIG_DIR and config_file()
    # through config_dir at call time, so a frozen copy can no longer leak.
    monkeypatch.setattr(config_dir, "CONFIG_DIR", tmp_path)
    config_file = tmp_path / "config.json"
    if api_key is not None:
        config_file.write_text(
            json.dumps(
                {
                    "llm": {
                        "provider": "deepseek",
                        "api_key": api_key,
                        "base_url": "https://api.example.invalid",
                        "model": "fake-model",
                        "enabled": True,
                    },
                    "backend_port": 8010,
                }
            ),
            encoding="utf-8",
        )
    return config_file


FAKE_KEY = "sk-fake-for-tests-only"


def _wire_persisted(tmp_path: Path, monkeypatch, *, runtime: FakeRuntime | None):
    """Compose against a real provider row: the credential fact needs one.

    The capability endpoint answers ``credential_configured`` from the provider a
    run would use, so an injected registry profile with no stored provider is
    honestly *not* configured. This helper creates the row through the API.
    """

    _isolate_desktop_config(tmp_path, monkeypatch, api_key=None)
    # The provider service resolves its credential directory from ``Path.home``;
    # keep the fake key out of the developer's real profile (review L4).
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    database.init_database(tmp_path / "index" / "zhifan.sqlite3")
    services, store, clock = _wire(
        runtime=runtime, profile=False, db_path=tmp_path / "index" / "zhifan.sqlite3"
    )
    services.providers._secret_dir = tmp_path / "agent-secrets"
    created = _client().post(
        "/api/agent/providers",
        json={
            "name": "alpha",
            "kind": "api_key",
            "protocol": "openai-compatible",
            "baseUrl": "https://alpha.example.invalid/v1",
            "models": [{"id": "fake-model"}],
            "currentModelId": "fake-model",
            "apiKey": FAKE_KEY,
        },
    )
    assert created.status_code == 201, created.text
    return services, store, clock


def test_capability_reports_all_three_facts_when_everything_is_wired(
    tmp_path: Path, monkeypatch
) -> None:
    _wire_persisted(tmp_path, monkeypatch, runtime=FakeRuntime())
    client = _client()

    body = client.get("/api/agent/capability").json()

    assert body["runtime_ready"] is True
    assert body["profile_ready"] is True
    assert body["credential_configured"] is True
    assert body["reason"] is None
    assert body["activeProviderId"] == "alpha"
    assert body["selectionReady"] is True


def test_capability_carries_the_desktop_config_status_it_replaced(
    tmp_path: Path, monkeypatch
) -> None:
    """#1226: the startup pair of reads becomes one.

    A page reads `GET /agent/capability` and `GET /desktop/config/status` at the
    same moment, and every consumer of one is a consumer of the other. The block
    is carried here, and it must be the *same* block the desktop endpoint
    answers - one projection, two callers, not two rules.
    """

    _wire_persisted(tmp_path, monkeypatch, runtime=FakeRuntime())
    client = _client()

    carried = client.get("/api/agent/capability").json()["desktopConfig"]
    standalone = desktop_config_service.project_status(
        desktop_llm_projection.current_llm()
    ).model_dump()

    assert carried == standalone
    assert set(carried) == {
        "configured",
        "provider",
        "has_api_key",
        "base_url",
        "model",
        "llm_enabled",
        "state",
        "last_test_message",
    }


def test_capability_separates_missing_runtime_from_missing_credential(
    tmp_path: Path, monkeypatch
) -> None:
    _wire_persisted(tmp_path, monkeypatch, runtime=None)
    client = _client()

    body = client.get("/api/agent/capability").json()

    # The provider has a readable key, and the panel still must not offer to send.
    assert body["credential_configured"] is True
    assert body["runtime_ready"] is False
    assert body["reason"] == "no_runtime"


def test_capability_reports_missing_credential_while_runtime_is_wired(
    tmp_path: Path, monkeypatch
) -> None:
    _isolate_desktop_config(tmp_path, monkeypatch, api_key=None)
    _wire(runtime=FakeRuntime(), profile=True)
    client = _client()

    body = client.get("/api/agent/capability").json()

    assert body["runtime_ready"] is True
    assert body["profile_ready"] is True
    assert body["credential_configured"] is False
    assert body["reason"] == "no_credential"


def test_capability_reports_missing_profile_while_runtime_and_key_exist(
    tmp_path: Path, monkeypatch
) -> None:
    _isolate_desktop_config(tmp_path, monkeypatch, api_key=FAKE_KEY)
    _wire(runtime=FakeRuntime(), profile=False)
    client = _client()

    body = client.get("/api/agent/capability").json()

    assert body["runtime_ready"] is True
    assert body["profile_ready"] is False
    assert body["reason"] == "no_profile"


def test_capability_is_read_only_and_never_creates_a_run(
    tmp_path: Path, monkeypatch
) -> None:
    _isolate_desktop_config(tmp_path, monkeypatch, api_key=FAKE_KEY)
    _services, store, _clock = _wire(runtime=FakeRuntime(), profile=True)
    client = _client()

    first = client.get("/api/agent/capability")
    second = client.get("/api/agent/capability")

    assert first.status_code == 200
    assert second.status_code == 200
    assert store.list_runs_in_states(frozenset({"queued", "running", "completed"})) == []


def test_capability_reports_not_ready_when_nothing_is_wired(
    tmp_path: Path, monkeypatch
) -> None:
    _isolate_desktop_config(tmp_path, monkeypatch, api_key=FAKE_KEY)
    wiring.reset()
    client = _client()

    response = client.get("/api/agent/capability")

    assert response.status_code == 200
    body = response.json()
    assert body["runtime_ready"] is False
    assert body["profile_ready"] is False
    assert body["reason"] == "no_runtime"


def test_run_without_runtime_marks_the_missing_runtime_not_the_credential(
    tmp_path: Path, monkeypatch
) -> None:
    _isolate_desktop_config(tmp_path, monkeypatch, api_key=FAKE_KEY)
    _wire(runtime=None, profile=True)
    client = _client()

    response = client.post("/api/agent/runs", json={"input": "教我二分查找"})

    assert response.status_code == 503
    detail = _error(response)
    # The frozen code table is unchanged; the body carries the distinction.
    assert detail["code"] == "MODEL_NOT_CONFIGURED"
    assert detail["reason"] == "no_runtime"


def test_run_without_profile_marks_no_profile_not_a_runtime_gap(
    tmp_path: Path, monkeypatch
) -> None:
    _isolate_desktop_config(tmp_path, monkeypatch, api_key=FAKE_KEY)
    _wire(runtime=FakeRuntime(), profile=False)
    client = _client()

    response = client.post("/api/agent/runs", json={"input": "教我二分查找"})

    assert response.status_code == 503
    detail = _error(response)
    assert detail["code"] == "MODEL_NOT_CONFIGURED"
    assert detail["reason"] == "no_profile"


def test_cancel_unknown_run_is_404_not_500() -> None:
    _wire(runtime=FakeRuntime())
    client = _client()

    response = client.post("/api/agent/runs/run_missing/cancel", json={"reason": "user"})

    assert response.status_code == 404
    assert _error(response)["code"] == "RESOURCE_NOT_FOUND"
