"""#1226: two reads split by when the workbench needs them.

The first read returns a thread bundle and, on a checked cache miss, the
explainer owner's verdict. Only the pane downloads a saved explanation.
Auxiliary facts arrive after the first screen.

Neither read writes rows or needs a model. Existing endpoints remain the source
of each fact, and these tests compare each payload field by field against them.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import (
    interactive_explainer_service as explainer,
    model_access,
    study_thread_service,
)
from app.services.agent import learning_context as agent_learning_context, wiring
from app.storage import database
from tests.support.database_bytes import checkpointed_bytes

FIXED_NOW = "2026-01-02T03:04:05+00:00"

EXPLANATION = {
    "title": "分层模型",
    "summaryMarkdown": "## 分层模型\n\n每一层只依赖下一层提供的服务。",
    "complexity": "static_card",
    "steps": [
        {"label": "分层", "text": "网络分层把通信问题拆成若干层。", "page": None},
    ],
}

PACK = {
    "hint": "先回想分层模型。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "每一层只依赖下一层提供的服务。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": True,
                    "explanation": "原文写明每一层只依赖下一层提供的服务。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": False,
                    "explanation": "与原文相反。",
                },
            ],
            "noteTakeaway": "每一层只依赖下一层提供的服务。",
        },
        {
            "kind": "single_choice",
            "prompt": "分层模型让每一层关心什么？",
            "options": [
                {
                    "key": "A",
                    "label": "自己提供的服务与下一层的接口",
                    "isCorrect": True,
                    "explanation": "原文写明每一层只关心自己提供的服务与下一层的接口。",
                },
                {
                    "key": "B",
                    "label": "所有层的内部实现",
                    "isCorrect": False,
                    "explanation": "原文强调层与层之间的接口。",
                },
                {
                    "key": "C",
                    "label": "与下层完全无关",
                    "isCorrect": False,
                    "explanation": "原文写明每一层依赖下一层提供的服务。",
                },
            ],
            "noteTakeaway": "每一层只关心自己提供的服务与下一层的接口。",
        },
    ],
}

MARKDOWN = (
    "# 分层模型\n\n"
    "网络分层把通信问题拆成若干可独立演进的层。每一层只依赖下一层提供的服务。\n\n"
    "分层模型让每一层只关心自己提供的服务与下一层的接口。\n"
)


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    database.init_database(db_path)
    # Both the legacy bundle and the bootstrap freeze the same due projection.
    monkeypatch.setattr("app.services.study_thread_bundle.now_iso", lambda: FIXED_NOW)
    return db_path


@pytest.fixture()
def client(isolated: Path) -> TestClient:
    assert isolated.exists()
    wiring.reset()
    with TestClient(app) as test_client:
        yield test_client
    wiring.reset()


class _ScriptedModel:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
        del question, context, kwargs
        return json.dumps(self.payload, ensure_ascii=False)


def _refuse_model(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise(**_kwargs):
        raise model_access.ModelUnavailable("no_profile")

    monkeypatch.setattr(model_access, "require_client", _raise)


def _create_thread(client: TestClient) -> str:
    response = client.post(
        "/api/study-threads",
        json={"idempotencyKey": "bootstrap-create", "problemStatement": "理解网络分层"},
    )
    assert response.status_code == 201, response.text
    return response.json()["bundle"]["thread"]["id"]


def _seal_objective(client: TestClient, thread_id: str) -> str:
    response = client.post(
        f"/api/study-threads/{thread_id}/objectives",
        json={
            "idempotencyKey": "bootstrap-objective",
            "actionText": "说明网络分层",
            "contentText": "能说出每一层的职责",
            "criterion": {
                "type": "retrieval_text_set_v1",
                "responseMode": "text",
                "completion": "all_required",
                "requiredElements": [
                    {"id": "r1", "acceptedTexts": ["每一层只依赖下一层提供的服务"]}
                ],
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["objectiveVersion"]["id"]


def _open_source_thread(client: TestClient) -> tuple[str, str, str]:
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("bootstrap.md", MARKDOWN.encode("utf-8"), "text/markdown")},
    )
    assert upload.status_code == 200, upload.text
    document_id = upload.json()["documentId"]
    organized = client.post(
        f"/api/documents/{document_id}/generate-learning-units", json={}
    )
    assert organized.status_code == 200, organized.text
    units = organized.json()["units"]
    assert units, organized.text
    unit = units[0]
    opened = client.post(
        "/api/study-threads/open-unit",
        json={
            "idempotencyKey": "bootstrap-open-unit",
            "problemStatement": unit["title"],
            "title": unit["title"],
            "sourceRef": {
                "documentId": document_id,
                "learningUnitId": unit["id"],
            },
        },
    )
    assert opened.status_code == 201, opened.text
    thread_id = opened.json()["bundle"]["thread"]["id"]
    return thread_id, document_id, unit["id"]


def _get(client: TestClient, path: str) -> dict:
    response = client.get(path)
    assert response.status_code == 200, response.text
    return response.json()


def test_bootstrap_answers_the_first_screen_without_model_and_without_writes(
    client: TestClient, isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed model check cannot block the thread or change its bundle."""
    _refuse_model(monkeypatch)
    thread_id = _create_thread(client)

    before = checkpointed_bytes(isolated)
    response = client.get(f"/api/study-threads/{thread_id}/bootstrap")
    after = checkpointed_bytes(isolated)
    assert response.status_code == 200, response.text
    assert before == after
    data = response.json()

    assert data["threadId"] == thread_id
    assert data["threadRevision"] == 1
    assert data["bundle"] == _get(client, f"/api/study-threads/{thread_id}")
    assert data.keys() == {"threadId", "threadRevision", "bundle", "explainerMiss"}
    assert data["explainerMiss"]["error"]["reason"] == "no_profile"

    for absent in (
        "explainer",
        "release",
        "sourceRecovery",
        "practicePack",
        "practiceQuestions",
        "sourceReading",
        "objective",
        "threads",
        "workspaceSnapshot",
        "conversation",
        "learningContext",
        "workspaceProjection",
        "workspaceStamp",
        "projectionVersion",
        "workspaceRevision",
    ):
        assert absent not in data, absent


