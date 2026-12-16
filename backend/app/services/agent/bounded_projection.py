"""Character/item bounding helpers shared by the learning-state projections.

Kept dependency-free so both the scoped ``learning_state_projection`` and its
attempt projection can use the same honest omission counting without importing
each other (G11 / G6). ``SNAPSHOT_READ_WINDOW`` is the single read window for
owner queries with no scope parameter: a read that fills it is a lower bound,
never "complete" (that is what ``countComplete``/``windowFull`` report).
"""

from __future__ import annotations

import json

DEFAULT_MAX_ITEMS = 5
SNAPSHOT_READ_WINDOW = 200


def bounded_mapping(
    facts: dict[str, object], limit: int, label: str
) -> dict[str, object]:
    """Bound one fact group, preserving provenance and an honest omission count."""
    metadata = {key: facts[key] for key in ("source", "timestamp") if key in facts}
    visible = dict(facts)
    omitted = 0
    remaining = [key for key in facts if key not in metadata]
    while True:
        candidate: dict[str, object] = {
            **visible,
            "limitChars": limit,
            "chars": len(json.dumps(visible, ensure_ascii=False, sort_keys=True)),
            "omitted": omitted,
        }
        if omitted:
            candidate["truncation"] = f"{label}已截断，还有 {omitted} 条未显示"
        encoded_size = len(json.dumps(candidate, ensure_ascii=False, sort_keys=True))
        if encoded_size <= limit or not remaining:
            candidate["chars"] = encoded_size
            return candidate
        visible.pop(remaining.pop(), None)
        omitted += 1


def bounded_records(
    items: list[dict[str, object]],
    limit: int,
    label: str,
    *,
    max_items: int = DEFAULT_MAX_ITEMS,
) -> dict[str, object]:
    """Keep whole records in order until the item or character bound is reached."""
    visible: list[dict[str, object]] = []
    used = 0
    for item in items:
        size = len(json.dumps(item, ensure_ascii=False, sort_keys=True))
        if len(visible) >= max_items or used + size > limit:
            break
        visible.append(item)
        used += size
    omitted = len(items) - len(visible)
    result: dict[str, object] = {
        "items": visible,
        "limitChars": limit,
        "chars": used,
        "omitted": omitted,
    }
    if omitted:
        result["truncation"] = f"{label}已截断，还有 {omitted} 条未显示"
    return result


__all__ = [
    "DEFAULT_MAX_ITEMS",
    "SNAPSHOT_READ_WINDOW",
    "bounded_mapping",
    "bounded_records",
]
