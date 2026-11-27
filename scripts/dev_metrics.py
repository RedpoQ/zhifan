#!/usr/bin/env python3
"""Read-only development telemetry from Pi sessions and optional Herdr snapshots."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

UNKNOWN = "UNKNOWN"
TOKEN_FIELDS = {
    "input_tokens": "input",
    "output_tokens": "output",
    "cache_read_tokens": "cacheRead",
    "cache_write_tokens": "cacheWrite",
    "total_tokens": "totalTokens",
}
SAFE_ID = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
ISSUE_REF = re.compile(r"(?i)\bissues?\s*#?\s*(\d+)\b")
PR_REF = re.compile(r"(?i)\b(?:pr|pull requests?)\s*#?\s*(\d+)\b")
CLOSES_REF = re.compile(r"(?im)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s*#(\d+)\b")
COMMAND_START = r"(?:^|[;&|]\s*)(?:(?:env|sudo|timeout)\s+\S+\s+)*"
TEST_COMMAND = re.compile(
    COMMAND_START + r"(?:bash\s+)?(?:[^\s;|&]*/)?(?:pytest|vitest|verify\.sh)(?:\s|$)"
    r"|" + COMMAND_START + r"(?:npm\s+(?:run\s+)?test|cargo\s+test)(?:\s|$)"
    r"|" + COMMAND_START + r"(?:npx|pnpm(?:\s+exec)?|yarn)\s+vitest(?:\s|$)"
    r"|" + COMMAND_START + r"(?:[^\s;|&]*/)?(?:python\S*|backend-python\.sh)\s+(?:-\S+\s+)*-m\s+pytest(?:\s|$)",
    re.MULTILINE,
)


class MetricsError(Exception):
    pass


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def safe_id(value: Any) -> str | None:
    return value if isinstance(value, str) and SAFE_ID.fullmatch(value) else None


def sum_known(values: list[int | float]) -> int | float:
    return sum(values)


def sum_complete(values: list[Any]) -> int | float | str:
    return sum(values) if values and all(is_number(value) for value in values) else UNKNOWN


def instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def text_blocks(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            item.get("text", "") for item in content if isinstance(item, dict) and isinstance(item.get("text"), str)
        )
    return ""


def active_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Follow parentId from the last complete entry, excluding abandoned branches."""
    if not entries:
        return []
    by_id = {entry.get("id"): entry for entry in entries if isinstance(entry.get("id"), str)}
    current = entries[-1]
    seen: set[str] = set()
    chain: list[dict[str, Any]] = []
    while isinstance(current, dict):
        entry_id = current.get("id")
        if isinstance(entry_id, str):
            if entry_id in seen:
                raise MetricsError("cycle in Pi session parentId chain")
            seen.add(entry_id)
        chain.append(current)
        parent_id = current.get("parentId")
        if parent_id is None:
            break
        current = by_id.get(parent_id)
        if current is None:
            raise MetricsError("missing parent in Pi session parentId chain")
    return list(reversed(chain))


def read_session(path: Path) -> tuple[list[dict[str, Any]], bool]:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise MetricsError(f"cannot read session: {type(exc).__name__}") from exc
    entries: list[dict[str, Any]] = []
    truncated_tail = False
    lines = raw.splitlines(keepends=True)
    for index, line in enumerate(lines, 1):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            if index == len(lines) and not line.endswith(("\n", "\r")):
                truncated_tail = True
                break
            raise MetricsError(f"invalid session JSON at line {index}") from exc
        if not isinstance(entry, dict):
            raise MetricsError(f"session entry at line {index} is not an object")
        entries.append(entry)
    if not entries:
        raise MetricsError("session has no complete entries")
    return entries, truncated_tail


def command_surface(command: str) -> str:
    """Drop heredoc bodies so Python/source text is not counted as shell execution."""
    lines = command.splitlines()
    surface: list[str] = []
    delimiter: str | None = None
    for line in lines:
        if delimiter is not None:
            if line.strip() == delimiter:
                delimiter = None
            continue
        surface.append(line)
        match = re.search(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1", line)
        if match:
            delimiter = match.group(2)
    return "\n".join(surface)


def test_like_call(call: dict[str, Any]) -> bool:
    if call.get("name") != "bash":
        return False
    arguments = call.get("arguments")
    command = arguments.get("command") if isinstance(arguments, dict) else None
    return isinstance(command, str) and bool(TEST_COMMAND.search(command_surface(command)))


def usage_tokens(messages: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, int]]:
    records = [message.get("usage") for message in messages]
    coverage = {"assistant_messages": len(messages), "messages_with_usage": 0, "messages_with_cost": 0}
    tokens: dict[str, Any] = {}
    for output_name, source_name in TOKEN_FIELDS.items():
        values = [
            record.get(source_name) if isinstance(record, dict) else None
            for record in records
        ]
        tokens[output_name] = sum(values) if values and all(is_int(value) for value in values) else UNKNOWN
    for record in records:
        if isinstance(record, dict) and is_int(record.get("totalTokens")):
            coverage["messages_with_usage"] += 1
        if isinstance(record, dict) and isinstance(record.get("cost"), dict):
            coverage["messages_with_cost"] += 1
    return tokens, coverage


