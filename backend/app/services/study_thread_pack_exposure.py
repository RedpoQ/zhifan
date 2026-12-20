"""Derive a pack item's persisted exposure state for the read path.

The coach-direct-reveal observation (#1072) is the durable fact that a learner
asked to be told the answer. The practice-pack read is a pure read, so this
module only queries observations the write path already committed and projects
each item's state: whether the item still needs review, whether the coach
revealed it, and when that happened last. A read never writes, backfills or
mutates any stored row (#1075).
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from app.storage.activity_repository import list_activity_observations

COACH_REVEAL_METHOD = "practice_pack_coach_reveal"
COACH_REVEAL_TAG = "coach_revealed_needs_review"
HINT_EXPOSURE_METHOD = "practice_pack_hint_exposure"
HINT_EXPOSURE_TAG = "hint_exposed"
PACK_ACTIVITY_PREFIX = "activity-pack-"


def pack_activity_id(thread_id: str) -> str:
    """The activity row every practice-pack observation is filed under."""
    return f"{PACK_ACTIVITY_PREFIX}{thread_id}"


def _exposed_item_id(row: Mapping[str, Any]) -> str | None:
    """The item a non-mastery exposure observation names, or ``None``.

    Only a committed non-independent exposure counts: an observation that
    claims independent mastery or did not expose the answer leaves the item
    untouched, so an unrecognised row can never mark an item as needing review.
    """
    if str(row["method"] or "") != COACH_REVEAL_METHOD:
        return None
    try:
        details = json.loads(row["details_json"] or "{}")
    except (TypeError, ValueError):
        return None
    if not isinstance(details, dict):
        return None
    item_id = details.get("itemId")
    if not isinstance(item_id, str) or not item_id:
        return None
    if details.get("independentMastery") is not False:
        return None
    if details.get("answerExposure") != "exposed":
        return None
    return item_id


def hint_exposed_for_pack(
    conn: sqlite3.Connection, thread_id: str, pack_id: str | None
) -> bool:
    """Whether this pack has a committed hint-exposure observation."""
    for row in list_activity_observations(conn, pack_activity_id(thread_id)):
        if str(row["method"] or "") != HINT_EXPOSURE_METHOD:
            continue
        if not bool(row["hint_used"]):
            continue
        try:
            details = json.loads(row["details_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(details, dict):
            continue
        if details.get("tag") != HINT_EXPOSURE_TAG:
            continue
        if details.get("independentMastery") is not False:
            continue
        if pack_id is None or details.get("packId") == pack_id:
            return True
    return False


def pack_exposure_index(
    conn: sqlite3.Connection, thread_id: str
) -> dict[str, dict[str, Any]]:
    """Latest persisted exposure of each revealed item in this thread.

    The index is keyed by ``itemId`` across the pack versions of the thread; the
    delivery step only reads entries for the active pack's own items, so a
    retired pack's item ids cannot mark a new item. Duplicate observations for
    one item keep the greatest ``occurred_at``.
    """
    latest: dict[str, str] = {}
    for row in list_activity_observations(conn, pack_activity_id(thread_id)):
        item_id = _exposed_item_id(row)
        if item_id is None:
            continue
        occurred_at = str(row["occurred_at"] or "")
        seen = latest.get(item_id)
        if seen is None or occurred_at > seen:
            latest[item_id] = occurred_at
    return {
        item_id: {
            "needsReview": True,
            "coachRevealed": True,
            "lastRevealedAt": occurred_at or None,
        }
        for item_id, occurred_at in latest.items()
    }


def item_exposure(
    exposure: Mapping[str, Mapping[str, Any]] | None, item_id: str
) -> dict[str, Any]:
    """One item's delivered exposure fields; untouched items get the defaults."""
    state = None if exposure is None else exposure.get(item_id)
    if state is None:
        return {"needsReview": False, "coachRevealed": False, "lastRevealedAt": None}
    last_revealed_at = state.get("lastRevealedAt")
    return {
        "needsReview": bool(state.get("needsReview")),
        "coachRevealed": bool(state.get("coachRevealed")),
        "lastRevealedAt": None if last_revealed_at is None else str(last_revealed_at),
    }
