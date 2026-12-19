"""Project thread-owner bundle fragments into the bounded Agent context.

The study-thread owner builds its own read shape (``study_thread_bundle``).
These pure functions only bound, copy and filter fields the owner already
returned; they never re-derive thread state and never write.
"""

from __future__ import annotations

from collections.abc import Mapping

MAX_THREAD_QUOTE_CHARS = 240
THREAD_QUOTE_TRUNCATION_MARK = "…（已截断）"


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _bounded_quote(value: object) -> str | None:
    text = _text(value)
    if text is None:
        return None
    if len(text) > MAX_THREAD_QUOTE_CHARS:
        return text[:MAX_THREAD_QUOTE_CHARS] + THREAD_QUOTE_TRUNCATION_MARK
    return text


def _int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def project_due_review(bundle: Mapping[str, object]) -> dict[str, object] | None:
    """The bundle's due answer, copied field by field, or ``None`` when absent.

    The count is not defaulted to 0: a bundle that carries no due answer is a
    fact this adapter does not have, and a real zero is only a zero when the
    owner said so.
    """

    count = bundle.get("dueReviewCount")
    if not isinstance(count, int) or isinstance(count, bool):
        return None
    items = bundle.get("dueItems")
    return {
        "dueReviewCount": count,
        "dueItems": [
            dict(item) for item in items if isinstance(item, Mapping)
        ] if isinstance(items, list) else [],
        "nextDueAt": _text(bundle.get("nextDueAt")),
    }


def project_continuity_state(
    raw: object, *, revoked: bool = False
) -> dict[str, object] | None:
    """Bound the owner's mainline and active-question projection (#998).

    ``None`` means the bundle carried no continuityState. A revoked thread drops
    both the mainline pointers and the active question: no content under the
    withdrawn ``study_threads:{id}`` authorization may reach a prompt.
    """

    if not isinstance(raw, Mapping):
        return None
    if revoked:
        return {
            "mainline": {"checkpointSummary": None, "nextAction": None},
            "activeQuestion": None,
        }
    mainline_raw = raw.get("mainline")
    mainline = mainline_raw if isinstance(mainline_raw, Mapping) else {}
    result: dict[str, object] = {
        "mainline": {
            "checkpointSummary": _text(mainline.get("checkpointSummary")),
            "nextAction": _text(mainline.get("nextAction")),
        },
        "activeQuestion": None,
    }
    active_raw = raw.get("activeQuestion")
    if revoked or not isinstance(active_raw, Mapping):
        return result
    checkpoint_id = _text(active_raw.get("checkpointId"))
    question = _bounded_quote(active_raw.get("question"))
    if checkpoint_id is None or question is None:
        return result
    result["activeQuestion"] = {
        "checkpointId": checkpoint_id,
        "question": question,
        "mainlineCheckpointSummary": _bounded_quote(
            active_raw.get("mainlineCheckpointSummary")
        ),
        "mainlineNextAction": _bounded_quote(
            active_raw.get("mainlineNextAction")
        ),
        "sequence": _int(active_raw.get("sequence")) or 0,
        "createdAt": _text(active_raw.get("createdAt")) or "",
    }
    return result


def active_question_projection(
    thread: Mapping[str, object] | None,
) -> tuple[str | None, str | None]:
    """Return the bounded pending question and mainline return text, if any."""

    if not isinstance(thread, Mapping):
        return None, None
    continuity = thread.get("continuityState")
    if not isinstance(continuity, Mapping):
        return None, None
    active = continuity.get("activeQuestion")
    if not isinstance(active, Mapping):
        return None, None
    question = _text(active.get("question"))
    if question is None:
        return None, None
    return question, (
        _text(active.get("mainlineNextAction"))
        or _text(active.get("mainlineCheckpointSummary"))
    )
