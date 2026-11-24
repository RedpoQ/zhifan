"""Governance: one logical ``artifact.create`` call must produce one artifact.

Layer and scope pinned by these tests
-------------------------------------
The key already exists and its owner is the Agent domain: the Native runtime
mints ``ToolContext.idempotency_key`` from the **call identity** (the run plus
the provider's tool-call id) in ``_execute_tool_call``, and ``ToolContext``
declares that value to be the only source of a write's dedupe key (contracts
§7.1 rule 2). The frozen artifact contract says the call still goes through the
dispatcher's order "run 活跃 → 工具可用 → 幂等键 → 授权 → revision → 执行"
(``docs/architecture/DESKTOP_V1_CONTRACTS.md`` §6.4).

Nothing consumes it today: ``_artifact_create`` never passes
``context.idempotency_key`` to ``artifact_service.create_artifact``, which mints
a fresh ``art_<uuid4>`` on every call, and the Native path calls the handler
directly instead of dispatching (audit P0-E, #126).

So the observable scope asserted below is: **one run + one model tool-call id**.

* a retry of the same call id is the same artifact, whatever the transport did
  (a replayed provider response, a duplicated ``tool_calls`` entry);
* a new run, or a deliberate new call id inside the same run, is a new artifact
  even with byte-identical input - identity is the call, never the content.

Red / green against origin/main @ cb714061fd6d187c4d6301aeb0625cd794e37a7b
-------------------------------------------------------------------------
RED   the same call id retried -> one artifact, one ``artifact_ready``
RED   same call id + different input -> refused, still one artifact
GREEN different call ids in one run -> two artifacts
GREEN the same call id in a new run -> two artifacts
GREEN a cancel that lands before the write -> no artifact

Deliberately **not** asserted here (a later slice, at the shared execution
owner): a re-delivery after the run is terminal and two concurrent retries of
one key. Both need the entry point that owns the transaction *and* the
authorization ("run active" is a dispatcher precondition), so pinning them at
``ToolSpec.handler`` would force the rule to be copied into the handler.

The later slice has since landed at ``ActionDispatcher``: the Native path now
dispatches ``artifact.create``, which commits the row, its receipt and its event
in one store transaction. The lower half of this file therefore also pins the
entry-point properties - one commit or none, one winner under two concurrent
retries, a committed card surviving a later cancel, and a restart replaying from
the receipt instead of from process memory.

The provider side is a scripted local ``httpx`` client double (no network, no
model) reused from ``tests/test_agent_native_runtime.py``; the database is a
temporary file created by ``init_database``. Rows are read through the
read-only connection factory, never a hand-written connection.
"""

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
from app.services.agent.native_runtime import NativeOpenAIRuntime
from app.services.agent.run_service import RunService
from app.services.agent.tools import ToolCatalog, ToolContext, build_default_catalog
from app.services.agent.usage_service import ProviderProfile
from app.services.agent_store_sqlite import SqliteAgentStore, build_store
from app.storage import init_database
from app.storage.database import readonly_connection
from tests.test_agent_native_runtime import (
    FakeCredentials,
    FakeHttpClientFactory,
    FakeResponse,
    _wait_terminal,
)

ARTIFACT_TOOL = "artifact.create"
ARTIFACT_TOOL_WIRE = "artifact_create"

TITLE = "二分查找边界探测"
BLOCKS: tuple[Mapping[str, object], ...] = (
    {"component": "markdown", "props": {"text": "先在纸上画出 left / right 两个指针。"}},
)
#: A *different* payload under the same call id: the conflict case.
OTHER_BLOCKS: tuple[Mapping[str, object], ...] = (
    {"component": "markdown", "props": {"text": "再写出循环条件。"}},
)


# ---------------------------------------------------------------------------
# Provider script (the only fake: the HTTP boundary)
# ---------------------------------------------------------------------------