def costs(messages: list[dict[str, Any]]) -> dict[str, Any]:
    catalog: list[float] = []
    provider: list[float] = []
    incomplete = False
    for message in messages:
        record = message.get("usage")
        cost = record.get("cost") if isinstance(record, dict) else None
        if not isinstance(cost, dict) or not is_number(cost.get("total")):
            incomplete = True
            continue
        if cost.get("totalFromProvider") is False:
            catalog.append(cost["total"])
        elif cost.get("totalFromProvider") is True:
            provider.append(cost["total"])
        else:
            incomplete = True
    return {
        "actual_usd": UNKNOWN,
        "subscription_usage": UNKNOWN,
        "catalog_estimate_usd": round(sum(catalog), 8) if catalog and not incomplete else UNKNOWN,
        "provider_reported_usd": round(sum(provider), 8) if provider and not incomplete else UNKNOWN,
        "coverage": "partial" if incomplete else "complete",
        "basis": "Pi usage.cost; catalog estimates are not invoices; zero does not imply subscription",
    }


def summarize_entries(
    entries: list[dict[str, Any]],
    *,
    session_id: str = UNKNOWN,
    parent_session_id: str = UNKNOWN,
    total_entries: int | None = None,
    truncated_tail: bool = False,
) -> dict[str, Any]:
    active = active_entries(entries)
    messages = [entry.get("message") for entry in active if entry.get("type") == "message"]
    messages = [message for message in messages if isinstance(message, dict)]
    assistants = [message for message in messages if message.get("role") == "assistant"]
    results = [message for message in messages if message.get("role") == "toolResult"]
    users = [message for message in messages if message.get("role") == "user"]

    calls: list[dict[str, Any]] = []
    board_agents: set[str] = set()
    for message in assistants:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "toolCall":
                continue
            call = {"id": block.get("id"), "name": block.get("name"), "arguments": block.get("arguments")}
            calls.append(call)
            if call["name"] == "herdr_task_board" and isinstance(call["arguments"], dict):
                steps = call["arguments"].get("steps")
                if isinstance(steps, list):
                    for step in steps:
                        agent = safe_id(step.get("agent")) if isinstance(step, dict) else None
                        if agent:
                            board_agents.add(agent)

    result_by_id = {
        result.get("toolCallId"): result
        for result in results
        if isinstance(result.get("toolCallId"), str)
    }
    matched_results = [result_by_id[call["id"]] for call in calls if call["id"] in result_by_id]
    durations = [result.get("durationMs") for result in matched_results]
    known_durations = [value for value in durations if is_number(value)]
    test_calls = [call for call in calls if test_like_call(call)]
    test_results = [result_by_id[call["id"]] for call in test_calls if call["id"] in result_by_id]
    test_durations = [result.get("durationMs") for result in test_results]
    herdr_checks = [call for call in calls if call.get("name") == "herdr_task_check"]
    herdr_results = [result_by_id[call["id"]] for call in herdr_checks if call["id"] in result_by_id]
    herdr_durations = [result.get("durationMs") for result in herdr_results]

    models: dict[tuple[str, str], int] = Counter()
    for message in assistants:
        provider = safe_id(message.get("provider")) or UNKNOWN
        model = safe_id(message.get("model")) or UNKNOWN
        models[(provider, model)] += 1

    timestamps = [instant(entry.get("timestamp")) for entry in active]
    valid_times = [value for value in timestamps if value is not None]
    span = {
        "start": min(valid_times).isoformat() if valid_times else UNKNOWN,
        "end": max(valid_times).isoformat() if valid_times else UNKNOWN,
        "seconds": round((max(valid_times) - min(valid_times)).total_seconds(), 3) if valid_times else UNKNOWN,
    }
    mentioned_issues = sorted({int(value) for message in users for value in ISSUE_REF.findall(text_blocks(message.get("content")))})
    mentioned_prs = sorted({int(value) for message in users for value in PR_REF.findall(text_blocks(message.get("content")))})
    tokens, coverage = usage_tokens(assistants)
    stop_reasons = Counter(
        safe_id(message.get("stopReason")) or UNKNOWN for message in assistants
    )

    return {
        "session_id": session_id,
        "parent_session_id": parent_session_id,
        "role": "subagent" if parent_session_id != UNKNOWN else "standalone",
        "entries": {"recorded": total_entries if total_entries is not None else len(entries), "active_branch": len(active), "truncated_tail": truncated_tail},
        "models": [
            {"provider": provider, "model": model, "recorded_model_requests": count}
            for (provider, model), count in sorted(models.items())
        ],
        "recorded_model_requests": len(assistants),
        "tokens": tokens,
        "usage_coverage": coverage,
        "costs": costs(assistants),
        "observed_span": span,
        "task_wall_seconds": UNKNOWN,
        "task_result": UNKNOWN,
        "tool_calls": len(calls),
        "tool_results": len(results),
        "tool_duration_ms": sum_known(known_durations),
        "tool_duration_coverage": f"{len(known_durations)}/{len(calls)}",
        "tool_errors": sum(result.get("isError") is True for result in results),
        "test_command_invocations": len(test_calls),
        "test_command_duration_ms": sum_known([value for value in test_durations if is_number(value)]),
        "test_command_duration_coverage": f"{sum(is_number(value) for value in test_durations)}/{len(test_calls)}",
        "test_command_tool_errors": sum(result.get("isError") is True for result in test_results),
        "herdr_check_invocations": len(herdr_checks),
        "herdr_check_duration_ms": sum_known([value for value in herdr_durations if is_number(value)]),
        "herdr_check_duration_coverage": f"{sum(is_number(value) for value in herdr_durations)}/{len(herdr_checks)}",
        "herdr_board_agent_ids_mentioned": sorted(board_agents),
        "stop_reasons": dict(sorted(stop_reasons.items())),
        "mentioned_issues": mentioned_issues,
        "mentioned_prs": mentioned_prs,
        "provider_retries": UNKNOWN,
        "rework_records": UNKNOWN,
        "attribution_note": "Mentions are not task attribution; explicit selectors label the selected sessions, not individual turns.",
    }


