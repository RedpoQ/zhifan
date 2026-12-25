"""Deterministic parser for learner-reported learning outside the app.

What this module is:

* a **pure, offline** parser: dates, durations, quantities, percentages and topics
  come from explicit patterns in the learner's own words. No model call, no
  network, no clock unless a ``reference_date`` is supplied;
* a thin write path: after parsing it calls
  ``app/services/activity_service.record_external_learning`` — the activity service owns that
  table, its idempotency key and its transaction. There is no second insert and
  no second fingerprint here.

What this module refuses to do:

* it never upgrades a self report into evidence. The record is labelled
  ``user_report`` / ``not_verified`` and the parse keeps ``verification`` at
  ``not_verified``; "两套听力约 65%" stays the learner's claim;
* it never invents unknown values: an unparsed date, duration or percentage is
  ``None`` (never ``0``), and an ambiguous parse (two different dates, two
  different percentages) resolves to ``None`` plus an explicit ``ambiguities``
  entry instead of picking one;
* it does not store a second copy of the original words: the activity service's
  ``external_learning_records.raw_text`` keeps them, and the parse echoes
  ``parserVersion`` so a later re-parse is attributable.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from app.services import activity_service

PARSER_VERSION = "zhifan_external_report_parser_v1"

#: Fixed, small vocabulary. A missing match leaves ``topics`` empty instead of
#: guessing a subject, and never creates a Capability or Objective claim.
TOPIC_KEYWORDS = (
    "听力",
    "阅读",
    "口语",
    "写作",
    "语法",
    "词汇",
    "单词",
    "翻译",
    "发音",
    "精听",
    "泛听",
    "真题",
    "模拟题",
    "数学",
    "物理",
    "化学",
    "生物",
    "编程",
    "算法",
    "数据结构",
    "历史",
    "地理",
    "政治",
    "经济",
    "心理",
)

_CN_DIGITS = {
    "零": 0,
    "一": 1,
    "两": 2,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}
_CN_NUMBER = r"[零一两二三四五六七八九十]"
_NUMBER = rf"(?:\d+(?:\.\d+)?|{_CN_NUMBER})"

_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_CN_DATE = re.compile(rf"(?:(\d{{4}})\s*年)?\s*(\d{{1,2}})\s*月\s*(\d{{1,2}})\s*[日号]")
_RELATIVE_DATE = re.compile(r"今天|昨天|前天|昨晚|今早")
_HOURS = re.compile(rf"({_NUMBER}|半)\s*个?\s*小时(?:({_NUMBER})\s*分钟)?")
_MINUTES = re.compile(rf"({_NUMBER})\s*分钟")
_QUANTITY = re.compile(rf"({_NUMBER})\s*(套|篇|组|单元|页|道|个|本|章|课)")
_PERCENT = re.compile(rf"({_NUMBER})\s*[%％]")
_PERCENT_CN = re.compile(rf"百分之\s*({_NUMBER})")
_SCORE = re.compile(rf"({_NUMBER})\s*分(?!钟)")

_FILLERS = (
    "今天", "昨天", "前天", "刚才", "上午", "下午", "晚上", "中午", "早上",
    "大约", "约", "大概", "左右", "各", "一共", "共", "累计", "分别",
    "练了", "练习", "做了", "学了", "学习", "完成", "听了", "读了", "看了",
    "刷了", "写了", "打卡", "我", "的", "了", "在", "和", "与", "及",
)
_PUNCTUATION = "，。、；：,.;:！!？?（）()「」《》\"'“”‘’ \t\n"
_MINUTES_PER_HOUR = 60


@dataclass(frozen=True, slots=True)
class ExternalReportWrite:
    """Result of one manual/parsed record write (the activity service owns the row itself)."""

    status: str
    parse: dict[str, Any]
    activity: dict[str, Any]
    record: dict[str, Any]


def _number(text: str) -> float | int | None:
    if text in _CN_DIGITS:
        return _CN_DIGITS[text]
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return int(value) if value.is_integer() else value


def _clean_number(value: float | int | None) -> float | int | None:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _consume(spans: list[tuple[int, int]], match: re.Match[str]) -> None:
    spans.append(match.span())


def _overlaps(spans: Iterable[tuple[int, int]], match: re.Match[str]) -> bool:
    start, end = match.span()
    return any(start < other_end and other_start < end for other_start, other_end in spans)


def _strip_spans(text: str, spans: Iterable[tuple[int, int]]) -> str:
    remaining = list(text)
    for start, end in spans:
        for index in range(start, min(end, len(remaining))):
            remaining[index] = " "
    return "".join(remaining)


def _strip_fillers(text: str) -> str:
    for filler in _FILLERS:
        text = text.replace(filler, " ")
    for character in _PUNCTUATION:
        text = text.replace(character, " ")
    return " ".join(text.split())


def _resolve_date(
    raw_text: str,
    reference_date: date | None,
    spans: list[tuple[int, int]],
) -> tuple[str | None, str | None, list[str], list[str]]:
    """Return (occurredOn, source, assumptions, ambiguities)."""
    candidates: list[date] = []
    sources: list[str] = []
    assumptions: list[str] = []
    ambiguities: list[str] = []

    for match in _ISO_DATE.finditer(raw_text):
        iso = f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
        try:
            candidates.append(date.fromisoformat(iso))
            sources.append("explicit_date")
            _consume(spans, match)
        except ValueError:
            ambiguities.append("invalid_iso_date")

    for match in _CN_DATE.finditer(raw_text):
        year_text, month_text, day_text = match.groups()
        year = int(year_text) if year_text else (reference_date.year if reference_date else None)
        if year is None:
            ambiguities.append("calendar_date_without_year")
            _consume(spans, match)
            continue
        try:
            candidates.append(date(year, int(month_text), int(day_text)))
            sources.append("calendar_date")
            if year_text is None:
                assumptions.append("calendar_date_year_from_reference")
            _consume(spans, match)
        except ValueError:
            ambiguities.append("invalid_calendar_date")
            _consume(spans, match)

    relative = _RELATIVE_DATE.search(raw_text)
    if relative is not None:
        _consume(spans, relative)
        if reference_date is None:
            ambiguities.append("relative_date_without_reference")
        else:
            offset = {"今天": 0, "昨天": -1, "前天": -2, "昨晚": -1, "今早": 0}[
                relative.group(0)
            ]
            candidates.append(reference_date + timedelta(days=offset))
            sources.append("relative_date")
            assumptions.append("relative_date_resolved_against_reference_date")

    distinct = {candidate for candidate in candidates}
    if len(distinct) > 1:
        ambiguities.append("multiple_dates_reported")
        return None, None, assumptions, ambiguities
    if not distinct:
        return None, None, assumptions, ambiguities
    chosen = distinct.pop()
    return chosen.isoformat(), sources[0], assumptions, ambiguities


def parse_external_learning_report(
    raw_text: str, *, reference_date: date | None = None
) -> dict[str, Any]:
    """Parse a learner's own report. Deterministic; never asserts competence."""
    text = " ".join(str(raw_text or "").split())
    if not text:
        raise activity_service.ActivityError(
            code="INVALID_EXTERNAL_RECORD", message="外部学习记录不能为空。"
        )

    spans: list[tuple[int, int]] = []
    assumptions: list[str] = []
    ambiguities: list[str] = []

    occurred_on, occurred_source, date_assumptions, date_ambiguities = _resolve_date(
        text, reference_date, spans
    )
    assumptions.extend(date_assumptions)
    ambiguities.extend(date_ambiguities)

    duration_parts: list[dict[str, Any]] = []
    for match in _HOURS.finditer(text):
        hours = 0.5 if match.group(1) == "半" else _number(match.group(1))
        if hours is None:
            continue
        minutes = float(hours) * _MINUTES_PER_HOUR
        if match.group(2) is not None:
            extra = _number(match.group(2))
            if extra is None:
                continue
            minutes += float(extra)
        duration_parts.append({"minutes": _clean_number(minutes), "span": match.group(0)})
        _consume(spans, match)

    for match in _MINUTES.finditer(text):
        if _overlaps(spans, match):
            continue
        minutes = _number(match.group(1))
        if minutes is None:
            continue
        duration_parts.append({"minutes": _clean_number(minutes), "span": match.group(0)})
        _consume(spans, match)

    quantities: list[dict[str, Any]] = []
    for match in _QUANTITY.finditer(text):
        value = _number(match.group(1))
        if value is None:
            continue
        quantities.append({"value": _clean_number(value), "unit": match.group(2), "span": match.group(0)})
        _consume(spans, match)

    percentages: list[float | int] = []
    for pattern in (_PERCENT, _PERCENT_CN):
        for match in pattern.finditer(text):
            if _overlaps(spans, match):
                continue
            value = _number(match.group(1))
            if value is None:
                continue
            percentages.append(_clean_number(value))
            _consume(spans, match)

    scores: list[float | int] = []
    for match in _SCORE.finditer(text):
        if _overlaps(spans, match):
            continue
        value = _number(match.group(1))
        if value is None:
            continue
        scores.append(_clean_number(value))
        _consume(spans, match)

    accuracy: float | int | None = None
    distinct_percentages = {float(value) for value in percentages}
    if len(distinct_percentages) == 1:
        accuracy = _clean_number(next(iter(distinct_percentages)))
    elif len(distinct_percentages) > 1:
        ambiguities.append("multiple_percentages_reported")

    duration_minutes: float | int | None = None
    if duration_parts:
        total = sum(float(part["minutes"]) for part in duration_parts)
        duration_minutes = _clean_number(total)
        if len(duration_parts) > 1:
            assumptions.append("durations_summed")

    topics = [keyword for keyword in TOPIC_KEYWORDS if keyword in text]
    # Whatever the patterns did not consume stays readable instead of being lost.
    residual = _strip_fillers(_strip_spans(text, spans)) or None

    return {
        "parserVersion": PARSER_VERSION,
        "occurredOn": occurred_on,
        "occurredOnSource": occurred_source,
        "durationMinutes": duration_minutes,
        "durationParts": duration_parts,
        "topics": topics,
        "quantities": quantities,
        "accuracyPercent": accuracy,
        "reportedPercentages": sorted(distinct_percentages),
        "reportedScores": scores,
        "unparsedText": residual,
        "assumptions": sorted(set(assumptions)),
        "ambiguities": sorted(set(ambiguities)),
        # A self report is a fact about what the learner said, not about ability.
        "sourceType": "user_report",
        "verification": "not_verified",
        "capabilityClaim": None,
    }