def _artifact_call(
    call_id: str,
    *,
    title: str = TITLE,
    blocks: Sequence[Mapping[str, object]] = BLOCKS,
) -> dict[str, object]:
    """One OpenAI-compatible ``tool_calls`` entry for ``artifact.create``."""

    return {
        "id": call_id,
        "type": "function",
        "function": {
            "name": ARTIFACT_TOOL_WIRE,
            "arguments": json.dumps(
                {"title": title, "blocks": list(blocks)}, ensure_ascii=False
            ),
        },
    }


def _tool_response(*calls: Mapping[str, object]) -> FakeResponse:
    return FakeResponse(
        200,
        {
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "choices": [
                {"message": {"role": "assistant", "content": "", "tool_calls": list(calls)}}
            ],
        },
    )


def _final_response(text: str = "已在中央工作区打开学习卡片。") -> FakeResponse:
    return FakeResponse(
        200,
        {
            "usage": {"prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18},
            "choices": [{"message": {"role": "assistant", "content": text}}],
        },
    )


def _script(responses: Sequence[object]):
    """One canned response per request; a request past the script fails loudly."""

    remaining = list(responses)
    lock = threading.Lock()

    def handler(
        url: str, headers: Mapping[str, str], payload: Mapping[str, object]
    ) -> FakeResponse:
        with lock:
            if not remaining:
                raise AssertionError(
                    f"the provider script has {len(responses)} response(s) but "
                    "another request arrived"
                )
            entry = remaining.pop(0)
        if callable(entry):
            return entry(url, headers, payload)
        return entry  # type: ignore[return-value]

    return handler


# ---------------------------------------------------------------------------
# Composition: real Native runtime, real store, temporary database
# ---------------------------------------------------------------------------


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


@dataclass(frozen=True)
class NativeTurn:
    db_path: Path
    store: SqliteAgentStore
    runs: RunService
    run_id: str
    catalog: ToolCatalog


def _start_turn(
    db_path: Path,
    script: Sequence[object],
    *,
    conversation_id: str = "conv-artifact-idempotency",
    capture: dict[str, Any] | None = None,
) -> NativeTurn:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)
    catalog = build_default_catalog()
    store = build_store(db_path)
    # A run needs its conversation row: the store enforces that foreign key.
    if store.get_conversation(conversation_id) is None:
        ConversationService(store).create(
            conversation_id=conversation_id, title="artifact idempotency"
        )
    runs = RunService(store, tool_catalog=catalog)
    runtime = NativeOpenAIRuntime(
        providers=FakeCredentials(),
        catalog=catalog,
        context=ToolContext(db_path=db_path),
        http_client=FakeHttpClientFactory(_script(script)),
    )
    record = runs.create_run(
        conversation_id=conversation_id,
        user_input="教我二分查找",
        runtime_kind="native",
        config=_profile().snapshot(),
        selected_tools=(ARTIFACT_TOOL,),
    )
    if capture is not None:
        # Out-of-band wiring for the one test that acts inside a provider request.
        capture.update(run_id=record.id, runs=runs)
    runs.start_run(record.id, adapter=runtime)
    return NativeTurn(
        db_path=db_path, store=store, runs=runs, run_id=record.id, catalog=catalog
    )


def _settle(turn: NativeTurn) -> Any:
    return _wait_terminal(turn.runs, turn.run_id)


# ---------------------------------------------------------------------------
# Observations
# ---------------------------------------------------------------------------


def _artifact_rows(db_path: Path) -> list[dict[str, Any]]:
    with readonly_connection(db_path) as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM artifacts;")]


def _artifact_ready(turn: NativeTurn) -> list[Any]:
    return _ready_events(turn.store, turn.run_id)


def _ready_events(store: Any, run_id: str) -> list[Any]:
    return [
        event
        for event in store.list_events(run_id, after_seq=0, limit=500)
        if event.type == "artifact_ready"
    ]


def _tool_results(turn: NativeTurn) -> list[Mapping[str, object]]:
    return [
        dict(event.payload)
        for event in turn.store.list_events(turn.run_id, after_seq=0, limit=500)
        if event.type == "tool_result"
    ]


