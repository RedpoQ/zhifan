"""The minimal Agent learning loop: continuity, persistence, context, boundaries.

Each test answers a question the product answer depends on, and would fail if the
corresponding behaviour regressed:

* does the second turn of one conversation reach the runtime prompt with the first
  turn's user **and** assistant messages, with the current question present once?
* is the assistant reply a durable row in ``messages`` (SQLite), so a refresh or a
  new process reopens the same conversation?
* can a run ever be ``completed`` while its reply is missing? (It must not: the
  reply commits with the terminal state, otherwise the run fails visibly.)
* do failed/cancelled replies stay labelled as such in the transcript and in the
  next prompt instead of reading as finished answers?
* is the prompt history bounded, turn-trimmed, and does it report what was
  dropped to both the model and the user?
* is the learning context resolved from stable ids only, previewed with the same
  bytes the run sends, and refused when goal/material changed after the preview?
* does a run without a goal or material keep working (materials are not a
  prerequisite for learning)?

The prompt is asserted through ``prompt.build_prompt`` - the exact function the
DSH adapter sends - while the subprocess wire shape stays covered by
``test_agent_dsh_runtime.py``.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services import activity_service, goal_intent_service, note_service
from app.services.agent import learning_context as context_module
from app.services.agent import wiring
from app.services.agent.agent_store import MessageRecord, RunRecord
from app.services.agent.conversation_service import (
    MAX_PROMPT_HISTORY_CHARS,
    MAX_PROMPT_HISTORY_MESSAGES,
    ConversationRunRecorder,
    ConversationService,
)
from app.services.agent.fake_runtime import FakeRuntime, ScriptedEvent, text
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.prompt import (
    PRODUCT_PERSONA,
    build_prompt,
    context_fingerprint,
    render_context_sections,
    render_prompt,
)
from app.services.agent.run_service import TRANSCRIPT_PERSIST_FAILED
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RuntimeOutcome,
)
from app.services.agent_store_sqlite import build_store
from app.services.teaching_activity_service import teaching_activity_id
from app.storage import database
from tests.agent_support import default_profile, make_services

COMPLETED_REPLY = "二分查找每次取中间元素比较。"
SECOND_REPLY = "第二轮的反馈：你的复述漏了区间收缩。"


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


class _HangSeries:
    """One adapter, a fresh hanging FakeRuntime per run (F3 needs active runs)."""

    kind = "fake"

    def __init__(self) -> None:
        self.start_requests = []
        self._runtimes: dict[str, FakeRuntime] = {}

    def start(self, request, callbacks):  # type: ignore[no-untyped-def]
        self.start_requests.append(request)
        runtime = FakeRuntime(mode="hang", script=[])
        self._runtimes[request.run_id] = runtime
        return runtime.start(request, callbacks)

    def cancel(self, handle, *, reason: str) -> None:
        runtime = self._runtimes.get(handle.run_id)
        if runtime is not None:
            runtime.cancel(handle, reason=reason)

    def close(self, handle, *, timeout_seconds: float) -> None:
        runtime = self._runtimes.get(handle.run_id)
        if runtime is not None:
            runtime.close(handle, timeout_seconds=timeout_seconds)

    def is_alive(self, handle) -> bool:  # type: ignore[no-untyped-def]
        runtime = self._runtimes.get(handle.run_id)
        return runtime is not None and runtime.is_alive(handle)


def wait_settled(client: TestClient, run_id: str) -> dict:
    terminal = {"completed", "failed", "cancelled", "interrupted"}
    for _ in range(200):
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["state"] in terminal:
            return run
        time.sleep(0.02)
    raise AssertionError(f"run {run_id} did not settle")


def _wire(*, store=None, runtime=None, db_path: Path | str = Path("agent-loop.sqlite3")):
    services, resolved_store, clock = make_services(
        store=store,
        db_path=db_path,
        runtime=runtime or FakeRuntime(),
        profile=default_profile(),
    )
    wiring.configure(services)
    return services, resolved_store, clock


class _RuntimeSeries:
    """One adapter, one fresh FakeRuntime per run (FakeRuntime serves one run).

    Replies are scripted per turn, so a test can drive a real multi-turn
    conversation through the API without a model.
    """

    kind = "fake"

    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
        self.start_requests = []
        self._current: FakeRuntime | None = None

    def start(self, request, callbacks):  # type: ignore[no-untyped-def]
        self.start_requests.append(request)
        reply = self._replies[min(len(self.start_requests) - 1, len(self._replies) - 1)]
        runtime = FakeRuntime(
            script=[ScriptedEvent(EventType.TEXT_DELTA, {"text": reply})],
            outcome=RuntimeOutcome(
                finish_reason=FinishReason.COMPLETED, final_response=reply
            ),
        )
        self._current = runtime
        return runtime.start(request, callbacks)

    def cancel(self, handle, *, reason: str) -> None:
        if self._current is not None:
            self._current.cancel(handle, reason=reason)

    def close(self, handle, *, timeout_seconds: float) -> None:
        if self._current is not None:
            self._current.close(handle, timeout_seconds=timeout_seconds)

    def is_alive(self, handle) -> bool:  # type: ignore[no-untyped-def]
        return self._current is not None and self._current.is_alive(handle)


# ---------------------------------------------------------------------------
# 1. Continuity: the same conversation carries ordered history into the prompt
# ---------------------------------------------------------------------------


def test_second_turn_reaches_the_prompt_with_the_first_turn_and_no_duplicate() -> None:
    runtime = _RuntimeSeries([COMPLETED_REPLY, SECOND_REPLY])
    _wire(runtime=runtime)
    client = _client()

    first = client.post("/api/agent/runs", json={"input": "第一问：二分查找是什么"}).json()
    second = client.post(
        "/api/agent/runs",
        json={"conversationId": first["conversationId"], "input": "第二问：我复述得对吗"},
    ).json()
    assert second["conversationId"] == first["conversationId"]

    turn_two = runtime.start_requests[1]
    assert [message["role"] for message in turn_two.conversation] == ["user", "assistant"]
    assert turn_two.conversation[0]["content"] == "第一问：二分查找是什么"
    assert COMPLETED_REPLY in turn_two.conversation[1]["content"]

    prompt = build_prompt(turn_two)
    assert prompt.count("第二问：我复述得对吗") == 1, "the current question appears once"
    assert prompt.index("第一问：二分查找是什么") < prompt.index("第二问：我复述得对吗")
    assert COMPLETED_REPLY in prompt, "the prior reply is in the prompt"
    # The bounded-history report reaches the UI as well.
    assert second["historyMessages"] == 2
    assert second["historyOmitted"] == 0


def test_explicit_new_conversation_isolates_history() -> None:
    runtime = _RuntimeSeries([COMPLETED_REPLY, SECOND_REPLY])
    _wire(runtime=runtime)
    client = _client()

    first = client.post("/api/agent/runs", json={"input": "第一问"}).json()
    other = client.post("/api/agent/runs", json={"input": "另一段对话的问题"}).json()
    assert other["conversationId"] != first["conversationId"]

    fresh = runtime.start_requests[1]
    assert fresh.conversation == (), "a new conversation starts with no history"
    assert fresh.context["history"]["messages"] == 0
    assert "第一问" not in build_prompt(fresh)


def test_unknown_conversation_is_refused_without_creating_a_run() -> None:
    _services, store, _clock = _wire(runtime=FakeRuntime())
    client = _client()

    response = client.post(
        "/api/agent/runs", json={"conversationId": "conv_missing", "input": "hi"}
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert store.list_runs_in_states(frozenset({"queued", "running"})) == []


# ---------------------------------------------------------------------------
# 2. Durable transcript: SQLite messages survive a new process/store
# ---------------------------------------------------------------------------


def _sqlite_services(tmp_path: Path):
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    store = build_store(db_path)
    services, _store, _clock = _wire(store=store, runtime=FakeRuntime(), db_path=db_path)
    return services, db_path


def test_assistant_reply_is_durable_and_survives_a_new_store(tmp_path: Path) -> None:
    _services, db_path = _sqlite_services(tmp_path)
    client = _client()

    created = client.post("/api/agent/runs", json={"input": "教我二分查找"}).json()
    assert created["state"] == "completed"

    # A brand new store and service graph: exactly what a restart does.
    restart = build_store(db_path)
    page = ConversationService(restart).list_messages(created["conversationId"])
    roles = [message.role for message in page.messages]
    assert roles == ["user", "assistant"]
    assistant = page.messages[1]
    assert assistant.content == "done"
    ref = next(ref for ref in assistant.refs if ref["kind"] == "agent_run")
    assert ref["runId"] == created["runId"]
    assert ref["state"] == "completed"
    # The run row itself is terminal in the reloaded store, not re-run.
    assert restart.get_run(created["runId"]).state == "completed"


def test_a_reply_that_cannot_be_stored_never_leaves_a_completed_run(
    tmp_path: Path,
) -> None:
    services, db_path = _sqlite_services(tmp_path)
    conversations = ConversationService(build_store(db_path))

    class BrokenRecorder(ConversationRunRecorder):
        def build_from_run(self, **kwargs):  # type: ignore[override]
            # A message for a conversation that does not exist: the SQLite FK
            # refuses it, so the settlement transaction rolls back.
            return MessageRecord(
                id="msg_broken",
                conversation_id="conv_does_not_exist",
                seq=0,
                role="assistant",
                content="这句写不进去",
                created_at=datetime.now(UTC),
            )

    services.runs._messages = BrokenRecorder()  # type: ignore[attr-defined]
    conversation = conversations.create(title="t")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="问",
        runtime_kind="fake",
        config=default_profile().snapshot(),
    )
    services.runs.start_run(record.id, adapter=services.runtimes.get("fake"))

    settled = services.runs.get_run(record.id)
    assert settled.state == "failed", "never claim completed without the reply"
    assert settled.error_code == TRANSCRIPT_PERSIST_FAILED
    assert settled.error_message and "没有完整保存" in settled.error_message
    assert conversations.list_messages(conversation.id).messages == ()


def test_a_failed_transcript_fallback_abandons_the_teaching_activity(
    tmp_path: Path,
) -> None:
    services, db_path = _sqlite_services(tmp_path)
    conversations = ConversationService(build_store(db_path))

    class BrokenRecorder(ConversationRunRecorder):
        def build_from_run(self, **kwargs):  # type: ignore[override]
            return MessageRecord(
                id="msg_broken_activity",
                conversation_id="conv_does_not_exist",
                seq=0,
                role="assistant",
                content="这句写不进去",
                created_at=datetime.now(UTC),
            )

    services.runs._messages = BrokenRecorder()  # type: ignore[attr-defined]
    conversation = conversations.create(title="t")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="问",
        runtime_kind="fake",
        config=default_profile().snapshot(),
    )
    services.teaching_activities.ensure(run_id=record.id)
    services.runs.start_run(record.id, adapter=services.runtimes.get("fake"))

    settled = services.runs.get_run(record.id)
    assert settled.state == "failed"
    assert settled.error_code == TRANSCRIPT_PERSIST_FAILED
    activity = activity_service.get_activity(
        teaching_activity_id(record.id), db_path=db_path
    )
    assert activity["status"] == "abandoned"
    assert activity["endedAt"] is not None


def test_store_commits_the_state_and_the_message_in_one_transaction(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    store = build_store(db_path)
    conversation = ConversationService(store).create(title="t")
    now = datetime.now(UTC)
    record = store.insert_run(
        RunRecord(
            id="run_atomic",
            conversation_id=conversation.id,
            state="running",
            runtime_kind="fake",
            config={},
            user_input="问",
            created_at=now,
            updated_at=now,
        )
    )
    failing = MessageRecord(
        id="msg_fk",
        conversation_id="conv_missing_tx",
        seq=0,
        role="assistant",
        content="写不进去",
        created_at=now,
    )
    with pytest.raises(Exception):
        store.settle_run(
            record.id,
            allowed_from=frozenset({"running"}),
            to_state="completed",
            now=now,
            fields={"finished_at": now},
            message=failing,
        )
    after = store.get_run(record.id)
    assert after is not None and after.state == "running", "the state rolled back too"
    assert store.list_messages(conversation.id) == []

    # The successful path writes both, and a second attempt cannot duplicate them.
    updated, stored = store.settle_run(
        record.id,
        allowed_from=frozenset({"running"}),
        to_state="completed",
        now=now,
        fields={"finished_at": now},
        message=MessageRecord(
            id="msg_ok",
            conversation_id=conversation.id,
            seq=0,
            role="assistant",
            content="答案",
            created_at=now,
        ),
    )
    assert updated is not None and updated.state == "completed"
    assert stored is not None and stored.seq == 1
    again, stored_again = store.settle_run(
        record.id,
        allowed_from=frozenset({"running"}),
        to_state="completed",
        now=now,
        fields={"finished_at": now},
        message=MessageRecord(
            id="msg_dup",
            conversation_id=conversation.id,
            seq=0,
            role="assistant",
            content="重复答案",
            created_at=now,
        ),
    )
    assert again is None and stored_again is None
    assert [message.content for message in store.list_messages(conversation.id)] == [
        "答案"
    ]


def test_store_settlement_is_atomic_under_concurrent_settlers(tmp_path: Path) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    store = build_store(db_path)
    conversation = ConversationService(store).create(title="t")
    now = datetime.now(UTC)
    record = store.insert_run(
        RunRecord(
            id="run_race",
            conversation_id=conversation.id,
            state="running",
            runtime_kind="fake",
            config={},
            user_input="问",
            created_at=now,
            updated_at=now,
        )
    )
    results: list[object] = []

    def settle(index: int) -> None:
        try:
            results.append(
                build_store(db_path).settle_run(
                    record.id,
                    allowed_from=frozenset({"running"}),
                    to_state="completed",
                    now=now,
                    fields={"finished_at": now},
                    message=MessageRecord(
                        id=f"msg_{index}",
                        conversation_id=conversation.id,
                        seq=0,
                        role="assistant",
                        content=f"答案{index}",
                        created_at=now,
                    ),
                )
            )
        except Exception as exc:  # noqa: BLE001 - surfaced through ``results``
            results.append(exc)

    threads = [threading.Thread(target=settle, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    winners = [result for result in results if isinstance(result, tuple) and result[0]]
    assert len(winners) == 1, "exactly one settlement wins"
    assert len(build_store(db_path).list_messages(conversation.id)) == 1


def test_cancelled_partial_reply_is_stored_and_labelled_incomplete() -> None:
    runtime = FakeRuntime(mode="hang", script=[text("这一句刚刚开始")])
    _wire(runtime=runtime)
    client = _client()

    created = client.post("/api/agent/runs", json={"input": "长问题"}).json()
    cancelled = client.post(f"/api/agent/runs/{created['runId']}/cancel", json={})
    assert cancelled.json()["state"] == "cancelled"

    page = client.get(f"/api/conversations/{created['conversationId']}/messages").json()[
        "messages"
    ]
    assert [message["role"] for message in page] == ["user", "assistant"]
    ref = next(ref for ref in page[1]["refs"] if ref["kind"] == "agent_run")
    assert ref["state"] == "cancelled", "a partial answer keeps its real state"

    # The next prompt must not present it as a finished answer.
    next_prompt = render_prompt(
        user_input="继续",
        history=(
            {
                "role": "assistant",
                "content": "这一句刚刚开始\n（这条回复在生成中被用户取消，内容不完整）",
            },
        ),
    )
    assert "内容不完整" in next_prompt


def test_an_empty_reply_is_not_a_completed_run() -> None:
    """``completed`` must always have a stored answer (F1).

    Nothing was streamed and the outcome has no text: there is no assistant
    message to commit, so the run cannot claim completion. It fails with an
    explicit code (``EMPTY_RESPONSE``) and the conversation stays usable.
    """

    runtime = FakeRuntime(
        script=[], outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED, final_response="")
    )
    _wire(runtime=runtime)
    client = _client()

    created = client.post("/api/agent/runs", json={"input": "空回复测试"}).json()
    settled = wait_settled(client, created["runId"])
    assert settled["state"] == "failed", "an empty reply must not be completed"
    assert settled["errorCode"] == "EMPTY_RESPONSE"
    assert settled["errorMessage"], "the user needs to be told what happened"
    rows = client.get(
        f"/api/conversations/{created['conversationId']}/messages"
    ).json()["messages"]
    assert [row["role"] for row in rows] == ["user"], "no fake empty assistant message"

    # The failure is terminal, so the user can simply send again.
    again = client.post(
        "/api/agent/runs",
        json={"conversationId": created["conversationId"], "input": "再试一次"},
    )
    assert again.status_code == 202, again.text


def test_a_cancelled_run_with_no_text_is_still_cancelled() -> None:
    """The empty-reply rule is about ``completed``, not about cancelling (F1)."""

    runtime = FakeRuntime(mode="hang", script=[])
    _wire(runtime=runtime)
    client = _client()

    created = client.post("/api/agent/runs", json={"input": "取消测试"}).json()
    cancelled = client.post(f"/api/agent/runs/{created['runId']}/cancel", json={}).json()
    assert cancelled["state"] == "cancelled"
    assert cancelled["errorCode"] is None


def test_a_conversation_refuses_a_second_active_run() -> None:
    """One conversation has at most one active run (F3).

    Two concurrent answers would take their message ``seq`` independently and the
    transcript would interleave as ``user A, user B, assistant B, assistant A``,
    which makes the next prompt attach answers to the wrong question. The refusal
    happens in the run owner, before any message is written.
    """

    runtime = _HangSeries()
    _wire(runtime=runtime)
    client = _client()

    first = client.post("/api/agent/runs", json={"input": "第一问"})
    assert first.status_code == 202
    conversation_id = first.json()["conversationId"]

    busy = client.post(
        "/api/agent/runs", json={"conversationId": conversation_id, "input": "第二问"}
    )
    assert busy.status_code == 409, busy.text
    detail = busy.json()["detail"]
    assert detail["code"] == "CONVERSATION_BUSY"
    # The panel needs the blocking run to offer "stop that run": a hung runtime
    # keeps the conversation busy until someone cancels it.
    assert detail["runId"] == first.json()["runId"]
    rows = client.get(f"/api/conversations/{conversation_id}/messages").json()["messages"]
    assert [row["content"] for row in rows] == ["第一问"], "the refused run wrote a message"

    client.post(f"/api/agent/runs/{first.json()['runId']}/cancel", json={})
    # After the first run is terminal the conversation is free again.
    next_run = client.post(
        "/api/agent/runs", json={"conversationId": conversation_id, "input": "第三问"}
    )
    assert next_run.status_code == 202, next_run.text


def test_sqlite_store_refuses_a_concurrent_second_run(tmp_path: Path) -> None:
    """The real SQLite file, two threads, one winner (F3).

    The in-memory store's lock would make this pass even if the SQLite check ran
    outside the insert's transaction. This test only has value against the file:
    with a "read, then insert" implementation both threads see no active run and
    both insert, so exactly one winner is the assertion that proves the check and
    the insert share one ``BEGIN IMMEDIATE``.
    """

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    runtime = _HangSeries()
    _wire(store=build_store(db_path), runtime=runtime, db_path=db_path)
    seed_client = _client()
    seed = seed_client.post("/api/agent/runs", json={"input": "起点"}).json()
    conversation_id = seed["conversationId"]
    seed_client.post(f"/api/agent/runs/{seed['runId']}/cancel", json={})
    before = len(
        seed_client.get(f"/api/conversations/{conversation_id}/messages").json()["messages"]
    )

    responses: list[tuple[int, dict]] = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def send(text: str) -> None:
        client = _client()
        barrier.wait(timeout=20)
        response = client.post(
            "/api/agent/runs", json={"conversationId": conversation_id, "input": text}
        )
        with lock:
            responses.append((response.status_code, response.json()))

    threads = [threading.Thread(target=send, args=(f"SQLite并发{index}",)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    statuses = sorted(status for status, _body in responses)
    assert statuses == [202, 409], f"expected exactly one winner, got {statuses}"
    refused = next(body for status, body in responses if status == 409)
    assert refused["detail"]["code"] == "CONVERSATION_BUSY"
    winner = next(body for status, body in responses if status == 202)
    assert refused["detail"]["runId"] == winner["runId"]

    rows = _client().get(
        f"/api/conversations/{conversation_id}/messages"
    ).json()["messages"]
    assert len(rows) == before + 1, "the refused send wrote a message row"
    _client().post(f"/api/agent/runs/{winner['runId']}/cancel", json={})


def test_concurrent_sends_to_one_conversation_have_exactly_one_winner() -> None:
    """The refusal is a store-level compare-and-set, not a UI-only guard (F3)."""

    runtime = _HangSeries()
    _wire(runtime=runtime)
    seed = _client().post("/api/agent/runs", json={"input": "起点"}).json()
    conversation_id = seed["conversationId"]
    _client().post(f"/api/agent/runs/{seed['runId']}/cancel", json={})
    before = len(
        _client().get(f"/api/conversations/{conversation_id}/messages").json()["messages"]
    )

    statuses: list[int] = []
    lock = threading.Lock()

    def send(text: str) -> None:
        response = _client().post(
            "/api/agent/runs", json={"conversationId": conversation_id, "input": text}
        )
        with lock:
            statuses.append(response.status_code)

    threads = [threading.Thread(target=send, args=(f"并发{index}",)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert sorted(statuses) == [202, 409], f"expected exactly one winner, got {statuses}"
    rows = _client().get(
        f"/api/conversations/{conversation_id}/messages"
    ).json()["messages"]
    assert len(rows) == before + 1, "the refused send wrote a message row"


# ---------------------------------------------------------------------------
# 3. Bounded history: turn-trimmed, reported, never an orphan fragment
# ---------------------------------------------------------------------------


def _fill(conversation_id: str, service: ConversationService, turns: int) -> None:
    for index in range(turns):
        service.append(conversation_id, role="user", content=f"问题{index:02d}")
        service.append(conversation_id, role="assistant", content=f"回答{index:02d}")


def test_history_is_bounded_by_turns_and_never_starts_with_an_assistant() -> None:
    service = ConversationService(MemoryAgentStore())
    conversation = service.create(title="长对话")
    _fill(conversation.id, service, 40)

    history = service.history_for_prompt(conversation.id)
    assert history.messages, "some history is always sent"
    assert len(history.messages) <= MAX_PROMPT_HISTORY_MESSAGES
    assert history.messages[0]["role"] == "user", "no orphan assistant fragment"
    assert sum(len(message["content"]) for message in history.messages) <= (
        MAX_PROMPT_HISTORY_CHARS
    )
    assert history.omitted > 0 and history.has_older
    assert history.messages[-1]["content"].startswith("回答39")

    report = history.to_wire()
    assert report["messages"] == len(history.messages)
    assert report["omitted"] == history.omitted
    assert report["hasOlder"] is True


def test_history_drops_an_orphan_assistant_window_instead_of_sending_it() -> None:
    service = ConversationService(MemoryAgentStore())
    conversation = service.create(title="t")
    service.append(conversation.id, role="assistant", content="没有问题的开场白")
    for index in range(3):
        service.append(conversation.id, role="user", content=f"问题{index}")
        service.append(conversation.id, role="assistant", content=f"回答{index}")

    history = service.history_for_prompt(conversation.id)
    assert history.messages[0]["role"] == "user"
    assert history.messages[0]["content"] == "问题0"
    assert all("没有问题的开场白" not in item["content"] for item in history.messages)


def test_history_budget_truncates_rather_than_exceeding_the_bound() -> None:
    service = ConversationService(MemoryAgentStore())
    conversation = service.create(title="t")
    service.append(conversation.id, role="user", content="短问题")
    service.append(conversation.id, role="assistant", content="长" * 9000)

    history = service.history_for_prompt(conversation.id)
    total = sum(len(message["content"]) for message in history.messages)
    assert total <= MAX_PROMPT_HISTORY_CHARS, "the stated bound is a real bound"
    assert history.truncated is True
    assert history.messages[0]["content"] == "短问题"


def test_incomplete_reply_state_reaches_the_next_prompt() -> None:
    service = ConversationService(MemoryAgentStore())
    conversation = service.create(title="t")
    service.append(conversation.id, role="user", content="讲一下")
    service.append(
        conversation.id,
        role="assistant",
        content="只有半句话",
        refs=({"kind": "agent_run", "runId": "r1", "state": "interrupted"},),
    )
    service.append(conversation.id, role="user", content="继续")
    history = service.history_for_prompt(conversation.id)
    incomplete = history.messages[1]
    assert incomplete["role"] == "assistant"
    assert "内容不完整" in incomplete["content"], "an interrupted reply is marked"


# ---------------------------------------------------------------------------
# 4. Explicit learning context: ids only, preview == sent bytes, stale refused
# ---------------------------------------------------------------------------


def _goal_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    return db_path


def test_goal_context_preview_is_the_sent_text_and_a_rename_invalidates_it(
    tmp_path: Path,
) -> None:
    db_path = _goal_db(tmp_path)
    goal = goal_intent_service.create_goal(
        db_path=db_path, name="六周讲清二分查找", goal_kind="open_learning"
    )
    context = context_module.resolve_learning_context(db_path=db_path, goal_id=goal["id"])
    assert context.goal is not None
    assert context.goal.name == "六周讲清二分查找"

    stamp = context.stamp()
    preview_text = render_context_sections(context._model_view())
    assert "六周讲清二分查找" in preview_text
    assert stamp["contextFingerprint"] == context_fingerprint(context._model_view())

    # Renamed after the preview: even if a version number had not moved, the text
    # the model would receive changed, so the send is refused.
    goal_intent_service.update_goal(goal["id"], db_path=db_path, name="七周讲清二分查找")
    refreshed = context_module.resolve_learning_context(
        db_path=db_path, goal_id=goal["id"]
    )
    assert refreshed.stamp()["contextFingerprint"] != stamp["contextFingerprint"]
    with pytest.raises(context_module.ContextUnavailable) as caught:
        context_module.require_same_context(stamp, refreshed)
    assert caught.value.code == "STALE_CONTEXT"
    assert "contextFingerprint" in caught.value.detail["staleFields"]

    # Re-previewing and sending the new stamp is accepted.
    context_module.require_same_context(refreshed.stamp(), refreshed)


def test_preview_payload_exposes_recent_observations(tmp_path: Path) -> None:
    db_path = _goal_db(tmp_path)
    goal = goal_intent_service.create_goal(
        db_path=db_path, name="目标", goal_kind="open_learning"
    )
    _wire(runtime=FakeRuntime(), db_path=db_path)
    client = _client()

    response = client.get(
        "/api/agent/learning-context", params={"goalId": goal["id"]}
    )

    assert response.status_code == 200, response.text
    recent = response.json()["recentObservations"]
    assert recent["state"] == "not_provided"
    assert recent["reason"] == "requires_study_thread_objective_or_revision"
    assert recent["source"] == (
        "storage.activity_repository.list_recent_observations"
    )


def test_context_requires_a_preview_stamp_in_the_api(tmp_path: Path) -> None:
    db_path = _goal_db(tmp_path)
    goal = goal_intent_service.create_goal(
        db_path=db_path, name="目标", goal_kind="open_learning"
    )
    _wire(runtime=FakeRuntime(), db_path=db_path)
    client = _client()

    missing = client.post(
        "/api/agent/runs", json={"input": "hi", "context": {"goalId": goal["id"]}}
    )
    assert missing.status_code == 422
    assert missing.json()["detail"]["code"] == "VALIDATION_FAILED"

    # ADR §1.3.5: a stamp without ``snapshotAt`` is an incomplete credential, a
    # malformed request (422) - not a stale one. Nothing is created.
    legacy_stamp = client.post(
        "/api/agent/runs",
        json={
            "input": "hi",
            "context": {
                "goalId": goal["id"],
                "goalIntentVersionNo": 1,
                "contextFingerprint": "0" * 64,
            },
        },
    )
    assert legacy_stamp.status_code == 422
    assert legacy_stamp.json()["detail"]["code"] == "VALIDATION_FAILED"
    assert legacy_stamp.json()["detail"]["details"]["missingFields"] == ["snapshotAt"]

    bad_time = client.post(
        "/api/agent/runs",
        json={
            "input": "hi",
            "context": {
                "goalId": goal["id"],
                "goalIntentVersionNo": 1,
                "contextFingerprint": "0" * 64,
                "snapshotAt": "not-a-time",
            },
        },
    )
    assert bad_time.status_code == 422

    # A complete stamp whose fingerprint no longer matches is stale (409).
    stale = client.post(
        "/api/agent/runs",
        json={
            "input": "hi",
            "context": {
                "goalId": goal["id"],
                "goalIntentVersionNo": 1,
                "contextFingerprint": "0" * 64,
                "snapshotAt": "2026-01-02T00:00:00+00:00",
            },
        },
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "STALE_CONTEXT"

    preview = client.get("/api/agent/learning-context", params={"goalId": goal["id"]})
    assert preview.status_code == 200
    body = preview.json()
    assert body["goal"]["name"] == "目标"
    stamp = body["stamp"]

    accepted = client.post(
        "/api/agent/runs",
        json={
            "input": "hi",
            # The preview's *complete* stamp: since #487 the recall set is part of
            # what the user agreed to send, like the note revision or the material
            # fingerprint (the panel spreads the whole stamp).
            "context": {
                "goalId": goal["id"],
                "goalIntentVersionNo": stamp["goalIntentVersionNo"],
                "contextFingerprint": stamp["contextFingerprint"],
                "snapshotAt": stamp["snapshotAt"],
                "recalledIds": stamp["recalledIds"],
                "recallFingerprint": stamp["recallFingerprint"],
            },
        },
    )
    assert accepted.status_code == 202
    messages = client.get(
        f"/api/conversations/{accepted.json()['conversationId']}/messages"
    ).json()["messages"]
    assert messages[0]["refs"][0]["runId"] == accepted.json()["runId"]
    assert messages[0]["refs"][0]["goalId"] == goal["id"]
    # The reply carries the frozen goal so saving it later cannot follow the
    # current selector.
    reply_ref = next(ref for ref in messages[1]["refs"] if ref["kind"] == "agent_run")
    assert reply_ref["goalId"] == goal["id"]
    assert reply_ref["goalName"] == "目标"


def test_unknown_goal_and_orphan_document_id_are_refused(tmp_path: Path) -> None:
    db_path = _goal_db(tmp_path)
    _wire(runtime=FakeRuntime(), db_path=db_path)
    client = _client()

    missing = client.get("/api/agent/learning-context", params={"goalId": "goal_missing"})
    assert missing.status_code == 404

    orphan = client.get("/api/agent/learning-context", params={"documentId": "doc_1"})
    assert orphan.status_code == 422


def test_material_context_is_bounded_and_carries_its_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import app
    from tests.test_document_reading import fixed_input, upload_and_units

    root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(
        database, "get_default_database_path", lambda: root / "index" / "zhifan.sqlite3"
    )
    client = TestClient(app)
    document_id, units = upload_and_units(client, fixed_input(tmp_path, "md"))
    unit_id = units[0].id
    context = context_module.resolve_learning_context(
        db_path=database.get_default_database_path(),
        document_id=document_id,
        learning_unit_id=unit_id,
    )
    assert context.material is not None
    material = context.material
    assert material.excerpt
    assert material.char_count <= context_module.MAX_MATERIAL_CHARS + len(
        context_module.MATERIAL_TRUNCATION_MARK
    )
    assert material.fingerprint == context_module.fingerprint(material.excerpt)
    assert material.content_revision_id
    assert material.to_wire()["limitChars"] == context_module.MAX_MATERIAL_CHARS
    assert str(tmp_path) not in json.dumps(material.to_wire(), ensure_ascii=False)


def test_material_segment_preview_send_and_prompt_are_identical_and_drift_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import app
    from tests.test_document_reading import fixed_input, upload_and_units

    root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(
        database,
        "get_default_database_path",
        lambda: root / "index" / "zhifan.sqlite3",
    )
    client = TestClient(app)
    document_id, units = upload_and_units(client, fixed_input(tmp_path, "md"))
    unit_id = units[0].id
    db_path = database.get_default_database_path()
    runtime = FakeRuntime()
    _wire(runtime=runtime, db_path=db_path)

    preview_response = client.get(
        "/api/agent/learning-context",
        params={"documentId": document_id, "learningUnitId": unit_id},
    )
    assert preview_response.status_code == 200
    preview = preview_response.json()
    material = preview["material"]
    assert material["segmentIndex"] == 1
    assert material["segmentCount"] > 1
    assert material["nextSegment"] == 2
    assert material["truncated"] is True
    assert len(material["excerpt"]) <= context_module.MAX_MATERIAL_CHARS
    assert preview["stamp"]["materialSegmentIndex"] == 1
    assert preview["stamp"]["materialSegmentCount"] == material["segmentCount"]
    assert preview["stamp"]["materialReadingFingerprint"]
    preview_rendered = render_context_sections(
        {
            "goal": preview["goal"],
            "material": preview["material"],
            "thread": preview.get("thread"),
            "learningState": preview["learningState"],
            "recall": preview["recall"],
            "personalFacts": preview["personalFacts"],
        }
    )
    assert material["excerpt"] in preview_rendered
    assert "未读范围：第 2–" in preview_rendered
    assert "document.read_unit(" in preview_rendered

    created = client.post(
        "/api/agent/runs",
        json={
            "input": "讲一下这一节",
            "context": {
                "documentId": document_id,
                "learningUnitId": unit_id,
                **preview["stamp"],
            },
        },
    )
    assert created.status_code == 202, created.text
    sent = created.json()["learningContext"]
    assert sent["material"] == material
    assert sent["stamp"] == preview["stamp"]
    request = runtime.start_requests[0]
    assert request.context["learningContext"] == sent
    assert render_context_sections(request.context["learningContext"]) == preview_rendered

    original_reader = context_module.document_reading.read_learning_unit

    def longer_reading(document_id_arg: str, unit_id_arg: str, *, db_path):
        reading = original_reader(document_id_arg, unit_id_arg, db_path=db_path)
        blocks = [dict(block) for block in reading["blocks"]]
        blocks[-1] = {
            **blocks[-1],
            "text": str(blocks[-1]["text"]) + "尾部补充" * 300,
        }
        return {**reading, "blocks": blocks}

    monkeypatch.setattr(
        context_module.document_reading, "read_learning_unit", longer_reading
    )
    refused = client.post(
        "/api/agent/runs",
        json={
            "input": "再看一段",
            "context": {
                "documentId": document_id,
                "learningUnitId": unit_id,
                **preview["stamp"],
            },
        },
    )
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["code"] == "STALE_CONTEXT"
    assert "materialReadingFingerprint" in detail["staleFields"]
    assert "contextFingerprint" in detail["staleFields"]
    assert len(runtime.start_requests) == 1


def test_page_scope_material_is_usable_and_its_limits_travel_with_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """PDF/PPTX units are page-scoped: usable, with the limitation stated."""

    def fake_reading(document_id: str, unit_id: str, *, db_path):
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": "rev_pdf",
            "documentTitle": "PDF 资料",
            "unitTitle": "第 2 页",
            "status": "PAGE_SCOPE",
            "blocks": [{"id": "p2", "text": "MAT-PAGE-7788 页面级文本。", "sources": []}],
            "limitations": ["显示该单元覆盖的完整页，可能包含相邻单元内容。"],
        }

    monkeypatch.setattr(
        context_module.document_reading, "read_learning_unit", fake_reading
    )
    # The state snapshot reads the live database even for a material-only
    # selection, so the test provides a real (empty) one.
    context = context_module.resolve_learning_context(
        db_path=_goal_db(tmp_path), document_id="doc_pdf", learning_unit_id="unit_pdf"
    )
    assert context.material is not None
    assert context.material.unit_status == "PAGE_SCOPE"
    assert "MAT-PAGE-7788" in context.material.excerpt
    wire = context.material.to_wire()
    assert wire["limitations"], "the page-scope limitation must reach the preview"
    prompt = render_prompt(
        user_input="讲一下",
        learning_context=context._model_view(),
    )
    assert "材料限制：显示该单元覆盖的完整页" in prompt


def test_snapshot_reader_failure_is_a_typed_503_not_a_bare_500(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A storage error behind the snapshot is ``SOURCE_UNAVAILABLE`` (503)."""

    db_path = _goal_db(tmp_path)
    goal = goal_intent_service.create_goal(
        db_path=db_path, name="目标", goal_kind="open_learning"
    )
    _wire(runtime=FakeRuntime(), db_path=db_path)
    client = _client()
    preview = client.get("/api/agent/learning-context", params={"goalId": goal["id"]})
    assert preview.status_code == 200
    stamp = preview.json()["stamp"]

    def broken(*args, **kwargs):  # noqa: ANN002, ANN003
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(context_module.review_session_service, "list_sessions", broken)

    failed_preview = client.get("/api/agent/learning-context", params={"goalId": goal["id"]})
    assert failed_preview.status_code == 503
    assert failed_preview.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"

    failed_run = client.post(
        "/api/agent/runs",
        json={"input": "hi", "context": {"goalId": goal["id"], **{
            key: stamp[key]
            for key in ("goalIntentVersionNo", "contextFingerprint", "snapshotAt")
        }}},
    )
    assert failed_run.status_code == 503
    assert failed_run.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"


