"""Native read authorization regressions at the run and tool boundaries."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.main import app
from app.services.agent import wiring
from app.services.agent.action_dispatcher import ToolPolicyDenied, WriteCommand
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.learning_context import MaterialContext
from app.services.agent.native_runtime import NativeOpenAIRuntime
from app.services.agent.policy_snapshot import UNIT_READ_TOOL, ToolPolicyReason
from app.services.agent.tools import ToolCatalog, ToolContext, ToolRisk, build_default_catalog
from app.storage import database
from tests.agent_support import default_profile, make_services
from tests.test_agent_native_runtime import (
    FakeCredentials,
    FakeHttpClientFactory,
    FakeResponse,
    _wait_terminal,
)
from tests.test_document_reading import fixed_input, upload_and_units

READ_TOOLS = {
    "document.list",
    UNIT_READ_TOOL,
    "document.chunk_sources",
    "document.search",
    "review.queue",
    "review.task",
}
PROFILE = default_profile(
    base_url="https://provider.example.invalid/v1",
    protocol="openai-compatible",
    credential_ref="secret:agent/profile-test",
)


def _text_reply(*_args):
    return FakeResponse(200, {"choices": [{"message": {"content": "本地测试回复"}}]})


def _provider_for_tool(arguments):
    def reply(_url, _headers, request):
        if request["messages"][-1]["role"] == "tool":
            return _text_reply()
        return FakeResponse(200, {"choices": [{"message": {"tool_calls": [{
            "id": "read-1",
            "type": "function",
            "function": {"name": "document_read_unit", "arguments": json.dumps(arguments)},
        }]}}]})

    return FakeHttpClientFactory(reply)


def _native_services(db_path, provider, *, catalog=None):
    catalog = catalog or build_default_catalog()
    native = NativeOpenAIRuntime(
        providers=FakeCredentials(),
        catalog=catalog,
        context=ToolContext(db_path=db_path),
        http_client=provider,
    )
    services, _store, _clock = make_services(
        runtime=native, profile=PROFILE, catalog=catalog, db_path=db_path,
    )
    return wiring.configure(services)


def _tool_names(provider):
    return {tool["function"]["name"] for tool in provider.requests[0]["json"].get("tools", [])}


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


@pytest.fixture()
def native_default_run(tmp_path):
    provider = FakeHttpClientFactory(_text_reply)
    db_path = tmp_path / "absent" / "zhifan.sqlite3"
    services = _native_services(db_path, provider)
    api = FastAPI()
    api.include_router(agent_api.router, prefix="/api")
    with TestClient(api) as client:
        response = client.post("/api/agent/runs", json={"input": "普通对话"})
        assert response.status_code == 202, response.text
        body = response.json()
        run = _wait_terminal(services.runs, body["runId"])
    assert not db_path.exists()
    return run, body, provider


def test_read_tool_inventory_is_the_declared_contract():
    assert READ_TOOLS <= {
        spec.name for spec in build_default_catalog().all() if spec.risk is ToolRisk.READ
    }


def test_default_native_run_policy_rejects_every_read_tool(native_default_run):
    _, body, _ = native_default_run
    decisions = {decision["tool"]: decision for decision in body["toolPolicy"]["decisions"]}
    assert READ_TOOLS <= decisions.keys()
    assert all(decisions[name]["allowed"] is False for name in READ_TOOLS)


def test_default_native_wire_exposes_no_read_tool(native_default_run):
    _, _, provider = native_default_run
    assert _tool_names(provider).isdisjoint({name.replace(".", "_") for name in READ_TOOLS})


def test_default_native_run_completes_on_plain_text_and_keeps_artifact_write(native_default_run):
    run, _, provider = native_default_run
    assert run.state == "completed"
    # Native note writes are offered as *proposals* only (their handler does not
    # run before the user confirms), so they are part of the wire surface.
    assert _tool_names(provider) == {
        "activate_skill",
        "artifact_create",
        "note_create",
        "note_patch",
    }


@pytest.fixture()
def material():
    return MaterialContext(
        document_id="approved-document", learning_unit_id="approved-unit",
        content_revision_id="revision-approved", document_title="示例资料",
        unit_title="示例单元", excerpt="已确认的摘录", char_count=6,
        truncated=True, unit_status="RESOLVED",
    )


def test_selected_material_alone_does_not_authorize_a_read(tmp_path, material):
    services, _, _ = make_services(catalog=build_default_catalog(), db_path=tmp_path / "unused")
    run = services.runs.create_run(
        conversation_id="selection-only", user_input="test", runtime_kind="native", config=PROFILE.snapshot(),
        context={"learningContext": {"material": material.to_wire()}},
    )
    policy = services.runs.tool_policy_for(run.id)
    assert policy is not None
    assert policy.authorized_material is None
    assert policy.decision_for(UNIT_READ_TOOL).reason is ToolPolicyReason.OUTSIDE_READ_SCOPE


def test_explicitly_empty_selection_is_expressible_and_yields_no_tools(tmp_path, material):
    services, _, _ = make_services(catalog=build_default_catalog(), db_path=tmp_path / "unused")
    run = services.runs.create_run(
        conversation_id="empty-tools", user_input="test", runtime_kind="native", config=PROFILE.snapshot(),
        selected_tools=(), authorized_material=material,
    )
    policy = services.runs.tool_policy_for(run.id)
    assert policy is not None
    assert policy.allowed_tools == frozenset()


def test_native_reads_exactly_the_server_confirmed_excerpt(tmp_path, monkeypatch):
    root = tmp_path / "data"
    db_path = root / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    # The real document endpoints create a traceable material revision. The
    # TestClient is used without lifespan so it does not replace the test runtime.
    client = TestClient(app)
    document_id, units = upload_and_units(client, fixed_input(tmp_path, "md"))
    unit_id = units[0].id
    provider = _provider_for_tool({"documentId": document_id, "unitId": unit_id})
    services = _native_services(db_path, provider)
    preview_response = client.get("/api/agent/learning-context", params={
        "documentId": document_id, "learningUnitId": unit_id,
    })
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()
    stale_stamp = {**preview["stamp"], "materialFingerprint": "stale"}
    rejected = client.post("/api/agent/runs", json={"input": "test", "context": stale_stamp})
    assert rejected.status_code == 409
    assert provider.requests == []

    accepted = client.post("/api/agent/runs", json={"input": "test", "context": preview["stamp"]})
    assert accepted.status_code == 202, accepted.text
    body = accepted.json()
    run = _wait_terminal(services.runs, body["runId"])
    assert run.state == "completed", run.error_message
    read_decisions = {
        decision["tool"] for decision in body["toolPolicy"]["decisions"]
        if decision["allowed"] and decision["tool"] in READ_TOOLS
    }
    assert read_decisions == {UNIT_READ_TOOL}
    assert _tool_names(provider) == {
        "activate_skill",
        "document_read_unit",
        "artifact_create",
        "note_create",
        "note_patch",
    }
    messages = provider.requests[1]["json"]["messages"]
    assert json.loads(messages[-1]["content"]) == {"unit": preview["material"]}
    client.close()


@pytest.mark.parametrize("arguments", [
    {"documentId": "other-document", "unitId": "approved-unit"},
    {"documentId": "approved-document", "unitId": "other-unit"},
    {"documentId": "approved-document", "unitId": "approved-unit", "contentRevisionId": "other"},
])
def test_native_and_dispatcher_refuse_out_of_scope_inputs_before_handler(tmp_path, material, arguments):
    calls = []

    def record_call(*args):
        calls.append(args)
        raise AssertionError("read handler was invoked for an unapproved scope")

    catalog = ToolCatalog([
        replace(spec, handler=record_call) if spec.name == UNIT_READ_TOOL else spec
        for spec in build_default_catalog().all()
    ])
    provider = _provider_for_tool(arguments)
    db_path = tmp_path / "absent" / "zhifan.sqlite3"
    services = _native_services(db_path, provider, catalog=catalog)
    runs = services.runs
    conversation = services.conversations.create(title="Native scope")
    run = runs.create_run(
        conversation_id=conversation.id, user_input="test", runtime_kind="native", config=PROFILE.snapshot(),
        authorized_material=material,
    )
    runs.start_run(run.id, adapter=services.runtimes.get("native"))
    settled = _wait_terminal(runs, run.id)
    assert settled.state == "completed", settled.error_message
    tool_result = next(event for event in services.store.list_events(run.id) if event.type == "tool_result")
    assert tool_result.payload["ok"] is False
    assert calls == []

    conversation = services.conversations.create(title="Dispatcher scope")
    run = runs.create_run(
        conversation_id=conversation.id, user_input="test", runtime_kind="native", config=PROFILE.snapshot(),
        authorized_material=material,
    )
    standing = FakeRuntime(mode="hang")
    runs.start_run(run.id, adapter=standing)
    try:
        with pytest.raises(ToolPolicyDenied) as denied:
            services.dispatcher.dispatch(
                run_id=run.id, tool_name=UNIT_READ_TOOL,
                command=WriteCommand(command_id="read", idempotency_key="read", payload=arguments),
            )
        assert denied.value.detail["reason"] == ToolPolicyReason.OUTSIDE_READ_SCOPE
        assert calls == []
    finally:
        runs.cancel(run.id)
    assert not db_path.exists()
