"""Read-only reconciliation of a coach turn's model accounting.

The projection joins four already-recorded facts without writing any row:

* the run and its user turn (``agent_runs``, one run per user turn);
* the run's usage event reports (``run_events`` with ``type='usage'``);
* the settlement row the accounting owner wrote (``provider_calls``);
* an optional controlled gateway request ledger.

Unknown stays unknown: a missing gateway ledger never turns the settled run
count into an attempt count, and an unsettled run with usage events is reported
as pending settlement instead of missing accounting.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.services.agent.runtime_adapter import RUN_STATE_ORDER, TERMINAL_RUN_STATES
from app.services.agent.usage_service import (
    AGENT_RUN_CALL_SOURCE,
    USAGE_SOURCE_PROVIDER,
    USAGE_SOURCE_UNKNOWN,
    summarize_usage_events,
)

if TYPE_CHECKING:
    from app.services.agent.agent_store import AgentStore, ProviderCallRecord, RunRecord

SCHEMA = "agent-usage-reconcile-v1"
MAX_RECONCILE_EVENTS = 10_000
GATEWAY_CLOCK_TOLERANCE_SECONDS = 5.0
SESSION_ID_PREFIX = "zhifan-"
TOKEN_FIELD_ALIASES: Mapping[str, tuple[str, ...]] = {
    "promptTokens": ("promptTokens", "prompt_tokens", "in"),
    "completionTokens": ("completionTokens", "completion_tokens", "out"),
    "totalTokens": ("totalTokens", "total_tokens"),
}


@dataclass(frozen=True, slots=True)
class GatewayAttempt:
    """One gateway HTTP attempt reduced to whitelisted scalar fields."""

    started_at: datetime
    session: str | None
    status: int | None
    has_usage: bool | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None

    def to_wire(self) -> dict[str, object]:
        return {
            "startedAt": self.started_at.isoformat(),
            "session": self.session,
            "status": self.status,
            "hasUsage": self.has_usage,
        }


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_iso(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return _as_utc(datetime.fromisoformat(value))
    except ValueError:
        return None


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _token_value(record: Mapping[str, object], field: str) -> int | None:
    for alias in TOKEN_FIELD_ALIASES[field]:
        value = _int_or_none(record.get(alias))
        if value is not None:
            return value
    return None


def _session_value(record: Mapping[str, object]) -> str | None:
    for key in (
        "session",
        "magpieSession",
        "opencodeSession",
        "x-magpie-session",
        "x-opencode-session",
        "runId",
    ):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _status_value(record: Mapping[str, object]) -> int | None:
    value = record.get("status")
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _has_usage_value(
    record: Mapping[str, object],
    status: int | None,
    prompt: int | None,
    completion: int | None,
    total: int | None,
) -> bool | None:
    explicit = record.get("hasUsage")
    if isinstance(explicit, bool):
        return explicit
    if any(value is not None for value in (prompt, completion, total)):
        return True
    if status is not None and 200 <= status < 300:
        return False
    return None


def parse_gateway_attempts(
    records: Sequence[Mapping[str, object]],
) -> tuple[list[GatewayAttempt], int]:
    """Parse the whitelisted gateway fields; malformed rows are counted, not guessed."""

    parsed: list[GatewayAttempt] = []
    malformed = 0
    for record in records:
        started_at = _parse_iso(record.get("startedAt", record.get("t")))
        if started_at is None:
            malformed += 1
            continue
        status = _status_value(record)
        prompt = _token_value(record, "promptTokens")
        completion = _token_value(record, "completionTokens")
        total = _token_value(record, "totalTokens")
        parsed.append(
            GatewayAttempt(
                started_at=started_at,
                session=_session_value(record),
                status=status,
                has_usage=_has_usage_value(record, status, prompt, completion, total),
                prompt_tokens=prompt,
                completion_tokens=completion,
                total_tokens=total,
            )
        )
    return parsed, malformed


def _run_is_terminal(run: RunRecord) -> bool:
    return str(run.state) in {str(state) for state in TERMINAL_RUN_STATES}


def _distance_seconds(at: datetime, start: datetime, end: datetime) -> float:
    if start <= at <= end:
        return 0.0
    if at < start:
        return (start - at).total_seconds()
    return (at - end).total_seconds()


AssignedAttempts = dict[str, list[tuple[int, GatewayAttempt]]]


def _assign_gateway_attempts(
    runs: Sequence[RunRecord],
    attempts: Sequence[GatewayAttempt],
    *,
    now: datetime,
) -> tuple[AssignedAttempts, list[tuple[int, GatewayAttempt]]]:
    assigned: dict[str, list[tuple[int, GatewayAttempt]]] = {
        run.id: [] for run in runs
    }
    unmatched: list[tuple[int, GatewayAttempt]] = []
    tolerance = GATEWAY_CLOCK_TOLERANCE_SECONDS
    for index, attempt in enumerate(attempts):
        session = attempt.session
        candidates: list[tuple[int, float, datetime, str, RunRecord]] = []
        if session:
            for run in runs:
                created = _as_utc(run.created_at)
                finished = _as_utc(run.finished_at) if run.finished_at else now
                start = datetime.fromtimestamp(created.timestamp() - tolerance, tz=UTC)
                end = datetime.fromtimestamp(finished.timestamp() + tolerance, tz=UTC)
                distance = _distance_seconds(attempt.started_at, start, end)
                if session in {run.id, f"{SESSION_ID_PREFIX}{run.id}"}:
                    candidates.append((0, distance, created, run.id, run))
                elif (
                    session == run.conversation_id
                    and start <= attempt.started_at <= end
                ):
                    candidates.append((1, distance, created, run.id, run))
        if not candidates:
            unmatched.append((index, attempt))
            continue
        candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
        chosen = candidates[0][4]
        assigned[chosen.id].append((index, attempt))
    return assigned, unmatched


def _gateway_stats(
    attempts: Sequence[tuple[int, GatewayAttempt]] | None,
) -> dict[str, object]:
    if attempts is None:
        return {
            "attempts": None,
            "successes": None,
            "failures": None,
            "retriedFailures": None,
            "unretriedFailures": None,
            "successWithoutUsage": None,
            "statuses": None,
            "unknownReason": "gateway_ledger_missing",
        }
    ordered = sorted(attempts, key=lambda item: (item[1].started_at, item[0]))
    statuses: dict[str, int] = {}
    successes = 0
    failures = 0
    success_without_usage = 0
    for _, attempt in ordered:
        key = "none" if attempt.status is None else str(attempt.status)
        statuses[key] = statuses.get(key, 0) + 1
        is_success = attempt.status is not None and 200 <= attempt.status < 300
        if is_success:
            successes += 1
            if attempt.has_usage is False:
                success_without_usage += 1
        else:
            failures += 1
    retried_failures = 0
    for position, (_, attempt) in enumerate(ordered):
        is_success = attempt.status is not None and 200 <= attempt.status < 300
        if not is_success and position < len(ordered) - 1:
            retried_failures += 1
    return {
        "attempts": len(ordered),
        "successes": successes,
        "failures": failures,
        "retriedFailures": retried_failures,
        "unretriedFailures": failures - retried_failures,
        "successWithoutUsage": success_without_usage,
        "statuses": dict(sorted(statuses.items())),
        "unknownReason": None,
    }


def _settled_tokens(call: ProviderCallRecord | None) -> dict[str, object]:
    if call is None:
        return {
            "usageSource": USAGE_SOURCE_UNKNOWN,
            "promptTokens": None,
            "completionTokens": None,
            "totalTokens": None,
        }
    if call.usage_source != USAGE_SOURCE_PROVIDER:
        return {
            "usageSource": call.usage_source,
            "promptTokens": None,
            "completionTokens": None,
            "totalTokens": None,
        }
    return {
        "usageSource": call.usage_source,
        "promptTokens": call.prompt_tokens,
        "completionTokens": call.completion_tokens,
        "totalTokens": call.total_tokens,
    }


def _token_match(
    event_summary: Mapping[str, object],
    call: ProviderCallRecord | None,
) -> tuple[bool | None, list[str]]:
    if call is None:
        return None, []
    event_source = event_summary["usageSource"]
    if call.usage_source != USAGE_SOURCE_PROVIDER:
        if event_source == USAGE_SOURCE_PROVIDER:
            return False, ["settlement_usage_unknown"]
        return None, ["usage_unknown_in_both_sources"]
    if event_source != USAGE_SOURCE_PROVIDER:
        return False, ["settlement_without_usage_event"]
    mismatched: list[str] = []
    for event_key, call_value in (
        ("promptTokens", call.prompt_tokens),
        ("completionTokens", call.completion_tokens),
        ("totalTokens", call.total_tokens),
    ):
        event_value = event_summary[event_key]
        if not isinstance(event_value, int):
            event_value = None
        if event_value != call_value:
            mismatched.append(event_key)
    if mismatched:
        return False, ["token_mismatch"]
    return True, []


def _settlement_state(
    run: RunRecord,
    calls: Sequence[ProviderCallRecord],
    usage_event_count: int,
) -> tuple[str, str]:
    terminal = _run_is_terminal(run)
    if len(calls) > 1:
        return (
            "duplicate",
            "more than one settlement row exists for one run; "
            "replay must keep at most one row",
        )
    if not calls:
        if terminal:
            return (
                "missing",
                "the run is terminal but has no settlement row; "
                "usage accounting did not land",
            )
        if usage_event_count > 0:
            return (
                "unsettled_usage_pending",
                "usage events exist while the run is still active; "
                "no settlement row is expected until the run reaches a terminal state",
            )
        return (
            "unsettled_no_usage",
            "the run is active and has no usage events yet; nothing is settled or lost",
        )
    if not terminal:
        return (
            "settled_while_active",
            "a settlement row exists while the run is still active",
        )
    return ("settled", "one settlement row matches the terminal run")


def _reconcile_run(
    run: RunRecord,
    *,
    events: Sequence[object],
    total_event_count: int,
    calls: Sequence[ProviderCallRecord],
    gateway_stats: Mapping[str, object],
) -> dict[str, object]:
    usage_event_count = sum(
        1 for event in events if str(getattr(event, "type", "")) == "usage"
    )
    event_summary = summarize_usage_events(events)
    truncated = total_event_count > len(events)
    state, explanation = _settlement_state(run, calls, usage_event_count)
    explanations: list[str] = [state]
    if explanation:
        explanations.append(explanation)
    discrepancies: list[str] = []
    discrepancy_codes = {
        "duplicate": "duplicate_settlement",
        "missing": "missing_settlement",
        "settled_while_active": "settled_while_active",
    }
    if state in discrepancy_codes:
        discrepancies.append(discrepancy_codes[state])
    call = calls[0] if len(calls) == 1 else None
    tokens_match, token_codes = _token_match(event_summary, call)
    if tokens_match is False:
        discrepancies.extend(token_codes)
    elif token_codes:
        explanations.extend(token_codes)
    if truncated:
        discrepancies.append("event_window_truncated")
        explanations.append("run event log exceeded the read window")
    attempt_count = gateway_stats.get("attempts")
    if isinstance(attempt_count, int):
        if int(gateway_stats.get("successWithoutUsage") or 0) > 0:
            explanations.append("gateway_success_without_usage")
        if int(gateway_stats.get("retriedFailures") or 0) > 0:
            explanations.append("failed_attempt_retried_at_gateway")
        if attempt_count > len(calls):
            explanations.append("requests_exceed_settlement_rows")
        if attempt_count == 0 and _run_is_terminal(run):
            explanations.append("gateway_no_attempts_recorded")
        gateway_usage_successes = int(gateway_stats.get("successes") or 0) - int(
            gateway_stats.get("successWithoutUsage") or 0
        )
        if (
            gateway_usage_successes > 0
            and len(calls) == 1
            and calls[0].usage_source != USAGE_SOURCE_PROVIDER
        ):
            discrepancies.append("gateway_usage_not_settled")
    return {
        "runId": run.id,
        "conversationId": run.conversation_id,
        "state": str(run.state),
        "createdAt": _as_utc(run.created_at).isoformat(),
        "startedAt": (
            _as_utc(run.started_at).isoformat() if run.started_at else None
        ),
        "finishedAt": (
            _as_utc(run.finished_at).isoformat() if run.finished_at else None
        ),
        "userTurns": 1,
        "usageEvents": usage_event_count,
        "usageEventTokens": {
            "reports": event_summary["reports"],
            "usageSource": event_summary["usageSource"],
            "promptTokens": event_summary["promptTokens"],
            "completionTokens": event_summary["completionTokens"],
            "totalTokens": event_summary["totalTokens"],
        },
        "settlementRows": len(calls),
        "settlement": {
            "state": state,
            "explanation": explanation,
            "rows": len(calls),
            "tokens": _settled_tokens(call),
        },
        "tokensMatch": tokens_match,
        "eventLogTruncated": truncated,
        "eventLogCount": total_event_count,
        "gateway": dict(gateway_stats),
        "explanations": list(dict.fromkeys(explanations)),
        "discrepancies": list(dict.fromkeys(discrepancies)),
    }


def _aggregate_settled_tokens(
    reports: Sequence[Mapping[str, object]], field: str
) -> tuple[int | None, list[str]]:
    if not reports:
        return 0, []
    total = 0
    reasons: list[str] = []
    for report in reports:
        settlement = report["settlement"]
        if not isinstance(settlement, Mapping):
            reasons.append("settlement_unreadable")
            continue
        state = str(settlement.get("state"))
        if state != "settled":
            reasons.append(state)
            continue
        tokens = settlement.get("tokens")
        if (
            not isinstance(tokens, Mapping)
            or tokens.get("usageSource") != USAGE_SOURCE_PROVIDER
        ):
            reasons.append("settlement_usage_unknown")
            continue
        value = tokens.get(field)
        if not isinstance(value, int):
            reasons.append("settlement_token_missing")
            continue
        total += value
    if reasons:
        return None, sorted(set(reasons))
    return total, []


def _window_metrics(
    since: datetime,
    until: datetime,
) -> dict[str, str]:
    return {
        "from": since.isoformat(),
        "to": until.isoformat(),
        "basis": "agent_runs.created_at >= from and agent_runs.created_at < to",
    }


def reconcile_agent_usage(
    store: AgentStore,
    *,
    since: datetime,
    until: datetime,
    conversation_id: str | None = None,
    gateway_attempts: Sequence[Mapping[str, object]] | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """Reconcile runs, usage events, settlement rows and gateway attempts."""

    start = _as_utc(since)
    end = _as_utc(until)
    if end <= start:
        raise ValueError("until must be after since")
    read_at = _as_utc(now) if now is not None else datetime.now(UTC)
    all_states = frozenset(str(state) for state in RUN_STATE_ORDER)
    runs = [
        run
        for run in store.list_runs_in_states(all_states)
        if start <= _as_utc(run.created_at) < end
        and (conversation_id is None or run.conversation_id == conversation_id)
    ]
    runs.sort(key=lambda run: (_as_utc(run.created_at), run.id))

    parsed_attempts: list[GatewayAttempt] | None = None
    malformed_records = 0
    total_ledger_records = 0
    outside_window = 0
    if gateway_attempts is not None:
        total_ledger_records = len(gateway_attempts)
        parsed, malformed_records = parse_gateway_attempts(gateway_attempts)
        parsed_attempts = [
            attempt
            for attempt in parsed
            if start <= attempt.started_at < end
        ]
        outside_window = len(parsed) - len(parsed_attempts)

    assigned: AssignedAttempts = {run.id: [] for run in runs}
    unmatched: list[tuple[int, GatewayAttempt]] = []
    if parsed_attempts is not None:
        assigned, unmatched = _assign_gateway_attempts(
            runs, parsed_attempts, now=read_at
        )

    run_reports: list[dict[str, object]] = []
    for run in runs:
        events = list(
            store.list_events(run.id, after_seq=0, limit=MAX_RECONCILE_EVENTS)
        )
        total_event_count = store.count_events(run.id)
        all_calls = list(store.list_provider_calls(run.id))
        calls = [call for call in all_calls if call.source == AGENT_RUN_CALL_SOURCE]
        gateway_stats = _gateway_stats(
            assigned[run.id] if parsed_attempts is not None else None
        )
        run_reports.append(
            _reconcile_run(
                run,
                events=events,
                total_event_count=total_event_count,
                calls=calls,
                gateway_stats=gateway_stats,
            )
        )

    window = _window_metrics(start, end)
    settlement_row_count = sum(int(report["settlementRows"]) for report in run_reports)
    usage_event_total = sum(int(report["usageEvents"]) for report in run_reports)
    prompt_total, prompt_reasons = _aggregate_settled_tokens(
        run_reports, "promptTokens"
    )
    completion_total, completion_reasons = _aggregate_settled_tokens(
        run_reports, "completionTokens"
    )
    total_tokens, total_reasons = _aggregate_settled_tokens(
        run_reports, "totalTokens"
    )

    def metric(
        value: object,
        *,
        source: str,
        join_key: str,
        unknown_reason: list[str] | None = None,
    ) -> dict[str, object]:
        payload: dict[str, object] = {
            "value": value,
            "source": source,
            "timeWindow": dict(window),
            "joinKey": join_key,
        }
        if unknown_reason:
            payload["unknownReason"] = unknown_reason
        return payload

    gateway_window_attempts = (
        len(parsed_attempts) if parsed_attempts is not None else None
    )
    attributed_attempts = (
        sum(len(items) for items in assigned.values())
        if parsed_attempts is not None
        else None
    )
    gateway_metric = metric(
        gateway_window_attempts,
        source="controlled gateway request ledger (startedAt)",
        join_key=(
            "session header X-Magpie-Session / x-opencode-session or zhifan-<runId>, "
            "timestamp inside run observed window (+/-5s)"
        ),
        unknown_reason=(
            ["gateway_ledger_missing; requests cannot be inferred from run rows"]
            if parsed_attempts is None
            else None
        ),
    )
    metrics = {
        "userTurns": metric(
            len(run_reports),
            source=(
                "agent_runs rows (one run per user turn written by the run command)"
            ),
            join_key=(
                "agent_runs.id = run_id; "
                "messages refs[kind=agent_run_input].runId"
            ),
        ),
        "settlementRows": metric(
            settlement_row_count,
            source="provider_calls where source='agent_run'",
            join_key="provider_calls.run_id = agent_runs.id",
        ),
        "usageEvents": metric(
            usage_event_total,
            source="run_events where type='usage'",
            join_key="run_events.run_id = agent_runs.id",
        ),
        "gatewayHttpAttempts": gateway_metric,
        "promptTokens": metric(
            prompt_total,
            source="provider_calls.prompt_tokens from the one settlement row",
            join_key="provider_calls.run_id = agent_runs.id",
            unknown_reason=prompt_reasons,
        ),
        "completionTokens": metric(
            completion_total,
            source="provider_calls.completion_tokens from the one settlement row",
            join_key="provider_calls.run_id = agent_runs.id",
            unknown_reason=completion_reasons,
        ),
        "totalTokens": metric(
            total_tokens,
            source="provider_calls.total_tokens from the one settlement row",
            join_key="provider_calls.run_id = agent_runs.id",
            unknown_reason=total_reasons,
        ),
    }
    gateway_block = {
        "provided": gateway_attempts is not None,
        "ledgerRecords": total_ledger_records if gateway_attempts is not None else None,
        "malformedRecords": malformed_records if gateway_attempts is not None else None,
        "outsideWindow": outside_window if gateway_attempts is not None else None,
        "windowAttempts": gateway_window_attempts,
        "attributedAttempts": attributed_attempts,
        "unmatchedAttempts": (
            len(unmatched) if gateway_attempts is not None else None
        ),
        "unmatched": [
            attempt.to_wire() for _, attempt in unmatched
        ] if gateway_attempts is not None else None,
    }
    uncovered = [
        {
            "path": "provider_internal_retries",
            "reason": (
                "the product stores one settled row per run; retries inside the "
                "provider or runtime are visible only as extra gateway attempts"
            ),
        },
        {
            "path": "requests_without_gateway_ledger",
            "reason": (
                "HTTP attempt counts are unknown when no gateway ledger is supplied "
                "and are never inferred from run rows"
            ),
        },
        {
            "path": "gateway_attempts_outside_the_supplied_ledger",
            "reason": (
                "an external gateway ledger may omit probes or failed requests "
                "rejected before its own logging point"
            ),
        },
        {
            "path": "direct_model_calls",
            "reason": (
                "provider_calls with source other than agent_run have no run/turn "
                "join and stay outside this report"
            ),
        },
        {
            "path": "model_cost",
            "reason": (
                "this baseline reconciles turn counts, settlement rows, usage events, "
                "HTTP attempts and tokens; billed cost is not included"
            ),
        },
    ]
    return {
        "schema": SCHEMA,
        "generatedAt": read_at.isoformat(),
        "window": window,
        "joinKeys": {
            "userTurn": (
                "agent_runs.id and conversation_id; "
                "messages.refs[kind=agent_run_input].runId"
            ),
            "usageEvents": "run_events.run_id + type='usage'",
            "settlementRow": "provider_calls.run_id + source='agent_run'",
            "gatewayAttempt": (
                "gateway session header matching run.id or zhifan-<runId>, else "
                "conversationId with attempt startedAt inside the run window (+/-5s)"
            ),
        },
        "metrics": metrics,
        "runs": run_reports,
        "gateway": gateway_block,
        "uncoveredPaths": uncovered,
    }


__all__ = [
    "MAX_RECONCILE_EVENTS",
    "SCHEMA",
    "GatewayAttempt",
    "parse_gateway_attempts",
    "reconcile_agent_usage",
]
