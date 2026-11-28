"""Artifact transactions, idempotency, and recovery through ActionDispatcher."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import pytest

from app.services.agent.action_dispatcher import WriteCommand
from app.services.agent.agent_store import AgentStoreError
from app.services.agent.conversation_service import ConversationService
from app.services.agent.usage_service import ProviderProfile
from app.services.agent.tools import build_default_catalog
from app.services.agent_store_sqlite import SqliteAgentStore, build_store
from app.storage import init_database
from app.storage.database import readonly_connection

ARTIFACT_TOOL = "artifact.create"
TITLE = "二分查找边界探测"
BLOCKS: tuple[Mapping[str, object], ...] = (
    {"component": "markdown", "props": {"text": "先在纸上画出 left / right 两个指针。"}},
)


def _profile() -> ProviderProfile:
    """A local snapshot: the credential ref names this profile and nothing else."""

    return ProviderProfile(
        profile_id="profile-test",
        provider="deepseek-official",
        model_id="deepseek-v4-flash",
        base_url="https://api.example.invalid/v1",
        protocol="openai-compatible",
        credential_ref="secret:agent/profile-test",
        capabilities=frozenset({"tools"}),
        max_output_tokens=1024,
        timeout_seconds=30,
    )


def _artifact_rows(db_path: Path) -> list[dict[str, Any]]:
    with readonly_connection(db_path) as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM artifacts;")]


def _ready_events(store: Any, run_id: str) -> list[Any]:
    return [
        event
        for event in store.list_events(run_id, after_seq=0, limit=500)
        if event.type == "artifact_ready"
    ]


@dataclass(frozen=True)
class DispatchHarness:
    """The real dispatcher over a real database, without a provider."""

    services: Any
    store: SqliteAgentStore
    db_path: Path
    run_id: str


def _dispatch_harness(tmp_path: Path) -> DispatchHarness:
    from app.services.agent.fake_runtime import FakeRuntime
    from tests.agent_support import make_services

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    store = build_store(db_path)
    ConversationService(store).create(conversation_id="conv-dispatch", title="artifacts")
    runtime = FakeRuntime(mode="hang")
    services, _, _ = make_services(
        store=store, db_path=db_path, runtime=runtime,
        catalog=build_default_catalog(),
    )
    record = services.runs.create_run(
        conversation_id="conv-dispatch",
        user_input="教我二分查找",
        runtime_kind=runtime.kind,
        config=_profile().snapshot(),
        selected_tools=(ARTIFACT_TOOL,),
    )
    services.runs.start_run(record.id, adapter=runtime)
    return DispatchHarness(
        services=services, store=store, db_path=db_path, run_id=record.id
    )


def _dispatch_command(
    key: str = "key-1",
    *,
    title: str = TITLE,
    blocks: Sequence[Mapping[str, object]] = BLOCKS,
) -> WriteCommand:
    return WriteCommand(
        command_id="cmd-1",
        idempotency_key=key,
        payload={"title": title, "blocks": list(blocks)},
    )


def _dispatch(harness: DispatchHarness, command: WriteCommand):
    return harness.services.dispatcher.dispatch(
        run_id=harness.run_id, tool_name=ARTIFACT_TOOL, command=command
    )


def _receipt_rows(db_path: Path, run_id: str) -> list[dict[str, Any]]:
    with readonly_connection(db_path) as conn:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM agent_actions WHERE run_id = ? AND tool_name = ?;",
                (run_id, ARTIFACT_TOOL),
            )
        ]


def test_a_failed_receipt_insert_rolls_the_artifact_back(tmp_path: Path) -> None:
    """No receipt means no card: the row cannot outlive the record of its write.

    The insert failure is injected at the repository, i.e. after the handler has
    already inserted the artifact row inside the same transaction. The commit is
    what publishes it, so a rollback leaves nothing behind - and the same key can
    be used again, because nothing claims it was applied.
    """

    import sqlite3

    from app.storage import agent_repository

    harness = _dispatch_harness(tmp_path)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise sqlite3.IntegrityError("FOREIGN KEY constraint failed")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(agent_repository, "insert_action", refuse)
        with pytest.raises(AgentStoreError):
            _dispatch(harness, _dispatch_command())

    assert _artifact_rows(harness.db_path) == [], (
        "the artifact row must roll back with the receipt that failed"
    )
    assert _receipt_rows(harness.db_path, harness.run_id) == []
    assert _ready_events(harness.store, harness.run_id) == []


def test_a_failed_event_append_rolls_the_artifact_and_receipt_back(
    tmp_path: Path,
) -> None:
    """A card nothing announces is not published.

    ``artifact_ready`` is how the client learns the card exists (and how a
    refresh restores it), so a failure to append it must undo the row as well.
    The retry then writes once, instead of leaving a card that no event mentions.
    """

    import sqlite3

    from app.storage import agent_repository

    harness = _dispatch_harness(tmp_path)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(agent_repository, "insert_run_event", refuse)
        with pytest.raises(sqlite3.OperationalError):
            _dispatch(harness, _dispatch_command())

    assert _artifact_rows(harness.db_path) == [], (
        "the unannounced artifact must not survive the failed event append"
    )
    assert _receipt_rows(harness.db_path, harness.run_id) == []

    result = _dispatch(harness, _dispatch_command())
    rows = _artifact_rows(harness.db_path)
    assert result.status == "applied"
    assert len(rows) == 1, f"the retry writes exactly one card, got {len(rows)}"
    assert len(_receipt_rows(harness.db_path, harness.run_id)) == 1


class _CommitThenFailingConnection:
    """Commits for real, then reports failure.

    This is the other half of "the commit result is unknown": the database kept
    the rows (the transaction was durable) while the caller saw an error. The
    three rows are in one transaction, so the receipt survives with them and the
    retry replays; a design that wrote them separately would leave a card whose
    receipt the retry would treat as a new write.
    """

    def __init__(self, wrapped: Any, error: BaseException) -> None:
        self._wrapped = wrapped
        self._error = error

    def __getattr__(self, name: str) -> Any:
        return getattr(self._wrapped, name)

    def __enter__(self) -> "_CommitThenFailingConnection":
        self._wrapped.__enter__()
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> Any:
        return self._wrapped.__exit__(exc_type, exc, traceback)

    def commit(self) -> None:
        self._wrapped.commit()
        raise self._error


class _CommitFailingConnection:
    """A real SQLite connection whose ``commit()`` fails, nothing else.

    Every statement and the rollback on the way out are the real connection's;
    only the commit is refused, so the injection lands *after* every row of the
    dispatch has been written - the ambiguous window a "does it persist?" answer
    has to survive.
    """

    def __init__(self, wrapped: Any, error: BaseException) -> None:
        self._wrapped = wrapped
        self._error = error

    def __getattr__(self, name: str) -> Any:
        return getattr(self._wrapped, name)

    def __enter__(self) -> "_CommitFailingConnection":
        self._wrapped.__enter__()
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> Any:
        return self._wrapped.__exit__(exc_type, exc, traceback)

    def commit(self) -> None:
        raise self._error


def test_a_failed_commit_leaves_nothing_persisted_and_the_key_retryable(
    tmp_path: Path,
) -> None:
    """A commit failure is not a partial write: all three rows stay absent.

    The failure is injected at the store's own ``commit()``, after the artifact
    row, the receipt and the event were all written in the transaction. If any of
    them could survive, the card would be announced by an event whose receipt
    says "not applied" (or exist with nothing to replay). The rollback is what
    makes the retry safe: the same key applies exactly once afterwards.
    """

    import sqlite3

    from app.storage import database

    harness = _dispatch_harness(tmp_path)
    command = _dispatch_command()
    real_get_connection = database.get_connection
    refusal = sqlite3.OperationalError("disk I/O error")

    def failing_connection(db_path: Any = None) -> Any:
        return _CommitFailingConnection(real_get_connection(db_path), refusal)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(database, "get_connection", failing_connection)
        with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
            _dispatch(harness, command)

    assert _artifact_rows(harness.db_path) == [], (
        "the card must not survive a commit that never completed"
    )
    assert _receipt_rows(harness.db_path, harness.run_id) == [], (
        "an applied receipt for a rolled-back write would make the retry a "
        "replay of a result that does not exist"
    )
    assert _ready_events(harness.store, harness.run_id) == [], (
        "an event for a card that is not stored cannot be opened by the client"
    )

    # The injection is gone, so the same key is still usable and writes once.
    result = _dispatch(harness, command)
    rows = _artifact_rows(harness.db_path)
    assert result.status == "applied"
    assert len(rows) == 1, f"the retry must write exactly one card, got {len(rows)}"
    assert len(_receipt_rows(harness.db_path, harness.run_id)) == 1
    assert [event.payload.get("artifactId") for event in _ready_events(harness.store, harness.run_id)] == [
        rows[0]["id"]
    ]


def test_a_commit_that_persisted_before_reporting_failure_is_replayed(
    tmp_path: Path,
) -> None:
    """When the commit actually landed, the retry must replay, not duplicate.

    A driver can report a commit error after the transaction became durable (the
    OS-level ambiguity a real disk failure produces). Because the card, the
    receipt and the event share one transaction, the retry finds the receipt and
    answers ``already_applied`` with the stored card. The single reply the model
    got was an error; the artifact itself is still one.
    """

    import sqlite3

    from app.storage import database

    harness = _dispatch_harness(tmp_path)
    command = _dispatch_command()
    real_get_connection = database.get_connection
    refusal = sqlite3.OperationalError("disk I/O error")

    def lying_connection(db_path: Any = None) -> Any:
        return _CommitThenFailingConnection(real_get_connection(db_path), refusal)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(database, "get_connection", lying_connection)
        with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
            _dispatch(harness, command)

    rows = _artifact_rows(harness.db_path)
    assert len(rows) == 1, "the committed write is durable even though it errored"
    receipts = _receipt_rows(harness.db_path, harness.run_id)
    assert len(receipts) == 1 and receipts[0]["status"] == "applied"
    assert len(_ready_events(harness.store, harness.run_id)) == 1

    replay = _dispatch(harness, command)

    assert replay.status == "already_applied"
    assert replay.resource_ids == (rows[0]["id"],)
    assert len(_artifact_rows(harness.db_path)) == 1, "the retry must not write again"
    assert len(_receipt_rows(harness.db_path, harness.run_id)) == 1
    assert len(_ready_events(harness.store, harness.run_id)) == 1


def test_two_concurrent_dispatches_of_one_key_apply_once(tmp_path: Path) -> None:
    """Two in-flight retries of one key: one write, one receipt, one event.

    Both threads pass the pre-transaction replay check (neither receipt exists
    yet). The in-transaction re-check is what decides: the second transaction
    waits for the first's write lock and then finds the applied receipt instead
    of inserting a second row.
    """

    harness = _dispatch_harness(tmp_path)
    command = _dispatch_command()
    results: list[Any] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def attempt() -> None:
        try:
            barrier.wait(timeout=10)
            results.append(_dispatch(harness, command))
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion
            errors.append(exc)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == [], f"neither attempt may fail: {errors!r}"
    assert len(results) == 2
    statuses = sorted(result.status for result in results)
    assert statuses == ["already_applied", "applied"], statuses

    rows = _artifact_rows(harness.db_path)
    assert len(rows) == 1, f"one logical write is one card, got {len(rows)}"
    receipts = _receipt_rows(harness.db_path, harness.run_id)
    assert len(receipts) == 1, f"one logical write is one receipt, got {receipts}"
    assert receipts[0]["status"] == "applied"
    assert json.loads(receipts[0]["resource_ids_json"]) == [rows[0]["id"]]
    assert all(result.resource_ids == (rows[0]["id"],) for result in results), (
        "the replay must report the card the first attempt stored"
    )
    assert len(_ready_events(harness.store, harness.run_id)) == 1, (
        "the event is announced exactly once"
    )


def test_a_cancel_after_the_commit_keeps_the_committed_card(tmp_path: Path) -> None:
    """The other ordering: write first, terminal second, nothing is undone.

    A committed artifact is a real write; cancelling the run afterwards (the user
    closes the tab, the budget expires) must not make the card disappear from the
    history or the receipt vanish. A later retry of the same key is refused
    explicitly, because the run is no longer active - never applied silently.
    """

    from app.services import artifact_service
    from app.services.agent.run_service import RunNotActive

    harness = _dispatch_harness(tmp_path)
    result = _dispatch(harness, _dispatch_command())
    assert result.status == "applied"

    harness.services.runs.cancel(harness.run_id)

    rows = _artifact_rows(harness.db_path)
    assert len(rows) == 1, "a sibling cancel must not roll the committed card back"
    stored = artifact_service.get_artifact(rows[0]["id"], db_path=harness.db_path)
    assert stored["title"] == TITLE
    assert len(_receipt_rows(harness.db_path, harness.run_id)) == 1

    refs = ConversationService(harness.store).list_artifact_refs("conv-dispatch")
    assert [str(ref["artifactId"]) for ref in refs] == [rows[0]["id"]], (
        "the card must stay restorable from the conversation's own events"
    )

    with pytest.raises(RunNotActive):
        _dispatch(harness, _dispatch_command())
