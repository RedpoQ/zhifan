"""Read-only Today projection of unit-less practice-pack items needing review."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from app.storage.study_thread_repository import list_live_threads

MAX_PROMPT_SUMMARY_CHARS = 120


@dataclass(frozen=True)
class TodayNeedsReviewItem:
    thread_id: str
    thread_title: str
    item_id: str
    prompt_summary: str
    needs_review: bool = True
    last_revealed_at: str | None = None


def _prompt_summary(value: Any) -> str:
    text = " ".join(str(value or "").split())
    return text[:MAX_PROMPT_SUMMARY_CHARS]


def _thread_title(thread: sqlite3.Row) -> str:
    title = str(thread["title"] or "").strip()
    if title:
        return title
    return " ".join(str(thread["problem_statement"] or "").split())


def _thread_items(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> list[TodayNeedsReviewItem]:
    from app.services.study_thread_common import StudyThreadError
    from app.services.study_thread_pack_exposure import pack_exposure_index
    from app.services.study_thread_practice_pack import load_current_pack

    try:
        target, pack = load_current_pack(conn, thread)
    except StudyThreadError:
        return []
    if target.unit_id is not None:
        return []
    exposure = pack_exposure_index(conn, str(thread["id"]))
    items: list[TodayNeedsReviewItem] = []
    for item in pack.get("items") or []:
        item_id = str(item.get("itemId") or "")
        state = exposure.get(item_id)
        if not item_id or not state or not state.get("needsReview"):
            continue
        items.append(
            TodayNeedsReviewItem(
                thread_id=str(thread["id"]),
                thread_title=_thread_title(thread),
                item_id=item_id,
                prompt_summary=_prompt_summary(item.get("prompt")),
                needs_review=True,
                last_revealed_at=state.get("lastRevealedAt"),
            )
        )
    return items


def read_today_needs_review(
    conn: sqlite3.Connection, *, limit: int
) -> list[TodayNeedsReviewItem]:
    """Unit-less pack items with a persisted non-mastery reveal, newest first.

    Reads only: no FSRS card, weakness item or learning unit identity is
    created for these entries (#1077).
    """
    entries: list[TodayNeedsReviewItem] = []
    for thread in list_live_threads(conn):
        entries.extend(_thread_items(conn, thread))
    entries.sort(key=lambda entry: (entry.thread_id, entry.item_id))
    entries.sort(key=lambda entry: entry.last_revealed_at or "", reverse=True)
    return entries[: max(0, limit)]