def test_snapshot_domain_error_is_typed_by_its_own_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _goal_db(tmp_path)
    goal = goal_intent_service.create_goal(
        db_path=db_path, name="目标", goal_kind="open_learning"
    )
    _wire(runtime=FakeRuntime(), db_path=db_path)
    client = _client()

    def not_found(*args, **kwargs):  # noqa: ANN002, ANN003
        raise note_service.NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)

    def invalid(*args, **kwargs):  # noqa: ANN002, ANN003
        raise note_service.NoteError("VALIDATION_FAILED", "坏参数。", 422)

    monkeypatch.setattr(context_module.note_service, "list_notes", not_found)
    missing = client.get("/api/agent/learning-context", params={"goalId": goal["id"]})
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"

    monkeypatch.setattr(context_module.note_service, "list_notes", invalid)
    unavailable = client.get("/api/agent/learning-context", params={"goalId": goal["id"]})
    assert unavailable.status_code == 503
    assert unavailable.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"


def test_unlocatable_material_is_refused_instead_of_sending_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_reading(document_id: str, unit_id: str, *, db_path):
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": "rev_broken",
            "documentTitle": "损坏资料",
            "unitTitle": "单元",
            "status": "UNLOCATABLE",
            "blocks": [],
            "limitations": ["来源结构缺失。"],
        }

    monkeypatch.setattr(
        context_module.document_reading, "read_learning_unit", fake_reading
    )
    with pytest.raises(context_module.ContextUnavailable) as caught:
        context_module.resolve_learning_context(
            db_path="unused.sqlite3", document_id="doc_x", learning_unit_id="unit_x"
        )
    assert caught.value.code == "STALE_CONTEXT"


# ---------------------------------------------------------------------------
# 5. Learning without a goal or material must keep working
# ---------------------------------------------------------------------------


def test_a_run_without_goal_or_material_is_allowed_and_says_so() -> None:
    runtime = FakeRuntime(script=[text("二分查找是一种在有序数组中查找目标的方法。")])
    _wire(runtime=runtime)
    client = _client()

    created = client.post("/api/agent/runs", json={"input": "解释一下二分查找"})
    assert created.status_code == 202
    assert created.json()["state"] == "completed"

    prompt = build_prompt(runtime.start_requests[0])
    assert "没有选择学习目标或材料" in prompt
    assert "一般知识讲解" in prompt, "materials are not a prerequisite for learning"
    assert "这不是来自用户的资料" in prompt
    assert "learningContext" not in runtime.start_requests[0].context
    # Persona keeps the same invariant at the system-prompt level.
    assert "没有材料时也可以学习" in PRODUCT_PERSONA
    assert "是谁" not in PRODUCT_PERSONA
