"""Agent API: 202 run creation, paged events, cancel, confirm/reject, messages."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services.agent import wiring
from app.services.agent.fake_runtime import FakeRuntime, text, tool_result
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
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
    from app.services.agent.tool_catalog import (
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

    confirmed = client.post(f"/api/agent/actions/{first.id}/confirm")
    assert confirmed.status_code == 200
    body = confirmed.json()
    assert body["actionId"] == first.id
    assert body["authorizationRef"]
    assert body["scope"]["fingerprint"] == first.fingerprint

    rejected = client.post(f"/api/agent/actions/{second.id}/reject", json={})
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    # A rejected proposal cannot be confirmed afterwards.
    refused = client.post(f"/api/agent/actions/{second.id}/confirm")
    assert refused.status_code == 409
    assert _error(refused)["code"] == "STALE_CONTEXT"

    missing = client.post("/api/agent/actions/nope/confirm")
    assert missing.status_code == 404
    assert _error(missing)["code"] == "RESOURCE_NOT_FOUND"


def test_proposing_an_unavailable_write_tool_is_refused() -> None:
    services, _store, _clock = _wire(runtime=FakeRuntime(mode="hang"))
    record = services.runs.create_run(
        conversation_id=services.conversations.create(title="t").id,
        user_input="写笔记",
        runtime_kind="fake",
        config=default_profile().snapshot(),
    )
    services.runs.start_run(record.id, adapter=services.runtimes.get("fake"))
    from app.services.agent.action_dispatcher import WriteCommand
    from app.services.agent.tool_catalog import ToolNotAllowed

    with pytest.raises(ToolNotAllowed) as excinfo:
        services.dispatcher.propose(
            run_id=record.id,
            tool_name="note.create",
            command=WriteCommand(
                command_id="c1", idempotency_key="k1", payload={"title": "t"}
            ),
        )
    assert excinfo.value.detail["dependsOn"] == "W4-01"


def test_tools_endpoint_reports_availability_honestly() -> None:
    _wire(runtime=FakeRuntime())
    client = _client()

    response = client.get("/api/agent/tools")

    assert response.status_code == 200
    tools = {tool["name"]: tool for tool in response.json()["tools"]}
    assert tools["document.list"]["available"] is True
    assert tools["note.create"]["available"] is False
    assert tools["note.create"]["dependsOn"] == "W4-01"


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
            "toolName": "note.create",
            "commandId": "c1",
            "idempotencyKey": "k1",
            "payload": {"title": "t", "body": "b"},
        },
    )

    assert response.status_code == 400
    assert _error(response)["code"] == "MODEL_CAPABILITY_UNSUPPORTED"