def _mentioned_ids(text: object) -> set[str]:
    """Artifact ids a tool result names, read by shape rather than by pattern."""

    try:
        body = json.loads(str(text))
    except ValueError:
        return set()
    found: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, Mapping):
            for key, value in node.items():
                if key == "artifactId" and isinstance(value, str):
                    found.add(value)
                elif key == "resourceIds" and isinstance(value, list):
                    found.update(item for item in value if isinstance(item, str))
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(body)
    return found


def _assert_announced(turn: NativeTurn, rows: Sequence[Mapping[str, Any]]) -> None:
    """Every stored artifact is announced exactly once, and nothing else is."""

    announced = [str(event.payload.get("artifactId")) for event in _artifact_ready(turn)]
    row_ids = [str(row["id"]) for row in rows]
    assert len(announced) == len(set(announced)), (
        "artifact_ready must be appended once per artifact; "
        f"got {announced} for rows {row_ids}"
    )
    assert set(announced) == set(row_ids), (
        "every stored artifact must be announced exactly once: an unannounced row "
        "cannot be opened by the client, and a second event for one id makes one "
        f"write look like two; rows={row_ids}, announced={announced}"
    )
    by_id = {str(row["id"]): row for row in rows}
    for event in _artifact_ready(turn):
        row = by_id[str(event.payload.get("artifactId"))]
        assert event.payload.get("revision") == row["revision"], (
            "artifact_ready must carry the revision the row actually holds"
        )
        assert event.payload.get("title") == row["title"], (
            "artifact_ready must describe the stored artifact, not the request"
        )
        assert row["run_id"] == turn.run_id, (
            "the artifact row must be scoped to the run that produced it"
        )


# ---------------------------------------------------------------------------
# RED: the execution boundary
# ---------------------------------------------------------------------------


def test_a_successful_artifact_create_leaves_one_applied_action_receipt(
    tmp_path: Path,
) -> None:
    """The write must be recorded by the execution owner, not only stored.

    The receipt is what makes a retry answerable: the dispatcher replays
    ``already_applied`` from ``agent_actions`` (one row per run + key) and only
    announces the artifact on the newly-applied path. The Native chain writes
    the artifact row and the event, so a card can exist with no record that a
    dispatch happened - and nothing for a retry to replay.
    """

    turn = _start_turn(
        tmp_path / "data" / "index" / "zhifan.sqlite3",
        [_tool_response(_artifact_call("call_1")), _final_response()],
    )
    settled = _settle(turn)
    rows = _artifact_rows(turn.db_path)

    assert settled.state == "completed", settled.error_message
    assert len(rows) == 1, "precondition: the run produced exactly one artifact"

    with readonly_connection(turn.db_path) as conn:
        receipts = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM agent_actions WHERE run_id = ? AND tool_name = ?;",
                (turn.run_id, ARTIFACT_TOOL),
            )
        ]

    assert len(receipts) == 1, (
        "a completed artifact.create must leave exactly one action receipt for "
        f"this run and tool; got {len(receipts)}: {receipts}"
    )
    assert receipts[0]["status"] == "applied", receipts[0]
    assert json.loads(receipts[0]["resource_ids_json"]) == [rows[0]["id"]], (
        "the receipt must name the artifact that was actually stored"
    )