def test_bootstrap_reuses_the_explainer_miss_without_a_second_lookup(
    client: TestClient, isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id, _, _ = _open_source_thread(client)
    _refuse_model(monkeypatch)
    original = explainer.get_unit_explanation
    calls = []

    def counted(**kwargs):
        calls.append(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(explainer, "get_unit_explanation", counted)
    before = checkpointed_bytes(isolated)
    data = _get(client, f"/api/study-threads/{thread_id}/bootstrap")
    assert before == checkpointed_bytes(isolated)
    assert len(calls) == 1
    assert data["explainerMiss"] == {
        "status": "model_unavailable",
        "error": model_access.ModelUnavailable("no_profile").body(),
    }
    assert "explainer" not in data
    assert data["bundle"] == _get(client, f"/api/study-threads/{thread_id}")


def test_bootstrap_distinguishes_a_checked_miss_from_a_binding_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id, _, _ = _open_source_thread(client)
    path = f"/api/study-threads/{thread_id}/bootstrap"
    monkeypatch.setattr(model_access, "require_client", lambda: (object(), "unused"))
    assert _get(client, path)["explainerMiss"] == {"status": "missing"}

    def stale(**_kwargs):
        raise explainer.ExplainerError("SCOPE_SUPERSEDED", "来源已失效", 409)

    monkeypatch.setattr(explainer, "get_unit_explanation", stale)
    assert "explainerMiss" not in _get(client, path)


def test_entry_extras_carry_each_owner_read_on_a_source_thread(
    client: TestClient, isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id, document_id, unit_id = _open_source_thread(client)

    model = _ScriptedModel(EXPLANATION)
    monkeypatch.setattr(
        model_access, "require_client", lambda **_kwargs: (model, "fake")
    )
    generated = explainer.get_or_generate_unit_explanation(
        study_thread_id=thread_id, db_path=isolated
    )
    assert generated["status"] == "generated"
    monkeypatch.setattr(
        study_thread_service,
        "_pack_model_generation",
        lambda _snapshot, **_kwargs: json.loads(json.dumps(PACK)),
    )
    packed = study_thread_service.generate_structured_practice_pack(
        thread_id, db_path=isolated
    )
    assert packed["status"] == "applied"

    # Neither read may ask for a model even when a provider is absent.
    def _forbidden(**_kwargs):
        raise AssertionError("entry reads must not call the model")

    monkeypatch.setattr(model_access, "require_client", _forbidden)

    before = checkpointed_bytes(isolated)
    extras = client.get(
        f"/api/study-threads/{thread_id}/entry-extras", params={"thread_limit": 20}
    )
    bootstrap = client.get(f"/api/study-threads/{thread_id}/bootstrap")
    after = checkpointed_bytes(isolated)
    assert extras.status_code == 200, extras.text
    assert bootstrap.status_code == 200, bootstrap.text
    assert "explainerMiss" not in bootstrap.json()
    assert "explainer" not in bootstrap.json()
    assert before == after
    data = extras.json()

    assert data["threadId"] == thread_id
    assert data["sourceRecovery"] == _get(
        client, f"/api/study-threads/{thread_id}/source-recovery"
    )
    assert data["practicePack"] == _get(
        client, f"/api/study-threads/{thread_id}/practice-pack"
    )
    assert data["practiceQuestions"] == _get(
        client, f"/api/study-threads/{thread_id}/practice-questions"
    )
    assert data["sourceReading"] == _get(
        client,
        f"/api/documents/{document_id}/learning-units/{unit_id}/reading",
    )
    assert data["release"] == _get(
        client, f"/api/learning-units/{unit_id}/release"
    )
    assert data["objective"] is None
    assert data["threads"] == _get(client, "/api/study-threads?limit=20")
    assert data["workspaceSnapshot"] == _get(
        client, "/api/workspaces/workspace_local/snapshot"
    )


@pytest.fixture()
def wired_agent(isolated: Path):
    """Wire the process-wide Agent composition the conversation endpoints use."""

    from app.services.agent import wiring
    from app.services.agent.wiring import build_services
    from app.services.agent_store_sqlite import build_store

    wiring.reset()
    # The transcript lives in the durable store, not the in-memory one: reading a
    # conversation only works for a thread whose rows are really persisted.
    services = build_services(store=build_store(isolated), db_path=isolated)
    wiring.configure(services)
    try:
        yield services
    finally:
        wiring.reset()


def test_entry_extras_carry_the_shell_reads_they_replace(
    client: TestClient, wired_agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Thread list, layout snapshot, transcript and coach preview in one read.

    Each slice is compared against the endpoint that owns it, so the aggregated
    payload cannot drift from the read it replaced. The coach preview is the one
    entry that is allowed to be `unavailable`: its own text says so, and the rest
    of the workbench stays readable either way.
    """

    del wired_agent
    class FrozenDateTime:
        @classmethod
        def now(cls, tz=None):
            del tz
            return datetime.fromisoformat(FIXED_NOW)

    monkeypatch.setattr(agent_learning_context, "datetime", FrozenDateTime)
    thread_id = _create_thread(client)
    data = _get(client, f"/api/study-threads/{thread_id}/entry-extras")
    bundle = _get(client, f"/api/study-threads/{thread_id}")
    conversation_id = bundle["thread"]["conversationId"]

    assert data["threads"] == _get(client, "/api/study-threads?limit=20")
    assert data["workspaceSnapshot"] == _get(
        client, "/api/workspaces/workspace_local/snapshot"
    )

    if conversation_id is None:
        assert data["conversation"] is None
    else:
        assert data["conversation"]["conversationId"] == conversation_id
        messages = _get(
            client, f"/api/conversations/{conversation_id}/messages?cursor=0&limit=200"
        )
        assert data["conversation"]["messages"] == messages["messages"]
        assert data["conversation"]["hasMore"] == messages["hasMore"]
        assert data["conversation"]["artifacts"] == _get(
            client, f"/api/conversations/{conversation_id}/artifacts"
        )["artifacts"]

    assert data["learningContext"]["status"] == "ready", data["learningContext"]
    assert data["learningContext"]["context"] == _get(
        client, f"/api/agent/learning-context?studyThreadId={thread_id}"
    )


def test_entry_extras_thread_limit_is_forwarded(client: TestClient) -> None:
    thread_id = _create_thread(client)
    response = client.get(
        f"/api/study-threads/{thread_id}/entry-extras", params={"thread_limit": 1}
    )
    assert response.status_code == 200, response.text
    assert response.json()["threads"] == _get(client, "/api/study-threads?limit=1")


def test_bootstrap_missing_thread_is_404(client: TestClient) -> None:
    response = client.get("/api/study-threads/thread-missing/bootstrap")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_bootstrap_checkpoint_limit_is_forwarded(client: TestClient) -> None:
    thread_id = _create_thread(client)
    response = client.get(
        f"/api/study-threads/{thread_id}/bootstrap", params={"checkpoint_limit": 1}
    )
    assert response.status_code == 200, response.text
    assert response.json()["bundle"] == _get(
        client, f"/api/study-threads/{thread_id}?checkpoint_limit=1"
    )


def test_bootstrap_reports_revision_conflict_when_thread_moves_mid_read(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A thread that moved while the payload was assembled is a refusal.

    The check is the thread's own revision, read again just before answering:
    the payload is a snapshot, so a write that landed inside the read window
    would otherwise be published as if it were current.
    """

    thread_id = _create_thread(client)
    original = __import__(
        "app.services.study_thread_service", fromlist=["get_thread_bundle"]
    ).get_thread_bundle

    def _moved(thread_id_arg: str, **kwargs):
        result = original(thread_id_arg, **kwargs)
        # The write lands after the bundle was read, before it is re-checked.
        return {**result, "thread": {**result["thread"], "revision": 999}}

    monkeypatch.setattr(
        "app.services.study_thread_service.get_thread_bundle", _moved
    )
    response = client.get(f"/api/study-threads/{thread_id}/bootstrap")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "WORKSPACE_PROJECTION_CONFLICT"