def summarize_file(path: Path) -> dict[str, Any]:
    entries, truncated = read_session(path)
    header = next((entry for entry in entries if entry.get("type") == "session"), {})
    session_id = safe_id(header.get("id")) or UNKNOWN
    match = re.search(r"/pstack/([^/]+)/agents/", str(path))
    parent = safe_id(match.group(1)) if match else UNKNOWN
    return summarize_entries(
        entries,
        session_id=session_id,
        parent_session_id=parent,
        total_entries=len(entries),
        truncated_tail=truncated,
    )


def detect_repo() -> str | None:
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    remote = result.stdout.strip()
    match = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", remote)
    return match.group(1) if match else None


def github_metadata(repo: str | None, issue: int | None, pr: int | None) -> dict[str, Any]:
    output: dict[str, Any] = {"status": "not_requested", "issue": UNKNOWN, "pull_request": UNKNOWN}
    if issue is None and pr is None:
        return output
    if not repo:
        output["status"] = "unavailable"
        output["reason"] = "repository could not be detected; pass --repo"
        return output
    try:
        if issue is not None:
            result = subprocess.run(
                ["gh", "issue", "view", str(issue), "--repo", repo, "--json", "number,url,state"],
                check=True,
                capture_output=True,
                text=True,
                timeout=20,
            )
            data = json.loads(result.stdout)
            output["issue"] = {key: data.get(key, UNKNOWN) for key in ("number", "url", "state")}
        if pr is not None:
            result = subprocess.run(
                ["gh", "pr", "view", str(pr), "--repo", repo, "--json", "number,url,state,mergedAt,headRefName,baseRefName,body"],
                check=True,
                capture_output=True,
                text=True,
                timeout=20,
            )
            data = json.loads(result.stdout)
            output["pull_request"] = {
                key: data.get(key, UNKNOWN) for key in ("number", "url", "state", "mergedAt", "headRefName", "baseRefName")
            }
            output["pull_request"]["closed_issues"] = sorted({int(value) for value in CLOSES_REF.findall(data.get("body") or "")})
        output["status"] = "ok"
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        output["status"] = "unavailable"
        output["reason"] = "GitHub metadata unavailable; no credential or stderr is printed"
    return output