def _manual_payload(
    parse: Mapping[str, Any],
    *,
    duration_minutes: int | None,
    topics: Iterable[str] | None,
) -> dict[str, Any]:
    payload = dict(parse)
    manual: dict[str, Any] = {}
    if duration_minutes is not None:
        if isinstance(duration_minutes, bool) or not isinstance(duration_minutes, int):
            raise activity_service.ActivityError(
                code="INVALID_EXTERNAL_RECORD", message="手动时长必须是以分钟为单位的正整数。"
            )
        if duration_minutes <= 0:
            raise activity_service.ActivityError(
                code="INVALID_EXTERNAL_RECORD", message="手动时长必须大于 0；未知请留空。"
            )
        payload["durationMinutes"] = duration_minutes
        manual["durationMinutes"] = duration_minutes
    if topics is not None:
        cleaned = [str(topic).strip() for topic in topics if str(topic or "").strip()]
        payload["topics"] = cleaned
        manual["topics"] = cleaned
    if manual:
        payload["manualFields"] = manual
    return payload


def record_external_learning_report(
    *,
    raw_text: str,
    dedupe_key: str,
    db_path: Path | str,
    occurred_on: str | None = None,
    timezone: str | None = None,
    reported_at: str | None = None,
    activity_id: str | None = None,
    resource: Mapping[str, Any] | None = None,
    duration_minutes: int | None = None,
    topics: Iterable[str] | None = None,
    reference_date: date | None = None,
    platform: str | None = None,
    source_url: str | None = None,
) -> ExternalReportWrite:
    """Parse the report, then hand the single write to the activity service.

    The reference date only matters for relative words ("昨天"). It is taken from
    the explicit report date, then the reported instant; without either, the
    relative word stays unresolved instead of guessing today.

    ``platform`` / ``source_url`` are provenance, not parse output: they are
    passed straight to the write so both write routes store them identically.
    """
    reference = reference_date
    if reference is None:
        for candidate in (occurred_on, reported_at):
            if candidate:
                try:
                    reference = date.fromisoformat(str(candidate)[:10])
                except ValueError:
                    continue
                break

    parse = parse_external_learning_report(raw_text, reference_date=reference)
    payload = _manual_payload(
        parse, duration_minutes=duration_minutes, topics=topics
    )
    effective_date = occurred_on or parse["occurredOn"]

    write = activity_service.record_external_learning(
        raw_text=raw_text,
        dedupe_key=dedupe_key,
        parsed=payload,
        occurred_on=effective_date,
        timezone=timezone,
        reported_at=reported_at,
        resource=resource,
        activity_id=activity_id,
        db_path=db_path,
        platform=platform,
        source_url=source_url,
    )
    return ExternalReportWrite(
        status=write.status,
        parse=parse,
        activity=write.activity,
        record=write.record,
    )