# ---------------------------------------------------------------------------
# RED: a retry of the same call is the same artifact
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "shape", ["replayed_provider_response", "duplicate_tool_calls_entry"]
)
def test_a_retried_tool_call_reuses_one_artifact(tmp_path: Path, shape: str) -> None:
    """Same call id, same input, executed twice, is still one artifact.

    Two shapes of the same defect, neither needing a client bug:

    * ``replayed_provider_response`` - a gateway retry/cache replays the exact
      assistant message, so the same ``tool_calls`` entry arrives in the next
      round and the runtime executes it again;
    * ``duplicate_tool_calls_entry`` - one assistant message lists the same
      ``tool_calls`` id twice.

    Either way the logical request is one: one row, one announced artifact, and
    the model is told the id it already created.
    """

    call = _artifact_call("call_1")
    if shape == "replayed_provider_response":
        script: list[object] = [
            _tool_response(call),
            _tool_response(call),
            _final_response(),
        ]
    else:
        script = [_tool_response(call, call), _final_response()]

    turn = _start_turn(tmp_path / "data" / "index" / "zhifan.sqlite3", script)
    settled = _settle(turn)
    rows = _artifact_rows(turn.db_path)

    assert settled.state == "completed", settled.error_message
    assert len(rows) == 1, (
        "a retry of the same tool call (same run, same call id) must reuse the "
        f"artifact it already created; got {len(rows)} rows: "
        f"{[(row['id'], row['title']) for row in rows]}"
    )
    _assert_announced(turn, rows)

    results = _tool_results(turn)
    assert len(results) == 2, (
        "both executions reach the tool boundary; only their effect must collapse"
    )
    assert all(bool(result.get("ok")) for result in results), (
        "an idempotent replay is a success for the model, not a tool error: "
        f"ok flags were {[result.get('ok') for result in results]}"
    )
    for result in results:
        assert _mentioned_ids(result.get("result")) == {rows[0]["id"]}, (
            "every execution of this call must report the one artifact it "
            f"produced; tool result was {result.get('result')!r}"
        )


def test_same_call_id_with_different_input_is_refused_not_written(
    tmp_path: Path,
) -> None:
    """Same key + different payload is an idempotency conflict.

    The precedent is explicit in this repository (``note_service`` /
    ``activity_service`` / ``ActionDispatcher``): the same key with a different
    request is ``IDEMPOTENCY_CONFLICT`` - never a second row, and never a silent
    success that would make the model believe its new content was stored.
    """

    turn = _start_turn(
        tmp_path / "data" / "index" / "zhifan.sqlite3",
        [
            _tool_response(_artifact_call("call_1")),
            _tool_response(
                _artifact_call("call_1", title="另一张卡片", blocks=OTHER_BLOCKS)
            ),
            _final_response(),
        ],
    )
    settled = _settle(turn)
    rows = _artifact_rows(turn.db_path)

    assert settled.state == "completed", settled.error_message
    assert len(rows) == 1, (
        "the same key with different input must not add a second artifact; "
        f"got {len(rows)} rows: {[(row['id'], row['title']) for row in rows]}"
    )
    assert rows[0]["title"] == TITLE, (
        "the first committed write wins; a conflicting retry must not overwrite it"
    )
    _assert_announced(turn, rows)

    results = _tool_results(turn)
    assert len(results) == 2
    assert bool(results[0].get("ok")) is True, "the first call creates the artifact"
    assert bool(results[1].get("ok")) is False, (
        "a conflicting reuse of the same key must be refused to the model "
        f"(IDEMPOTENCY_CONFLICT semantics), not reported as success: {results[1]!r}"
    )


# ---------------------------------------------------------------------------
# GREEN: positive controls for the dedupe scope
# ---------------------------------------------------------------------------


def test_different_call_ids_in_one_run_create_two_artifacts(tmp_path: Path) -> None:
    """Two deliberate calls with identical arguments are two cards.

    Identity is the call id, so a content or title fingerprint would wrongly
    collapse "再讲一遍" into one card.
    """

    first = _artifact_call("call_1")
    second = _artifact_call("call_2")
    assert first["function"] == second["function"], (
        "this control is only meaningful while the two calls carry identical input"
    )

    turn = _start_turn(
        tmp_path / "data" / "index" / "zhifan.sqlite3",
        [_tool_response(first, second), _final_response()],
    )
    settled = _settle(turn)
    rows = _artifact_rows(turn.db_path)

    assert settled.state == "completed", settled.error_message
    assert len(rows) == 2, (
        "two different tool-call ids are two logical requests; each must keep "
        f"its own artifact row, got {len(rows)}"
    )
    assert len({row["id"] for row in rows}) == 2
    _assert_announced(turn, rows)

    results = _tool_results(turn)
    assert [bool(result.get("ok")) for result in results] == [True, True]
    produced = [_mentioned_ids(result.get("result")) for result in results]
    assert produced == [{rows[0]["id"]}, {rows[1]["id"]}], (
        "each tool result must report the artifact its own call produced"
    )


