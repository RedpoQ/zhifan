"""Agent usage reconciliation: turns, usage events, settlement rows and HTTP."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from app.services.agent.agent_store import ConversationRecord, RunRecord
from app.services.agent.fake_runtime import (
    FakeRuntime,
    ScriptedEvent,
    tool_proposed,
    tool_result,
)
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RunState,
    RuntimeOutcome,
)
from app.services.agent.usage_reconcile import (
    parse_gateway_attempts,
    reconcile_agent_usage,
)
from app.services.agent.usage_service import UsageService
from app.services.agent_store_sqlite import build_store
from app.storage import database
from tests.agent_support import START, default_profile, make_services
from tests.support.agent_usage_replay import run_controlled_replay

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "backend" / "scripts" / "agent_usage_reconcile.py"


def _usage(prompt: int, completion: int, total: int) -> ScriptedEvent:
    return ScriptedEvent(
        EventType.USAGE,
        {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": total,
        },
    )


def _start(services, runtime: FakeRuntime, *, user_input: str = "解释 TCP 三次握手"):
    conversation = services.conversations.create(title="usage reconcile")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input=user_input,
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    return services.runs.start_run(record.id, adapter=runtime)


def _window() -> tuple[datetime, datetime]:
    return START - timedelta(seconds=1), START + timedelta(minutes=5)


def test_multiple_usage_events_settle_once_and_replay_keeps_tokens() -> None:
    runtime = FakeRuntime(
        script=[
            tool_proposed("document_list", callId="call-1"),
            tool_result("document_list", callId="call-1"),
            _usage(40, 10, 50),
            _usage(5, 3, 8),
        ],
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="回答完成"
        ),
    )
    services, store, clock = make_services(runtime=runtime, profile=default_profile())
    clock.advance(1)
    record = _start(services, runtime)
    clock.advance(1)
    settled = services.runs.get_run(record.id)

    calls = store.list_provider_calls(record.id)
    assert len(calls) == 1
    assert (
        calls[0].prompt_tokens,
        calls[0].completion_tokens,
        calls[0].total_tokens,
    ) == (45, 13, 58)
    events = list(store.list_events(record.id, after_seq=0, limit=10_000))
    replayed = services.usage.record_from_run(
        run_id=record.id,
        config=default_profile().snapshot(),
        events=events,
        started_at=settled.started_at,
        ended_at=settled.finished_at,
        run_state=str(settled.state),
    )
    again = services.usage.record_from_run(
        run_id=record.id,
        config=default_profile().snapshot(),
        events=events,
        started_at=settled.started_at,
        ended_at=settled.finished_at,
        run_state=str(settled.state),
    )
    assert replayed.id == calls[0].id == again.id
    after = store.list_provider_calls(record.id)
    assert len(after) == 1
    assert (
        after[0].prompt_tokens,
        after[0].completion_tokens,
        after[0].total_tokens,
    ) == (45, 13, 58)

    since, until = _window()
    report = reconcile_agent_usage(
        store,
        since=since,
        until=until,
        gateway_attempts=None,
        now=START + timedelta(seconds=10),
    )
    (run,) = report["runs"]
    assert run["usageEvents"] == 2
    assert run["settlementRows"] == 1
    assert run["settlement"]["state"] == "settled"
    assert run["settlement"]["tokens"] == {
        "usageSource": "provider",
        "promptTokens": 45,
        "completionTokens": 13,
        "totalTokens": 58,
    }
    assert run["tokensMatch"] is True
    assert run["discrepancies"] == []
    assert report["metrics"]["totalTokens"]["value"] == 58


def test_unsettled_usage_is_explained_as_pending_not_missing() -> None:
    runtime = FakeRuntime(mode="hang", script=[_usage(7, 3, 10)])
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if any(event.type == "usage" for event in store.list_events(record.id)):
            break
        time.sleep(0.02)
    try:
        since, until = _window()
        report = reconcile_agent_usage(
            store,
            since=since,
            until=until,
            gateway_attempts=None,
            now=START + timedelta(seconds=10),
        )
        (run,) = report["runs"]
        assert run["state"] == "running"
        assert run["usageEvents"] == 1
        assert run["settlementRows"] == 0
        assert run["settlement"]["state"] == "unsettled_usage_pending"
        assert (
            "usage events exist while the run is still active"
            in run["settlement"]["explanation"]
        )
        assert "unsettled_usage_pending" in run["explanations"]
        assert run["discrepancies"] == []
    finally:
        services.runs.cancel(record.id, reason="test-cleanup")


def test_gateway_retry_and_missing_usage_are_separated_from_settlement_rows() -> None:
    retry_runtime = FakeRuntime(
        script=[_usage(6, 2, 8)],
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="重试后回答"
        ),
    )
    services, store, _clock = make_services(
        runtime=retry_runtime, profile=default_profile()
    )
    retry_run = _start(services, retry_runtime)
    missing_runtime = FakeRuntime(
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="没有 usage"
        )
    )
    missing_run = _start(services, missing_runtime)
    since, until = START - timedelta(seconds=1), START + timedelta(minutes=5)
    ledger = [
        {
            "startedAt": (START + timedelta(milliseconds=100)).isoformat(),
            "session": f"zhifan-{retry_run.id}",
            "status": 503,
            "hasUsage": None,
        },
        {
            "startedAt": (START + timedelta(milliseconds=300)).isoformat(),
            "session": f"zhifan-{retry_run.id}",
            "status": 200,
            "hasUsage": True,
        },
        {
            "startedAt": (START + timedelta(milliseconds=500)).isoformat(),
            "session": f"zhifan-{missing_run.id}",
            "status": 200,
            "hasUsage": False,
        },
    ]
    report = reconcile_agent_usage(
        store,
        since=since,
        until=until,
        gateway_attempts=ledger,
        now=START + timedelta(seconds=10),
    )
    runs = {run["runId"]: run for run in report["runs"]}
    retry = runs[retry_run.id]
    assert retry["settlementRows"] == 1
    assert retry["gateway"]["attempts"] == 2
    assert retry["gateway"]["failures"] == 1
    assert retry["gateway"]["retriedFailures"] == 1
    assert retry["gateway"]["successes"] == 1
    assert "failed_attempt_retried_at_gateway" in retry["explanations"]
    assert "requests_exceed_settlement_rows" in retry["explanations"]
    missing = runs[missing_run.id]
    assert missing["usageEvents"] == 0
    assert missing["settlementRows"] == 1
    assert missing["settlement"]["tokens"]["usageSource"] == "unknown"
    assert missing["gateway"]["successWithoutUsage"] == 1
    assert "gateway_success_without_usage" in missing["explanations"]
    assert missing["discrepancies"] == []
    assert report["metrics"]["gatewayHttpAttempts"]["value"] == 3
    assert report["gateway"]["attributedAttempts"] == 3
    assert report["metrics"]["totalTokens"]["value"] is None
    assert (
        "settlement_usage_unknown"
        in report["metrics"]["totalTokens"]["unknownReason"]
    )


def test_missing_gateway_ledger_keeps_request_count_unknown() -> None:
    runtime = FakeRuntime(
        script=[_usage(10, 5, 15)],
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="回答"
        ),
    )
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())
    _start(services, runtime)
    since, until = _window()
    report = reconcile_agent_usage(
        store,
        since=since,
        until=until,
        gateway_attempts=None,
        now=START + timedelta(seconds=10),
    )
    metric = report["metrics"]["gatewayHttpAttempts"]
    assert metric["value"] is None
    assert "gateway_ledger_missing" in metric["unknownReason"][0]
    assert "inferred from run rows" in metric["unknownReason"][0]
    (run,) = report["runs"]
    assert run["gateway"]["attempts"] is None
    assert run["gateway"]["unknownReason"] == "gateway_ledger_missing"
    assert any(
        item["path"] == "requests_without_gateway_ledger"
        for item in report["uncoveredPaths"]
    )


def test_duplicate_or_mismatched_settlement_is_reported() -> None:
    store = MemoryAgentStore()
    conversation = store.create_conversation(
        ConversationRecord(
            id="conv-1", title="reconcile", created_at=START, updated_at=START
        )
    )
    store.insert_run(
        RunRecord(
            id="run-1",
            conversation_id=conversation.id,
            state=RunState.RUNNING,
            runtime_kind="fake",
            config={},
            user_input="x",
            created_at=START,
            updated_at=START,
            started_at=START,
        )
    )
    store.append_event(
        run_id="run-1",
        event_type=EventType.USAGE,
        timestamp=START,
        payload={
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
        },
    )
    store.transition_run(
        "run-1",
        allowed_from=frozenset({RunState.RUNNING}),
        to_state=RunState.COMPLETED,
        now=START,
        fields={"finished_at": START, "finish_reason": "completed"},
    )
    usage = UsageService(store, clock=lambda: START)
    usage.record_from_run(
        run_id="run-1",
        config=default_profile().snapshot(),
        events=list(store.list_events("run-1")),
        started_at=START,
        ended_at=START,
        run_state="completed",
    )
    store.record_provider_call(
        store.list_provider_calls("run-1")[0].__class__(
            id="call-extra",
            run_id="run-1",
            provider_profile_id="profile-test",
            provider="deepseek-official",
            model_id="deepseek-v4-flash",
            started_at=START,
            ended_at=START,
            status="ok",
            prompt_tokens=99,
            completion_tokens=1,
            total_tokens=100,
            usage_source="provider",
            cost_estimate=None,
            cost_currency=None,
            price_version=None,
        )
    )
    since, until = _window()
    report = reconcile_agent_usage(
        store, since=since, until=until, gateway_attempts=None, now=START
    )
    (run,) = report["runs"]
    assert run["settlementRows"] == 2
    assert run["settlement"]["state"] == "duplicate"
    assert "duplicate_settlement" in run["discrepancies"]
    assert run["tokensMatch"] is None

    mismatch_store = MemoryAgentStore()
    mismatch_store.create_conversation(conversation)
    mismatch_store.insert_run(
        RunRecord(
            id="run-2",
            conversation_id=conversation.id,
            state=RunState.RUNNING,
            runtime_kind="fake",
            config={},
            user_input="x",
            created_at=START,
            updated_at=START,
            started_at=START,
        )
    )
    mismatch_store.append_event(
        run_id="run-2",
        event_type=EventType.USAGE,
        timestamp=START,
        payload={
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
        },
    )
    mismatch_store.transition_run(
        "run-2",
        allowed_from=frozenset({RunState.RUNNING}),
        to_state=RunState.COMPLETED,
        now=START,
        fields={"finished_at": START, "finish_reason": "completed"},
    )
    mismatch_store.record_provider_call(
        store.list_provider_calls("run-1")[0].__class__(
            id="call-mismatch",
            run_id="run-2",
            provider_profile_id="profile-test",
            provider="deepseek-official",
            model_id="deepseek-v4-flash",
            started_at=START,
            ended_at=START,
            status="ok",
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=99,
            usage_source="provider",
            cost_estimate=None,
            cost_currency=None,
            price_version=None,
        )
    )
    mismatch = reconcile_agent_usage(
        mismatch_store, since=since, until=until, gateway_attempts=None, now=START
    )
    (bad,) = mismatch["runs"]
    assert bad["tokensMatch"] is False
    assert "token_mismatch" in bad["discrepancies"]


def test_gateway_parse_counts_malformed_rows_without_reading_text() -> None:
    parsed, malformed = parse_gateway_attempts(
        [
            {
                "startedAt": START.isoformat(),
                "session": "zhifan-run-1",
                "status": 200,
                "hasUsage": True,
                "body": {"prompt": "must not be copied"},
                "authorization": "Bearer secret-must-not-be-copied",
            },
            {"session": "missing-time", "status": 200},
        ]
    )
    assert malformed == 1
    assert len(parsed) == 1
    assert parsed[0].session == "zhifan-run-1"
    assert parsed[0].has_usage is True


def test_controlled_gateway_tool_replay_reconciles_all_four_run_shapes(
    tmp_path: Path,
) -> None:
    evidence = run_controlled_replay(tmp_path)
    report = evidence["reconcile"]
    ids = evidence["replay"]["runs"]
    runs = {run["runId"]: run for run in report["runs"]}

    tool_turn = runs[ids["toolCallTurn"]["runId"]]
    assert tool_turn["state"] == "completed"
    assert tool_turn["usageEvents"] == 2
    assert tool_turn["settlementRows"] == 1
    assert tool_turn["settlement"]["tokens"] == {
        "usageSource": "provider",
        "promptTokens": 45,
        "completionTokens": 13,
        "totalTokens": 58,
    }
    assert tool_turn["tokensMatch"] is True
    assert tool_turn["gateway"]["attempts"] == 2
    assert tool_turn["gateway"]["successes"] == 2
    assert "requests_exceed_settlement_rows" in tool_turn["explanations"]

    retry_turn = runs[ids["failedRetryTurn"]["runId"]]
    assert retry_turn["state"] == "completed"
    assert retry_turn["usageEvents"] == 1
    assert retry_turn["settlementRows"] == 1
    assert retry_turn["settlement"]["tokens"]["totalTokens"] == 8
    assert retry_turn["tokensMatch"] is True
    assert retry_turn["gateway"]["attempts"] == 2
    assert retry_turn["gateway"]["failures"] == 1
    assert retry_turn["gateway"]["retriedFailures"] == 1
    assert retry_turn["gateway"]["successes"] == 1
    assert "failed_attempt_retried_at_gateway" in retry_turn["explanations"]
    assert retry_turn["discrepancies"] == []

    missing_turn = runs[ids["missingUsageTurn"]["runId"]]
    assert missing_turn["state"] == "completed"
    assert missing_turn["usageEvents"] == 0
    assert missing_turn["settlementRows"] == 1
    assert missing_turn["settlement"]["tokens"]["usageSource"] == "unknown"
    assert missing_turn["tokensMatch"] is None
    assert missing_turn["gateway"]["attempts"] == 1
    assert missing_turn["gateway"]["successWithoutUsage"] == 1
    assert "gateway_success_without_usage" in missing_turn["explanations"]
    assert missing_turn["discrepancies"] == []

    unsettled_turn = runs[ids["unsettledUsageTurn"]["runId"]]
    assert unsettled_turn["state"] == "queued"
    assert unsettled_turn["usageEvents"] == 1
    assert unsettled_turn["settlementRows"] == 0
    assert unsettled_turn["settlement"]["state"] == "unsettled_usage_pending"
    assert unsettled_turn["discrepancies"] == []

    replay = evidence["replay"]["settlementReplay"]
    assert replay["rowsBefore"] == 1
    assert replay["rowsAfter"] == 1
    assert replay["sameSettlementId"] is True
    assert replay["tokensBefore"] == replay["tokensAfter"] == 58

    metrics = report["metrics"]
    assert metrics["userTurns"]["value"] == 4
    assert metrics["settlementRows"]["value"] == 3
    assert metrics["usageEvents"]["value"] == 4
    assert metrics["gatewayHttpAttempts"]["value"] == 5
    assert metrics["totalTokens"]["value"] is None
    for key in metrics:
        assert metrics[key]["source"]
        assert metrics[key]["timeWindow"]["from"]
        assert metrics[key]["joinKey"]
    assert report["gateway"]["ledgerRecords"] == 5
    assert report["gateway"]["attributedAttempts"] == 5
    assert report["gateway"]["unmatchedAttempts"] == 0
    assert all(not run["discrepancies"] for run in report["runs"])

    ledger_text = (tmp_path / "gateway-ledger.jsonl").read_text(encoding="utf-8")
    report_text = (tmp_path / "report.json").read_text(encoding="utf-8")
    for text_value in ("Authorization", '"body"', "三次握手", "尚未结算", "secret"):
        assert text_value not in ledger_text
    for text_value in ("三次握手", "尚未结算", "网关第一次失败"):
        assert text_value not in report_text


def test_cli_prints_reproducible_json_report(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    store = build_store(db_path)
    conversation = store.create_conversation(
        ConversationRecord(
            id="conv-cli", title="cli", created_at=START, updated_at=START
        )
    )
    store.insert_run(
        RunRecord(
            id="run-cli",
            conversation_id=conversation.id,
            state=RunState.RUNNING,
            runtime_kind="fake",
            config={},
            user_input="x",
            created_at=START,
            updated_at=START,
            started_at=START,
        )
    )
    store.append_event(
        run_id="run-cli",
        event_type=EventType.USAGE,
        timestamp=START,
        payload={
            "prompt_tokens": 4,
            "completion_tokens": 2,
            "total_tokens": 6,
        },
    )
    store.transition_run(
        "run-cli",
        allowed_from=frozenset({RunState.RUNNING}),
        to_state=RunState.COMPLETED,
        now=START,
        fields={"finished_at": START, "finish_reason": "completed"},
    )
    UsageService(store, clock=lambda: START).record_from_run(
        run_id="run-cli",
        config=default_profile().snapshot(),
        events=list(store.list_events("run-cli")),
        started_at=START,
        ended_at=START,
        run_state="completed",
    )
    ledger = tmp_path / "gateway.jsonl"
    ledger.write_text(
        json.dumps(
            {
                "startedAt": START.isoformat(),
                "session": "zhifan-run-cli",
                "status": 200,
                "hasUsage": True,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    out = tmp_path / "report.json"
    completed = subprocess.run(
        [
            sys.executable,
            str(CLI),
            "--db",
            str(db_path),
            "--gateway-ledger",
            str(ledger),
            "--since",
            (START - timedelta(seconds=1)).isoformat(),
            "--until",
            (START + timedelta(seconds=1)).isoformat(),
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    body = json.loads(completed.stdout)
    assert body["schema"] == "agent-usage-reconcile-v1"
    assert body["metrics"]["usageEvents"]["value"] == 1
    assert body["metrics"]["totalTokens"]["value"] == 6
    assert body["metrics"]["gatewayHttpAttempts"]["value"] == 1
    assert out.is_file()
    assert json.loads(out.read_text(encoding="utf-8"))["schema"] == body["schema"]