def herdr_summary(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {"status": "not_provided", "task_wall_seconds": UNKNOWN}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        terminals = data.get("terminals")
        if not isinstance(terminals, list):
            raise ValueError
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return {"status": "unavailable", "task_wall_seconds": UNKNOWN}
    agents = Counter()
    states = Counter()
    durations: list[float] = []
    for terminal in terminals:
        if not isinstance(terminal, dict):
            continue
        states[safe_id(terminal.get("state")) or UNKNOWN] += 1
        agent = safe_id(terminal.get("agent"))
        if agent and agent not in {"bash", "shell", "sh"}:
            agents[agent] += 1
        start, end = terminal.get("created_ms"), terminal.get("finished_ms")
        if is_number(start) and is_number(end) and end >= start:
            durations.append((end - start) / 1000)
    return {
        "status": "ok",
        "terminal_count": len(terminals),
        "agent_terminals": sum(agents.values()),
        "agent_kinds": dict(sorted(agents.items())),
        "states": dict(sorted(states.items())),
        "finished_terminal_wall_seconds": round(sum(durations), 3) if durations and len(durations) == len(terminals) else UNKNOWN,
        "task_wall_seconds": UNKNOWN,
        "attribution": "Herdr snapshot has no reliable Pi-session join key; counts are not task-attributed.",
    }


def totals(sessions: list[dict[str, Any]]) -> dict[str, Any]:
    def total(field: str) -> int | float | str:
        return sum_complete([session[field] for session in sessions])

    def complete_duration(session: dict[str, Any], prefix: str) -> int | float | str:
        count = session[f"{prefix}_invocations"]
        coverage = session[f"{prefix}_duration_coverage"]
        return session[f"{prefix}_duration_ms"] if coverage == f"{count}/{count}" else UNKNOWN

    token_totals = {
        field: sum_complete([session["tokens"][field] for session in sessions])
        for field in TOKEN_FIELDS
    }
    starts = [session["observed_span"]["start"] for session in sessions]
    ends = [session["observed_span"]["end"] for session in sessions]
    valid_starts = [instant(value) for value in starts if instant(value) is not None]
    valid_ends = [instant(value) for value in ends if instant(value) is not None]
    return {
        "agent_sessions": len(sessions),
        "recorded_model_requests": total("recorded_model_requests"),
        "tokens": token_totals,
        "observed_span_seconds_sum": sum_complete([session["observed_span"]["seconds"] for session in sessions]),
        "combined_observed_span_seconds": round((max(valid_ends) - min(valid_starts)).total_seconds(), 3) if valid_starts and valid_ends else UNKNOWN,
        "tool_calls": total("tool_calls"),
        "tool_errors": total("tool_errors"),
        "test_command_invocations": total("test_command_invocations"),
        "test_command_duration_ms": sum_complete([complete_duration(session, "test_command") for session in sessions]),
        "herdr_check_invocations": total("herdr_check_invocations"),
        "herdr_check_duration_ms": sum_complete([complete_duration(session, "herdr_check") for session in sessions]),
        "task_wall_seconds": UNKNOWN,
        "task_result": UNKNOWN,
        "provider_retries": UNKNOWN,
        "rework_records": UNKNOWN,
        "catalog_estimate_usd": sum_complete([session["costs"]["catalog_estimate_usd"] for session in sessions]),
        "provider_reported_usd": sum_complete([session["costs"]["provider_reported_usd"] for session in sessions]),
        "actual_cost_usd": UNKNOWN,
        "subscription_usage": UNKNOWN,
    }


def self_check() -> dict[str, str]:
    canary = "DO_NOT_PRINT_PROMPT_OR_COMMAND_CANARY"
    entries = [
        {"type": "session", "id": "root", "timestamp": "2026-01-01T00:00:00Z"},
        {"type": "message", "id": "u", "parentId": "root", "timestamp": "2026-01-01T00:00:01Z", "message": {"role": "user", "content": f"issue #146 {canary}"}},
        {"type": "message", "id": "a", "parentId": "u", "timestamp": "2026-01-01T00:00:02Z", "message": {"role": "assistant", "provider": "p", "model": "m", "stopReason": "stop", "usage": {"input": 10, "output": 2, "cacheRead": 3, "cacheWrite": 4, "totalTokens": 19, "cost": {"total": 0.25, "totalFromProvider": False}}, "content": [{"type": "toolCall", "id": "c", "name": "bash", "arguments": {"command": f"pytest -q {canary}"}}, {"type": "toolCall", "id": "b", "name": "herdr_task_board", "arguments": {"steps": [{"agent": "t1"}]}}]}},
        {"type": "message", "id": "r", "parentId": "a", "timestamp": "2026-01-01T00:00:03Z", "message": {"role": "toolResult", "toolCallId": "c", "toolName": "bash", "durationMs": 50, "isError": True, "content": canary}},
        {"type": "message", "id": "abandoned", "parentId": "root", "timestamp": "2026-01-01T00:00:04Z", "message": {"role": "assistant", "model": "wrong", "usage": {"input": 999}}},
    ]
    report = summarize_entries(entries[:-1], session_id="s")
    assert report["tokens"] == {"input_tokens": 10, "output_tokens": 2, "cache_read_tokens": 3, "cache_write_tokens": 4, "total_tokens": 19}
    assert report["recorded_model_requests"] == 1
    assert report["models"] == [{"provider": "p", "model": "m", "recorded_model_requests": 1}]
    assert report["test_command_invocations"] == 1 and report["test_command_duration_ms"] == 50
    assert not test_like_call({"name": "bash", "arguments": {"command": "python3 - <<'PY'\npython3 -m pytest\nPY"}})
    assert not test_like_call({"name": "bash", "arguments": {"command": "echo python3 -m pytest"}})
    assert test_like_call({"name": "bash", "arguments": {"command": "cd repo && bash scripts/verify.sh docs"}})
    assert test_like_call({"name": "bash", "arguments": {"command": "cd frontend && npx vitest run src/lib/api.test.ts"}})
    assert report["test_command_tool_errors"] == 1 and report["tool_errors"] == 1
    assert report["herdr_board_agent_ids_mentioned"] == ["t1"]
    assert report["mentioned_issues"] == [146]
    assert report["costs"]["catalog_estimate_usd"] == 0.25
    assert report["costs"]["actual_usd"] == UNKNOWN and report["costs"]["subscription_usage"] == UNKNOWN
    assert report["task_wall_seconds"] == UNKNOWN and report["task_result"] == UNKNOWN and report["provider_retries"] == UNKNOWN and report["rework_records"] == UNKNOWN
    assert canary not in json.dumps(report)
    incomplete = [dict(entry) for entry in entries[:-1]]
    incomplete[-2]["message"] = dict(incomplete[-2]["message"])
    incomplete[-2]["message"]["usage"] = dict(incomplete[-2]["message"]["usage"])
    del incomplete[-2]["message"]["usage"]["cacheWrite"]
    assert summarize_entries(incomplete)["tokens"]["cache_write_tokens"] == UNKNOWN
    assert summarize_entries(entries[:-1])["entries"]["active_branch"] == 4
    assert summarize_entries(entries)["recorded_model_requests"] == 1
    assert summarize_entries(entries)["tokens"]["total_tokens"] == UNKNOWN
    return {"self_check": "PASS", "checks": 22}


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sessions", nargs="*", type=Path, help="Pi JSONL session files; defaults to PI_SESSION_FILE")
    parser.add_argument("--issue", type=int, help="explicit Issue selector for GitHub metadata")
    parser.add_argument("--pr", type=int, help="explicit PR selector for GitHub metadata")
    parser.add_argument("--repo", help="GitHub owner/repository; defaults to origin remote")
    parser.add_argument("--herdr-json", type=Path, help="existing hc ls --all --json snapshot")
    parser.add_argument("--self-check", action="store_true", help="run synthetic in-memory checks and exit")
    args = parser.parse_args(argv)
    if args.issue is not None and args.issue <= 0 or args.pr is not None and args.pr <= 0:
        parser.error("--issue and --pr must be positive integers")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.self_check:
        print(json.dumps(self_check(), sort_keys=True))
        return 0
    paths = args.sessions
    if not paths and os.environ.get("PI_SESSION_FILE"):
        paths = [Path(os.environ["PI_SESSION_FILE"])]
    if not paths:
        raise MetricsError("no session selected; pass a JSONL path or set PI_SESSION_FILE")
    sessions = [summarize_file(path) for path in paths]
    report = {
        "schema_version": 1,
        "selection": {
            "issue": args.issue if args.issue is not None else UNKNOWN,
            "pull_request": args.pr if args.pr is not None else UNKNOWN,
            "session_ids": [session["session_id"] for session in sessions],
            "basis": "explicit session selection; Issue/PR selectors do not partition mixed-task sessions",
        },
        "github": github_metadata(args.repo or detect_repo(), args.issue, args.pr),
        "herdr": herdr_summary(args.herdr_json),
        "agents": sessions,
        "totals": totals(sessions),
        "limitations": [
            "Task wall time, provider retries, rework, actual invoices and subscription usage are UNKNOWN without authoritative records.",
            "Observed span is the first-to-last active-branch timestamp, not active work time.",
            "Tool/test durations are sums of recorded toolResult.durationMs with explicit coverage.",
            "No token is classified as waste; cache tokens are reported separately.",
        ],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except MetricsError as exc:
        print(f"dev_metrics: {exc}", file=sys.stderr)
        raise SystemExit(2)