def test_the_same_call_id_in_a_new_run_creates_a_new_artifact(tmp_path: Path) -> None:
    """A new run is a new logical request, even with identical call and input.

    The ledger key is scoped to the run, so the same provider tool-call id in
    another run must not be answered with the first run's card.
    """

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    first = _start_turn(db_path, [_tool_response(_artifact_call("call_1")), _final_response()])
    first_settled = _settle(first)
    second = _start_turn(
        db_path,
        [_tool_response(_artifact_call("call_1")), _final_response()],
        conversation_id="conv-artifact-idempotency-2",
    )
    second_settled = _settle(second)

    assert first_settled.state == "completed", first_settled.error_message
    assert second_settled.state == "completed", second_settled.error_message

    rows = _artifact_rows(db_path)
    assert len(rows) == 2, (
        "a second run is a second logical request; it must not be answered with "
        f"the first run's artifact, got {len(rows)} row(s)"
    )
    assert {row["run_id"] for row in rows} == {first.run_id, second.run_id}
    _assert_announced(first, [row for row in rows if row["run_id"] == first.run_id])
    _assert_announced(second, [row for row in rows if row["run_id"] == second.run_id])


def test_a_cancel_that_lands_before_the_write_creates_no_artifact(
    tmp_path: Path,
) -> None:
    """Stop-before-write is the boundary the runtime already honours per round.

    The cancel happens inside the provider request, i.e. before the loop checks
    ``session.cancelled`` for the next tool call, so this ordering is fixed by
    the runtime's own sequence rather than by timing.
    """

    capture: dict[str, Any] = {}

    def cancel_then_ask(
        _url: str, _headers: Mapping[str, str], _payload: Mapping[str, object]
    ) -> FakeResponse:
        capture["runs"].cancel(str(capture["run_id"]))
        return _tool_response(_artifact_call("call_1"))

    turn = _start_turn(
        tmp_path / "data" / "index" / "zhifan.sqlite3",
        [cancel_then_ask, _final_response()],
        capture=capture,
    )
    settled = _settle(turn)

    assert settled.state == "cancelled", (
        "the test cancels inside the provider request; the run must settle "
        f"cancelled, got {settled.state!r}"
    )
    assert _artifact_rows(turn.db_path) == [], (
        "a cancel that lands before the tool executes must leave no artifact"
    )
    assert _artifact_ready(turn) == []


# ---------------------------------------------------------------------------
# The call identity a retry can actually reuse
# ---------------------------------------------------------------------------


def _unidentified_artifact_call(
    *, title: str = TITLE, blocks: Sequence[Mapping[str, object]] = BLOCKS
) -> dict[str, object]:
    """One ``tool_calls`` entry with **no** ``id`` field.

    OpenAI-compatible gateways are supposed to send one; a gateway that drops it
    gives the runtime nothing to dedupe on. Treating the per-round index as an
    identity would then silently merge two deliberate calls into one card.
    """

    return {
        "type": "function",
        "function": {
            "name": ARTIFACT_TOOL_WIRE,
            "arguments": json.dumps(
                {"title": title, "blocks": list(blocks)}, ensure_ascii=False
            ),
        },
    }


def _receipt_keys(db_path: Path, run_id: str) -> list[str]:
    with readonly_connection(db_path) as conn:
        return [
            str(row["idempotency_key"])
            for row in conn.execute(
                "SELECT idempotency_key FROM agent_actions WHERE run_id = ? ORDER BY rowid;",
                (run_id,),
            )
        ]


