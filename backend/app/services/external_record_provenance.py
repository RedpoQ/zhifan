"""Provenance rules of one external learning record (#118).

Two optional fields — where the learner said it happened and the original page —
plus the calendar-day shape of ``occurredOn``. The bounds here are the same
numbers the column CHECKs in ``m0118_external_record_source_fields`` enforce: the
Service owns the rule, the column refuses a writer that bypasses it.

Kept in its own module so the write path in ``activity_service`` stays inside its
file-size budget; the rules still belong to that owner and only it calls them.
"""
from __future__ import annotations

from datetime import datetime

from app.services.activity_errors import ActivityError

PLATFORM_MAX_LENGTH = 80
SOURCE_URL_MAX_LENGTH = 2048
SOURCE_URL_PREFIXES = ("http://", "https://")


def normalize_platform(value: object) -> str | None:
    """The learner's own platform label, or ``None`` when they did not say.

    Blank is not a value: whitespace would render as an empty label and is
    normalised to ``None`` instead. Free text, no closed vocabulary, bounded so
    the field stays a label rather than a second copy of the record.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ActivityError("INVALID_EXTERNAL_RECORD", "平台必须是文本。")
    text = value.strip()
    if not text:
        return None
    if len(text) > PLATFORM_MAX_LENGTH:
        raise ActivityError(
            "INVALID_EXTERNAL_RECORD", f"平台不能超过 {PLATFORM_MAX_LENGTH} 个字符。"
        )
    return text


def normalize_source_url(value: object) -> str | None:
    """The original page, or ``None`` when they did not say.

    Coarse scheme check only (#118): the value must start with ``http://`` or
    ``https://`` so a reader can open it. It is deliberately *not* validated as a
    URL — no ``pattern``/``format`` claim (#479). The check is here, not in the
    API layer, because every entry point (HTTP routes and the agent tool) writes
    through this function.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ActivityError("INVALID_EXTERNAL_RECORD", "原始链接必须是文本。")
    text = value.strip()
    if not text:
        return None
    if len(text) > SOURCE_URL_MAX_LENGTH:
        raise ActivityError(
            "INVALID_EXTERNAL_RECORD",
            f"原始链接不能超过 {SOURCE_URL_MAX_LENGTH} 个字符。",
        )
    if not text.lower().startswith(SOURCE_URL_PREFIXES):
        raise ActivityError(
            "INVALID_EXTERNAL_RECORD", "原始链接必须以 http:// 或 https:// 开头。"
        )
    return text


def require_calendar_day(value: str) -> None:
    """``occurredOn`` is a local calendar day, never an instant."""
    text = str(value)
    try:
        if len(text) != 10 or text[4] != "-" or text[7] != "-":
            raise ValueError("shape")
        datetime.fromisoformat(text)
    except ValueError as exc:
        raise ActivityError(
            "INVALID_EXTERNAL_RECORD", "日期必须是本地日历日 YYYY-MM-DD。", 422
        ) from exc
