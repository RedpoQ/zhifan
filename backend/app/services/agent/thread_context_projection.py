"""Project thread-owner bundle fragments into the bounded Agent context.

The study-thread owner builds its own read shape (``study_thread_bundle``).
These pure functions only bound, copy and filter fields the owner already
returned; they never re-derive thread state and never write.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping

from app.services.agent.bounded_projection import (
    SNAPSHOT_READ_WINDOW,
    bounded_records,
)

MAX_THREAD_QUOTE_CHARS = 240
THREAD_QUOTE_TRUNCATION_MARK = "…（已截断）"
MAX_RECENT_OBSERVATIONS = 5
MAX_RECENT_OBSERVATIONS_CHARS = 4_000
MAX_RECENT_OBSERVATION_BODY_CHARS = 240
MAX_RECENT_OBSERVATION_DETAILS_CHARS = 600
RECENT_OBSERVATIONS_SOURCE = "storage.activity_repository.list_recent_observations"
RECENT_OBSERVATION_TRUNCATION_MARK = "…（已截断）"
RECENT_OBSERVATIONS_RECORDS = "records"
RECENT_OBSERVATIONS_NO_RECORDS = "no_records"
RECENT_OBSERVATIONS_NOT_PROVIDED = "not_provided"
RECENT_OBSERVATIONS_NOT_PROVIDED_REASON = (
    "requires_study_thread_objective_or_revision"
)
RECENT_OBSERVATIONS_THREAD_REVOKED_REASON = "study_thread_revoked"
RECENT_OBSERVATIONS_NOTICE = (
    "观察是系统记录的事实，不是证据、不是掌握结论，也不能代替用户复述或作答。"
)
SECTION_RECENT_OBSERVATIONS = "【数据·近期观察（只读投影，不是证据或掌握结论）】"
RECENT_OBSERVATIONS_NONE_NOTE = "本次范围内没有近期观察记录。"
RECENT_OBSERVATIONS_NOT_PROVIDED_NOTE = (
    "本次缺少可定位近期观察的上下文维度（学习线程、能力目标版本或资料修订），未提供近期观察。"
)
THREAD_NOTE_STATES = frozenset({"ready", "missing", "deleted"})
THREAD_SOURCE_STATES = frozenset({"none", "ready", "missing", "unlocatable"})


def text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def as_mapping(value: object) -> Mapping[str, object] | None:
    return value if isinstance(value, Mapping) else None


def bound_quote(value: object) -> str | None:
    value_text = text(value)
    if value_text is None:
        return None
    if len(value_text) > MAX_THREAD_QUOTE_CHARS:
        return value_text[:MAX_THREAD_QUOTE_CHARS] + THREAD_QUOTE_TRUNCATION_MARK
    return value_text


def int_or_none(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def thread_source(source: Mapping[str, object] | None) -> dict[str, object] | None:
    """The versioned bindings a source ref may carry (nothing else is copied)."""

    if not source:
        return None
    kept = {
        key: text(source.get(key))
        for key in ("documentId", "learningUnitId", "chunkId", "contentRevisionId")
        if text(source.get(key)) is not None
    }
    return kept or None


def binding_state(value: object) -> tuple[str | None, object]:
    """Read one ``{status, <object>}`` binding state, tolerating a bare status."""

    if isinstance(value, Mapping):
        status = text(value.get("status"))
        payload = next(
            (value[key] for key in ("note", "source") if key in value), None
        )
        return status, payload
    return text(value), None


def thread_source_state(value: object, source: Mapping[str, object] | None) -> str:
    state = text(value)
    if state in THREAD_SOURCE_STATES:
        return state
    return "none" if source is None else "unlocatable"


def note_state_hint(state: str | None) -> str:
    return state if state in THREAD_NOTE_STATES else "missing"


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
        "nextDueAt": text(bundle.get("nextDueAt")),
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
            "checkpointSummary": text(mainline.get("checkpointSummary")),
            "nextAction": text(mainline.get("nextAction")),
        },
        "activeQuestion": None,
    }
    active_raw = raw.get("activeQuestion")
    if revoked or not isinstance(active_raw, Mapping):
        return result
    checkpoint_id = text(active_raw.get("checkpointId"))
    question = bound_quote(active_raw.get("question"))
    if checkpoint_id is None or question is None:
        return result
    result["activeQuestion"] = {
        "checkpointId": checkpoint_id,
        "question": question,
        "mainlineCheckpointSummary": bound_quote(
            active_raw.get("mainlineCheckpointSummary")
        ),
        "mainlineNextAction": bound_quote(
            active_raw.get("mainlineNextAction")
        ),
        "sequence": int_or_none(active_raw.get("sequence")) or 0,
        "createdAt": text(active_raw.get("createdAt")) or "",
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
    question = text(active.get("question"))
    if question is None:
        return None, None
    return question, (
        text(active.get("mainlineNextAction"))
        or text(active.get("mainlineCheckpointSummary"))
    )


def recent_observation_scope(thread=None, material=None) -> dict[str, object]:
    """The dimensions one run may read recent Observations through.

    Every field is read from the already-resolved context: the thread's own
    identity and binding, or the selected material's identity. Missing
    dimensions stay ``None`` and are named in ``missingDimensions`` by the
    projection; no value is inferred from a goal or from another thread.
    """

    study_thread_id = None if thread is None else text(getattr(thread, "id", None))
    objective_version_id = (
        None if thread is None else text(getattr(thread, "objective_version_id", None))
    )
    source = (
        as_mapping(getattr(thread, "source", None)) if thread is not None else None
    )
    document_id = None if source is None else text(source.get("documentId"))
    learning_unit_id = None if source is None else text(source.get("learningUnitId"))
    content_revision_id = (
        None if source is None else text(source.get("contentRevisionId"))
    )
    explainer_revision_id = (
        None if thread is None else text(getattr(thread, "explainer_revision_id", None))
    )
    if content_revision_id is None and explainer_revision_id is not None:
        content_revision_id = explainer_revision_id
    if material is not None:
        document_id = document_id or text(getattr(material, "document_id", None))
        learning_unit_id = learning_unit_id or text(
            getattr(material, "learning_unit_id", None)
        )
        content_revision_id = content_revision_id or text(
            getattr(material, "content_revision_id", None)
        )
    return {
        "studyThreadId": study_thread_id,
        "objectiveVersionId": objective_version_id,
        "contentRevisionId": content_revision_id,
        "learningUnitId": learning_unit_id,
        "documentId": document_id,
    }


def _clip_detail_value(value: object, limit: int) -> object:
    if isinstance(value, str):
        if len(value) <= limit:
            return value
        return value[:limit] + RECENT_OBSERVATION_TRUNCATION_MARK
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, list):
        return [_clip_detail_value(item, limit) for item in value[:5]]
    if isinstance(value, Mapping):
        return {
            str(key): _clip_detail_value(item, limit)
            for key, item in list(value.items())[:8]
        }
    return str(value)[:limit]


def _bounded_details(raw: object) -> dict[str, object]:
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        decoded = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(decoded, Mapping):
        return {}
    for limit in (80, 30):
        clipped = {
            str(key): _clip_detail_value(value, limit)
            for key, value in list(decoded.items())[:12]
        }
        if (
            len(json.dumps(clipped, ensure_ascii=False, sort_keys=True))
            <= MAX_RECENT_OBSERVATION_DETAILS_CHARS
        ):
            return clipped
    return {"truncated": True, "keys": sorted(str(key) for key in decoded)[:12]}


def _recent_observation_item(row: Mapping[str, object]) -> dict[str, object]:
    body = row.get("body")
    body_text = body if isinstance(body, str) else str(body or "")
    truncated = len(body_text) > MAX_RECENT_OBSERVATION_BODY_CHARS
    if truncated:
        body_text = (
            body_text[:MAX_RECENT_OBSERVATION_BODY_CHARS]
            + RECENT_OBSERVATION_TRUNCATION_MARK
        )
    hint_recorded = bool(row.get("hint_recorded"))
    return {
        "id": str(row.get("id") or ""),
        "activityId": str(row.get("activity_id") or ""),
        "resourceRef": {
            "kind": str(row.get("resource_kind") or ""),
            "id": str(row.get("resource_id") or ""),
            "revision": row.get("observed_revision"),
        },
        "sourceType": str(row.get("source_type") or ""),
        "method": str(row.get("method") or ""),
        "hintUsed": bool(row.get("hint_used")) if hint_recorded else None,
        "occurredAt": row.get("occurred_at"),
        "observedRevision": row.get("observed_revision"),
        "body": body_text,
        "bodyTruncated": truncated,
        "details": _bounded_details(row.get("details_json")),
        "supersedesId": row.get("supersedes_id"),
        "stamp": row.get("request_fingerprint"),
        "createdAt": row.get("created_at"),
        "capabilityConclusion": None,
    }


def _prompt_text(value: object) -> str | None:
    return text(value)


def render_recent_observations_section(recent: Mapping[str, object]) -> str:
    """Render bounded recent observations as read-only data, never evidence."""

    lines = [SECTION_RECENT_OBSERVATIONS]
    if _prompt_text(recent.get("state")) == "not_provided":
        lines.append(RECENT_OBSERVATIONS_NOT_PROVIDED_NOTE)
        return "\n".join(lines)
    items = recent.get("items")
    rows = (
        [row for row in items if isinstance(row, Mapping)]
        if isinstance(items, list)
        else []
    )
    if not rows:
        lines.append(RECENT_OBSERVATIONS_NONE_NOTE)
        return "\n".join(lines)
    notice = _prompt_text(recent.get("notice"))
    if notice:
        lines.append(notice)
    for index, row in enumerate(rows, start=1):
        occurred = _prompt_text(row.get("occurredAt")) or "时间未知"
        source_type = _prompt_text(row.get("sourceType")) or "unknown"
        method = _prompt_text(row.get("method")) or "unspecified"
        ref = row.get("resourceRef")
        ref_map = ref if isinstance(ref, Mapping) else {}
        resource = f"{ref_map.get('kind') or 'resource'}:{ref_map.get('id') or ''}"
        body = _prompt_text(row.get("body")) or "（没有正文）"
        observation_id = _prompt_text(row.get("id")) or ""
        line = (
            f"{index}. ({observation_id}) "
            f"[{occurred} · {source_type}/{method} · {resource}] {body}"
        )
        supersedes = _prompt_text(row.get("supersedesId"))
        if supersedes:
            line += f"（修正或替代观察 {supersedes}）"
        lines.append(line)
    omitted = recent.get("omitted")
    if isinstance(omitted, int) and omitted > 0:
        lines.append(f"（另有 {omitted} 条更早的观察因本次预算没有发送。）")
    return "\n".join(lines)


def recent_observations_fingerprint(recent: Mapping[str, object] | None) -> str:
    """SHA-256 of :func:`render_recent_observations_section`."""

    rendered = (
        render_recent_observations_section(recent)
        if isinstance(recent, Mapping)
        else ""
    )
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def recent_observation_ids(
    recent: Mapping[str, object] | None,
) -> list[str] | None:
    """The projected observation ids in send order, or ``None`` when none sent."""

    if not isinstance(recent, Mapping):
        return None
    items = recent.get("items")
    if not isinstance(items, list):
        return None
    ids = [
        str(item.get("id") or "")
        for item in items
        if isinstance(item, Mapping) and str(item.get("id") or "")
    ]
    return ids or None


def project_recent_observations(
    rows: list[Mapping[str, object]],
    *,
    as_of: str,
    scope: Mapping[str, object],
    revoked_refs: frozenset[str] = frozenset(),
    window_full: bool = False,
) -> dict[str, object]:
    """Bound the observations one resolved run may send, or say why not.

    Scope is a hard filter already applied by the storage read: this adapter
    only drops revoked rows, sorts deterministically, bounds the window and
    reports the honest state. A run with no scope dimension at all is
    ``not_provided`` rather than ``no_records``; a revoked thread drops every
    observation under it instead of sending withdrawn content.
    """

    missing = [
        key
        for key in (
            "studyThreadId",
            "objectiveVersionId",
            "contentRevisionId",
            "learningUnitId",
            "documentId",
        )
        if not scope.get(key)
    ]
    base: dict[str, object] = {
        "source": RECENT_OBSERVATIONS_SOURCE,
        "timestamp": as_of,
        "scope": dict(scope),
        "missingDimensions": missing,
    }
    study_thread_id = scope.get("studyThreadId")
    if isinstance(study_thread_id, str) and (
        f"study_threads:{study_thread_id}" in revoked_refs
    ):
        return {
            **base,
            "state": RECENT_OBSERVATIONS_NOT_PROVIDED,
            "reason": RECENT_OBSERVATIONS_THREAD_REVOKED_REASON,
        }
    if len(missing) == 5:
        return {
            **base,
            "state": RECENT_OBSERVATIONS_NOT_PROVIDED,
            "reason": RECENT_OBSERVATIONS_NOT_PROVIDED_REASON,
        }
    items: list[dict[str, object]] = []
    for row in rows:
        observation_id = str(row.get("id") or "")
        activity_id = str(row.get("activity_id") or "")
        if f"learning_observations:{observation_id}" in revoked_refs:
            continue
        if f"learning_activities:{activity_id}" in revoked_refs:
            continue
        items.append(_recent_observation_item(row))
    items.sort(
        key=lambda item: (
            str(item.get("occurredAt") or ""),
            str(item.get("id") or ""),
        ),
        reverse=True,
    )
    visible_window = items[:SNAPSHOT_READ_WINDOW]
    window_truncated = window_full or len(items) > SNAPSHOT_READ_WINDOW
    return {
        **base,
        "state": (
            RECENT_OBSERVATIONS_RECORDS
            if visible_window
            else RECENT_OBSERVATIONS_NO_RECORDS
        ),
        "count": len(visible_window),
        "countComplete": not window_truncated,
        "notice": RECENT_OBSERVATIONS_NOTICE,
        **bounded_records(
            visible_window,
            MAX_RECENT_OBSERVATIONS_CHARS,
            "近期观察",
            max_items=MAX_RECENT_OBSERVATIONS,
        ),
    }


__all__ = [
    "MAX_RECENT_OBSERVATIONS",
    "MAX_RECENT_OBSERVATIONS_CHARS",
    "MAX_RECENT_OBSERVATION_BODY_CHARS",
    "MAX_RECENT_OBSERVATION_DETAILS_CHARS",
    "MAX_THREAD_QUOTE_CHARS",
    "RECENT_OBSERVATIONS_NO_RECORDS",
    "RECENT_OBSERVATIONS_NONE_NOTE",
    "RECENT_OBSERVATIONS_NOTICE",
    "RECENT_OBSERVATIONS_NOT_PROVIDED",
    "RECENT_OBSERVATIONS_NOT_PROVIDED_NOTE",
    "RECENT_OBSERVATIONS_NOT_PROVIDED_REASON",
    "RECENT_OBSERVATIONS_RECORDS",
    "RECENT_OBSERVATIONS_SOURCE",
    "RECENT_OBSERVATIONS_THREAD_REVOKED_REASON",
    "RECENT_OBSERVATION_TRUNCATION_MARK",
    "SECTION_RECENT_OBSERVATIONS",
    "THREAD_NOTE_STATES",
    "THREAD_QUOTE_TRUNCATION_MARK",
    "THREAD_SOURCE_STATES",
    "active_question_projection",
    "as_mapping",
    "binding_state",
    "bound_quote",
    "int_or_none",
    "note_state_hint",
    "project_continuity_state",
    "project_due_review",
    "project_recent_observations",
    "recent_observation_ids",
    "recent_observations_fingerprint",
    "render_recent_observations_section",
    "recent_observation_scope",
    "text",
    "thread_source",
    "thread_source_state",
]
