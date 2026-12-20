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

from app.services.study_thread_pack_review_state import (
    HINT_EXPOSURE_METHOD,
    HINT_EXPOSURE_TAG,
    fold_review_states,
    pack_activity_id,
)
from app.storage.activity_repository import list_activity_observations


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
    """Persisted review state of each revealed or retested item in this thread.

    The index is keyed by ``itemId`` across the pack versions of the thread; the
    delivery step only reads entries for the active pack's own items, so a
    retired pack's item ids cannot mark a new item. The fold follows append
    order, so a later independent clear overrides an earlier reveal and a later
    reveal or retained retest restores ``needsReview`` with a fresh timestamp.
    """
    states = fold_review_states(
        list_activity_observations(conn, pack_activity_id(thread_id))
    )
    return {
        item_id: {
            "needsReview": bool(state["needsReview"]),
            "coachRevealed": bool(state["coachRevealed"]),
            "lastRevealedAt": state["lastRevealedAt"],
        }
        for item_id, state in states.items()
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
