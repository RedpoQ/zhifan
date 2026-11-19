"""Conversation history carries each conversation's own cards across a restart.

The product question: after a refresh (HTTP in the browser, IPC on the desktop)
can the panel reopen the card this conversation produced, without showing
another conversation's card and without replaying thousands of transcript rows?

Covered here:

* a settled run writes the artifact id into its assistant message refs, so the
  ordinary paged transcript is enough for cards produced after this change;
* the narrow ``/conversations/{id}/artifacts`` projection still finds a card from
  a database written **before** message refs existed (only ``run_events``);
* that projection is conversation-scoped, so two conversations with two cards
  never see each other's card, including after a process restart;
* an old card whose run is far outside the first transcript page is still found
  (restore must not depend on a fixed page window).
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services import artifact_service
from app.services.agent import wiring
from app.services.agent.agent_store import MessageRecord, RunRecord
from app.services.agent.conversation_service import ConversationService
from app.services.agent.fake_runtime import FakeRuntime, ScriptedEvent, text
from app.services.agent.runtime_adapter import EventType, FinishReason, RuntimeOutcome
from app.services.agent_store_sqlite import build_store
from app.storage import database
from tests.agent_support import default_profile, make_services


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


def _wire(db_path: Path, runtime=None):
    services, store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=runtime or FakeRuntime(),
        profile=default_profile(),
    )
    wiring.configure(services)
    return services, store


def _wait_settled(client: TestClient, run_id: str) -> dict:
    terminal = {"completed", "failed", "cancelled", "interrupted"}
    for _ in range(200):
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["state"] in terminal:
            return run
        time.sleep(0.02)
    raise AssertionError(f"run {run_id} did not settle")


def _create_artifact(db_path: Path, title: str) -> dict:
    document = [
        {
            "id": "el_1",
            "component": "markdown",
            "props": {"text": f"卡片正文：{title}"},
        }
    ]
    return artifact_service.create_artifact(
        kind="openui",
        title=title,
        document=document,
        raw=json.dumps(document, ensure_ascii=False),
        sources=[],
        catalog_version=1,
        schema_version=1,
        db_path=db_path,
    )


def _payload(artifact: dict) -> dict:
    return {
        "artifactId": artifact["artifactId"],
        "kind": artifact["kind"],
        "rendererKind": artifact["rendererKind"],
        "title": artifact["title"],
        "revision": artifact["revision"],
    }


class _ArtifactRuntime:
    """One adapter; each run emits the next artifact id and completes."""

    kind = "fake"

    def __init__(self, artifacts: list[dict]) -> None:
        self._artifacts = list(artifacts)
        self._runtime: FakeRuntime | None = None

    def start(self, request, callbacks):  # type: ignore[no-untyped-def]
        artifact = self._artifacts.pop(0)
        reply = f"已打开卡片：{artifact['title']}"
        runtime = FakeRuntime(
            script=[
                ScriptedEvent(EventType.ARTIFACT_READY, _payload(artifact)),
                # A retried/coalesced artifact event must not duplicate the ref.
                ScriptedEvent(EventType.ARTIFACT_READY, _payload(artifact)),
                text(reply),
            ],
            outcome=RuntimeOutcome(
                finish_reason=FinishReason.COMPLETED, final_response=reply
            ),
        )
        self._runtime = runtime
        return runtime.start(request, callbacks)

    def cancel(self, handle, *, reason: str) -> None:
        if self._runtime is not None:
            self._runtime.cancel(handle, reason=reason)

    def close(self, handle, *, timeout_seconds: float) -> None:
        if self._runtime is not None:
            self._runtime.close(handle, timeout_seconds=timeout_seconds)

    def is_alive(self, handle) -> bool:  # type: ignore[no-untyped-def]
        return self._runtime is not None and self._runtime.is_alive(handle)


def _artifact_refs(message: dict) -> list[str]:
    return [
        str(ref["artifactId"])
        for ref in message["refs"]
        if isinstance(ref, dict) and isinstance(ref.get("artifactId"), str)
    ]


def test_settled_run_message_refs_carry_the_artifact_once(tmp_path: Path) -> None:
    db_path = tmp_path / "zhifan.sqlite3"
    database.init_database(db_path)
    artifact = _create_artifact(db_path, "二分查找对比")
    _wire(db_path, runtime=_ArtifactRuntime([artifact]))
    client = _client()

    created = client.post("/api/agent/runs", json={"input": "给我一张对比卡"}).json()
    settled = _wait_settled(client, created["runId"])
    assert settled["state"] == "completed"

    messages = client.get(
        f"/api/conversations/{created['conversationId']}/messages"
    ).json()["messages"]
    assistant = next(row for row in messages if row["role"] == "assistant")
    assert _artifact_refs(assistant) == [artifact["artifactId"]]

    projected = client.get(
        f"/api/conversations/{created['conversationId']}/artifacts"
    ).json()["artifacts"]
    assert [ref["artifactId"] for ref in projected] == [artifact["artifactId"]]


def test_two_conversations_keep_their_cards_isolated_across_a_restart(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "zhifan.sqlite3"
    database.init_database(db_path)
    card_a = _create_artifact(db_path, "会话 A 的卡")
    card_b = _create_artifact(db_path, "会话 B 的卡")
    _wire(db_path, runtime=_ArtifactRuntime([card_a, card_b]))
    client = _client()

    run_a = client.post("/api/agent/runs", json={"input": "会话 A"}).json()
    run_b = client.post("/api/agent/runs", json={"input": "会话 B"}).json()
    assert run_a["conversationId"] != run_b["conversationId"]
    _wait_settled(client, run_a["runId"])
    _wait_settled(client, run_b["runId"])

    def read(client: TestClient) -> tuple[list[str], list[str], list[str], list[str]]:
        conv_a, conv_b = run_a["conversationId"], run_b["conversationId"]
        messages_a = client.get(f"/api/conversations/{conv_a}/messages").json()["messages"]
        messages_b = client.get(f"/api/conversations/{conv_b}/messages").json()["messages"]
        projected_a = client.get(f"/api/conversations/{conv_a}/artifacts").json()["artifacts"]
        projected_b = client.get(f"/api/conversations/{conv_b}/artifacts").json()["artifacts"]
        refs_a = [ref for row in messages_a for ref in _artifact_refs(row)]
        refs_b = [ref for row in messages_b for ref in _artifact_refs(row)]
        return (
            refs_a,
            refs_b,
            [ref["artifactId"] for ref in projected_a],
            [ref["artifactId"] for ref in projected_b],
        )

    refs_a, refs_b, ids_a, ids_b = read(client)
    assert refs_a == [card_a["artifactId"]] and ids_a == [card_a["artifactId"]]
    assert refs_b == [card_b["artifactId"]] and ids_b == [card_b["artifactId"]]

    # Restart: a fresh process composition over the same SQLite file.
    wiring.reset()
    _wire(db_path)
    restarted = _client()
    refs_a, refs_b, ids_a, ids_b = read(restarted)
    assert refs_a == [card_a["artifactId"]] and ids_a == [card_a["artifactId"]]
    assert refs_b == [card_b["artifactId"]] and ids_b == [card_b["artifactId"]]


def test_old_database_without_message_refs_recovers_from_run_events(
    tmp_path: Path,
) -> None:
    """A pre-ref database still has its run events; the projection must read them."""

    db_path = tmp_path / "zhifan.sqlite3"
    database.init_database(db_path)
    store = build_store(db_path)
    conversations = ConversationService(store)
    now = datetime.now(UTC)

    def seed(title: str, artifact_id: str) -> str:
        conversation = conversations.create(title=title)
        # Old shape: the transcript has no artifact ref at all.
        conversations.append(conversation.id, role="user", content=f"{title}：请出卡片")
        conversations.append(
            conversation.id,
            role="assistant",
            content=f"已为你生成{title}卡片。",
            refs=[{"kind": "agent_run", "runId": f"run_{conversation.id}", "state": "completed"}],
        )
        store.insert_run(
            RunRecord(
                id=f"run_{conversation.id}",
                conversation_id=conversation.id,
                state="running",
                runtime_kind="native",
                config={},
                user_input="请出卡片",
                created_at=now,
                updated_at=now,
            )
        )
        store.append_event(
            run_id=f"run_{conversation.id}",
            event_type=EventType.ARTIFACT_READY.value,
            timestamp=now,
            payload={
                "artifactId": artifact_id,
                "kind": "openui",
                "rendererKind": "openui",
                "title": title,
                "revision": 1,
            },
        )
        return conversation.id

    conv_a = seed("旧会话 A", "art_old_a")
    conv_b = seed("旧会话 B", "art_old_b")

    _wire(db_path)
    client = _client()

    messages_a = client.get(f"/api/conversations/{conv_a}/messages").json()["messages"]
    assert all(_artifact_refs(row) == [] for row in messages_a), "old rows have no refs"
    # Yet the run-event projection restores exactly this conversation's card.
    assert [
        ref["artifactId"]
        for ref in client.get(f"/api/conversations/{conv_a}/artifacts").json()["artifacts"]
    ] == ["art_old_a"]
    assert [
        ref["artifactId"]
        for ref in client.get(f"/api/conversations/{conv_b}/artifacts").json()["artifacts"]
    ] == ["art_old_b"]

    # A restart over the same file still reads those old events.
    wiring.reset()
    _wire(db_path)
    restarted = _client()
    assert [
        ref["artifactId"]
        for ref in restarted.get(
            f"/api/conversations/{conv_a}/artifacts"
        ).json()["artifacts"]
    ] == ["art_old_a"]


def test_projection_finds_an_old_card_beyond_the_first_transcript_page(
    tmp_path: Path,
) -> None:
    """The restore path must not depend on how deep the transcript pages go."""

    db_path = tmp_path / "zhifan.sqlite3"
    database.init_database(db_path)
    store = build_store(db_path)
    conversations = ConversationService(store)
    now = datetime.now(UTC)
    conversation = conversations.create(title="长会话")
    store.insert_run(
        RunRecord(
            id="run_early",
            conversation_id=conversation.id,
            state="running",
            runtime_kind="native",
            config={},
            user_input="最早的一问",
            created_at=now,
            updated_at=now,
        )
    )
    store.append_event(
        run_id="run_early",
        event_type=EventType.ARTIFACT_READY.value,
        timestamp=now,
        payload={"artifactId": "art_early", "kind": "openui", "rendererKind": "openui"},
    )
    # Put the card's run far outside the first page of the transcript.
    for index in range(260):
        store.append_message(
            MessageRecord(
                id=f"msg_{index}",
                conversation_id=conversation.id,
                seq=0,
                role="user",
                content=f"后续消息 {index}",
                created_at=now,
            )
        )

    _wire(db_path)
    client = _client()
    first_page = client.get(
        f"/api/conversations/{conversation.id}/messages", params={"limit": 50}
    ).json()
    assert first_page["hasMore"] is True
    assert all(_artifact_refs(row) == [] for row in first_page["messages"])

    projected = client.get(
        f"/api/conversations/{conversation.id}/artifacts"
    ).json()["artifacts"]
    assert [ref["artifactId"] for ref in projected] == ["art_early"]
