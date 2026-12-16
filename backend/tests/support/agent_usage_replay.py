"""Controlled gateway replay for Agent usage reconciliation evidence."""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.services.agent.agent_store import RUN_INPUT_REF_KIND
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import RUN_STATE_ORDER, EventType
from app.services.agent.runtime_registry import ConfigurableRuntimeProvider
from app.services.agent.usage_reconcile import reconcile_agent_usage
from app.services.agent.usage_service import ProviderProfileRegistry
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.storage import database
from tests.support import runtime_fixtures as fx
from tests.support.fake_openai_provider import (
    FakeOpenAIProvider,
    failure_reply,
    missing_usage_reply,
    reply_with_usage,
    tool_call_reply,
)

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent
TERMINAL_STATES = frozenset({"completed", "failed", "cancelled", "interrupted"})


def _wait_terminal(runs: Any, run_id: str, timeout: float = 30.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = runs.get_run(run_id)
        if str(record.state) in TERMINAL_STATES:
            return record
        time.sleep(0.02)
    raise RuntimeError(f"run {run_id} did not settle within {timeout}s")


def _git_value(*args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(REPO_ROOT), *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _gateway_script() -> list[dict[str, Any]]:
    tool_call = tool_call_reply("document_list", {}, call_id="call-1")
    tool_call["usage"] = {
        "prompt_tokens": 40,
        "completion_tokens": 10,
        "total_tokens": 50,
    }
    return [
        tool_call,
        reply_with_usage(
            "已读取资料并给出回答。",
            prompt_tokens=5,
            completion_tokens=3,
            total_tokens=8,
        ),
        failure_reply(503, "controlled gateway retry fixture"),
        reply_with_usage(
            "重试后完成的回答。",
            prompt_tokens=6,
            completion_tokens=2,
            total_tokens=8,
        ),
        missing_usage_reply("网关成功但没有返回 usage 的回答。"),
    ]


def run_controlled_replay(out_dir: Path) -> dict[str, Any]:
    """Run three DSH turns through a controlled gateway plus one unsettled turn."""

    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    runtime_dir = out_dir / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    prompt_log, call_log = fx.dsh_logs(runtime_dir)
    evidence: dict[str, Any]
    with FakeOpenAIProvider(script=_gateway_script()) as gateway:
        dsh, _patches = fx.dsh_runtime(
            runtime_dir,
            prompt_log=prompt_log,
            call_log=call_log,
            extra_env={
                "FAKE_DSH_MODE": "gateway_replay",
                "STUB_DSH_GATEWAY_URL": f"{gateway.base_url}/chat/completions",
                "STUB_DSH_GATEWAY_RETRIES": "1",
                "STUB_DSH_GATEWAY_MAX_STEPS": "4",
            },
        )
        profile = fx.profile(gateway.base_url)
        runtimes = ConfigurableRuntimeProvider()
        runtimes.register(dsh)
        services = build_services(
            store=build_store(db_path),
            db_path=db_path,
            profiles=ProviderProfileRegistry([profile]),
            runtimes=runtimes,
        )
        conversation = services.conversations.create(
            title="agent usage reconcile replay"
        )
        record1 = start_conversation_run(
            services=services,
            adapter=dsh,
            conversation_id=conversation.id,
            user_input="先查资料，再解释为什么 TCP 建连需要三次握手。",
        )
        settled1 = _wait_terminal(services.runs, record1.id)
        record2 = start_conversation_run(
            services=services,
            adapter=dsh,
            conversation_id=conversation.id,
            user_input="如果网关第一次失败，重试后回答同一个问题。",
        )
        settled2 = _wait_terminal(services.runs, record2.id)
        record3 = start_conversation_run(
            services=services,
            adapter=dsh,
            conversation_id=conversation.id,
            user_input="网关没有返回 usage 时，这一轮怎样记账？",
        )
        settled3 = _wait_terminal(services.runs, record3.id)

        run4_id = services.runs.new_run_id()
        run4_text = "第二轮上下文里尚未结算但已有 usage 的一轮。"
        run4 = services.runs.create_run(
            run_id=run4_id,
            conversation_id=conversation.id,
            user_input=run4_text,
            runtime_kind="dsh",
            config=profile.snapshot(),
            selected_tools=(),
            user_message=services.conversations.message(
                conversation.id,
                role="user",
                content=run4_text,
                refs=({"kind": RUN_INPUT_REF_KIND, "runId": run4_id},),
            ),
        )
        services.store.append_event(
            run_id=run4.id,
            event_type=EventType.USAGE,
            timestamp=datetime.now(UTC),
            payload={
                "prompt_tokens": 7,
                "completion_tokens": 3,
                "total_tokens": 10,
            },
        )

        before_calls = list(services.store.list_provider_calls(settled1.id))
        events1 = list(
            services.store.list_events(settled1.id, after_seq=0, limit=10_000)
        )
        replayed = services.usage.record_from_run(
            run_id=settled1.id,
            config=profile.snapshot(),
            events=events1,
            started_at=settled1.started_at,
            ended_at=settled1.finished_at,
            run_state=str(settled1.state),
        )
        after_calls = list(services.store.list_provider_calls(settled1.id))
        replay_facts = {
            "runId": settled1.id,
            "rowsBefore": len(before_calls),
            "rowsAfter": len(after_calls),
            "sameSettlementId": bool(
                before_calls
                and after_calls
                and before_calls[0].id == replayed.id == after_calls[0].id
            ),
            "tokensBefore": before_calls[0].total_tokens if before_calls else None,
            "tokensAfter": after_calls[0].total_tokens if after_calls else None,
        }
        ledger = gateway.capture.ledger()
    (out_dir / "gateway-ledger.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in ledger),
        encoding="utf-8",
    )
    all_runs = list(
        services.store.list_runs_in_states(
            frozenset(str(state) for state in RUN_STATE_ORDER)
        )
    )
    created = [run.created_at for run in all_runs]
    finished = [run.finished_at for run in all_runs if run.finished_at is not None]
    since = min(created) - timedelta(seconds=1)
    until = max([datetime.now(UTC), *finished]) + timedelta(seconds=30)
    captured_at = datetime.now(UTC)
    report = reconcile_agent_usage(
        services.store,
        since=since,
        until=until,
        conversation_id=conversation.id,
        gateway_attempts=ledger,
        now=captured_at,
    )
    evidence = {
        "schema": "agent-usage-reconcile-evidence-v1",
        "capturedAt": captured_at.isoformat(),
        "candidate": {
            "head": _git_value("rev-parse", "HEAD"),
            "tree": _git_value("rev-parse", "HEAD^{tree}"),
        },
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
        "replay": {
            "conversationId": conversation.id,
            "runs": {
                "toolCallTurn": {
                    "runId": settled1.id,
                    "state": str(settled1.state),
                },
                "failedRetryTurn": {
                    "runId": settled2.id,
                    "state": str(settled2.state),
                },
                "missingUsageTurn": {
                    "runId": settled3.id,
                    "state": str(settled3.state),
                },
                "unsettledUsageTurn": {
                    "runId": run4.id,
                    "state": str(run4.state),
                },
            },
            "settlementReplay": replay_facts,
            "gatewayLedgerRecords": len(ledger),
        },
        "reconcile": report,
    }
    (out_dir / "report.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return evidence


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="evidence directory under the worktree .logs tree",
    )
    args = parser.parse_args(argv)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = args.out or (REPO_ROOT / ".logs" / "agent-usage-reconcile" / stamp)
    evidence = run_controlled_replay(out_dir)
    report = evidence["reconcile"]
    summary = {
        "evidenceDir": str(out_dir),
        "metrics": report["metrics"],
        "gateway": report["gateway"],
        "runs": [
            {
                "runId": run["runId"],
                "state": run["state"],
                "usageEvents": run["usageEvents"],
                "settlementRows": run["settlementRows"],
                "settlementState": run["settlement"]["state"],
                "tokensMatch": run["tokensMatch"],
                "gatewayAttempts": run["gateway"]["attempts"],
                "gatewayFailures": run["gateway"]["failures"],
                "gatewayRetriedFailures": run["gateway"]["retriedFailures"],
                "gatewaySuccessWithoutUsage": run["gateway"]["successWithoutUsage"],
                "explanations": run["explanations"],
                "discrepancies": run["discrepancies"],
            }
            for run in report["runs"]
        ],
        "settlementReplay": evidence["replay"]["settlementReplay"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    has_discrepancy = any(run["discrepancies"] for run in report["runs"])
    return 1 if has_discrepancy else 0


if __name__ == "__main__":
    raise SystemExit(main())
