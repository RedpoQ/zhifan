"""Usage reporting: token and cost totals over a window.

Kept out of ``app/api/agent.py`` because the reporting question ("what did the
model cost between these two timestamps") shares nothing with the run question
that module owns, and that file sits at a registered size ceiling.

Run-made calls are what these endpoints report by default. ``includeNonRun`` adds
the direct calls (document Q&A), which have no run: their rows are kept apart so a
run total never silently grows by a call no run made.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.agent.direct_usage import CALL_SOURCES
from app.services.agent.wiring import AgentServices, AgentUnavailable, get_services

router = APIRouter(tags=["agent"])

DEFAULT_USAGE_WINDOW_DAYS = 30


class UsageReportResponse(BaseModel):
    groupBy: str
    from_: str = Field(alias="from")
    to: str
    includeNonRun: bool
    source: str | None = None
    bySource: dict[str, dict[str, object]] = Field(default_factory=dict)
    probe: dict[str, object] = Field(default_factory=dict)
    buckets: list[dict[str, object]]
    totals: dict[str, object]
    model_config = {"populate_by_name": True}


def _services() -> AgentServices:
    """The assembled services, or the one 503 this module can answer.

    The usage endpoints meet exactly one domain code (nothing assembled), so this
    maps it instead of importing the whole code-to-status table the run endpoints
    own.
    """

    try:
        return get_services()
    except AgentUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.get("/agent/usage/daily", response_model=UsageReportResponse)
def get_daily_usage(
    start: str | None = Query(default=None, alias="from"),
    end: str | None = Query(default=None, alias="to"),
    include_non_run: bool = Query(default=False, alias="includeNonRun"),
    source: str | None = Query(default=None),
) -> UsageReportResponse:
    """Token/cost totals per UTC day; unknown stays null, never 0."""

    return _usage_report("day", start, end, include_non_run, source)


@router.get("/agent/usage/by-model", response_model=UsageReportResponse)
def get_usage_by_model(
    start: str | None = Query(default=None, alias="from"),
    end: str | None = Query(default=None, alias="to"),
    include_non_run: bool = Query(default=False, alias="includeNonRun"),
    source: str | None = Query(default=None),
) -> UsageReportResponse:
    """Token/cost totals per (provider, model)."""

    return _usage_report("model", start, end, include_non_run, source)


def _parse_timestamp(value: str | None, *, default: datetime) -> datetime:
    """Parse an API timestamp into an aware UTC datetime.

    A ``datetime-local`` value (``2026-11-01T00:00``) carries no offset. Treating
    it as UTC keeps every parsed value comparable and keeps the day buckets in one
    zone; returning it naive made a ``from``/``to`` comparison raise ``TypeError``
    and surface as a 500 instead of a usable window.
    """

    if value is None:
        return default
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "VALIDATION_FAILED", "message": f"invalid date: {value}"},
        ) from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _usage_report(
    group_by: str,
    start: str | None,
    end: str | None,
    include_non_run: bool = False,
    source: str | None = None,
) -> UsageReportResponse:
    if source is not None and source not in CALL_SOURCES:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "VALIDATION_FAILED",
                "message": f"unknown usage source: {source}",
            },
        )
    now = datetime.now(UTC)
    window_start = now - timedelta(days=DEFAULT_USAGE_WINDOW_DAYS)
    since = _parse_timestamp(start, default=window_start)
    until = _parse_timestamp(end, default=now + timedelta(days=1))
    if until <= since:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "VALIDATION_FAILED",
                "message": "'to' must be after 'from'",
            },
        )
    report = _services().usage.report(
        since=since,
        until=until,
        group_by=group_by,
        include_non_run=include_non_run,
        source=source,
    )
    return UsageReportResponse.model_validate(report)