def test_a_call_without_a_reusable_id_does_not_invent_a_stable_one(
    tmp_path: Path,
) -> None:
    """No provider call id means no dedupe, never a recycled ``call_0``.

    The same round index (``call_1``) in two rounds is *not* the same logical
    call: it is the wire's positional label. If the runtime used it as the key,
    the second, deliberate request would be answered with the first card and the
    learner would silently lose the newer one. So each execution gets its own
    server-side identity, and no key is shared.
    """

    turn = _start_turn(
        tmp_path / "data" / "index" / "zhifan.sqlite3",
        [
            _tool_response(_unidentified_artifact_call()),
            _tool_response(_unidentified_artifact_call()),
            _final_response(),
        ],
    )
    settled = _settle(turn)
    rows = _artifact_rows(turn.db_path)

    assert settled.state == "completed", settled.error_message
    assert len(rows) == 2, (
        "two executions with no reusable id are two logical writes; a shared "
        f"stand-in key would collapse them into one, got {len(rows)}"
    )
    _assert_announced(turn, rows)

    keys = _receipt_keys(turn.db_path, turn.run_id)
    assert len(keys) == 2 and len(set(keys)) == 2, (
        "each execution must carry its own dispatch key; got " f"{keys}"
    )
    assert all(turn.run_id in key for key in keys), (
        f"every key must stay scoped to its run: {keys}"
    )


# ---------------------------------------------------------------------------
# Atomicity: the row, its receipt and its event are one commit
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Restart and event order on the real Native path
# ---------------------------------------------------------------------------


def test_a_restart_replays_from_the_receipt_not_from_memory(tmp_path: Path) -> None:
    """After a restart the retry must still find the committed result.

    The receipt and the event are rows, so a fresh store over the same file sees
    them: that is what makes "one card" a property of the database rather than of
    the process that happened to be running.
    """

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    turn = _start_turn(db_path, [_tool_response(_artifact_call("call_1")), _final_response()])
    settled = _settle(turn)
    assert settled.state == "completed", settled.error_message

    reopened = build_store(db_path)
    receipt = reopened.find_action(
        run_id=turn.run_id, idempotency_key=f"{turn.run_id}:call_1"
    )
    assert receipt is not None, "the retry key must be recoverable after a restart"
    assert receipt.status == "applied"
    rows = _artifact_rows(db_path)
    assert receipt.resource_ids == (rows[0]["id"],)

    ready = [
        event
        for event in reopened.list_events(turn.run_id, after_seq=0, limit=500)
        if event.type == "artifact_ready"
    ]
    assert len(ready) == 1
    refs = ConversationService(reopened).list_artifact_refs("conv-artifact-idempotency")
    assert [str(ref["artifactId"]) for ref in refs] == [rows[0]["id"]]


def test_the_artifact_is_announced_before_the_tool_result_reports_it(
    tmp_path: Path,
) -> None:
    """Event order: the card's event commits with the write, the report follows.

    ``artifact_ready`` is appended inside the dispatch transaction; the runtime
    then reports the tool result to the model. A client that pages the stream
    therefore always sees the card before the step that produced it, and the
    replay path adds no second event.
    """

    turn = _start_turn(
        tmp_path / "data" / "index" / "zhifan.sqlite3",
        [_tool_response(_artifact_call("call_1")), _final_response()],
    )
    settled = _settle(turn)
    assert settled.state == "completed", settled.error_message

    events = turn.store.list_events(turn.run_id, after_seq=0, limit=500)
    ready_seqs = [event.seq for event in events if event.type == "artifact_ready"]
    result_seqs = [event.seq for event in events if event.type == "tool_result"]
    assert len(ready_seqs) == 1 and len(result_seqs) == 1
    assert ready_seqs[0] < result_seqs[0], (
        "the event that makes the card openable must be committed before the "
        f"tool result is reported: ready={ready_seqs}, results={result_seqs}"
    )
