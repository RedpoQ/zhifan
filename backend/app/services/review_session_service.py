"""Multi-granularity review sessions (application layer).

Boundary (plan §5.5, DESKTOP_V1_CONTRACTS §2, §5.5):

* a **session** is an activity against an explicit scope. Its lifecycle is
  ``prepared`` → ``active`` → ``completed`` / ``abandoned``; every other
  transition is refused. ``completed`` only says *this review activity ended*.
  It never means "verified", "mastered" or "capability reached" - every
  response keeps ``verification: None`` and every session keeps
  ``mastery: None``;
* the **scope** is a discriminated union (``concept`` / ``note`` /
  ``resource_section`` / ``capability`` / ``phase``). Revision fields inside the
  scope are frozen pointers supplied by the caller. This round has no
  server-side source for note/concept/capability revisions (W4/W5 own those
  tables), so they are recorded verbatim and never invented. The deliberate
  consequence: a scope revision is an assertion, not a verification, and it is
  reported as such;
* **prompts**, **hints** and **responses** are recorded separately. Hints never
  become part of the answer text; responses carry the learner's actual words,
  optionally a self-assessment and an observation reference, so the fact store
  stays W1's ``learning_observations``;
* **teaching segments** belong to the same session and the same activity, so
  ``review → teaching → review`` returns to the same session. The answer draft
  lives on the client; nothing here duplicates it;
* **follow-up checks** only answer "when to suggest checking again". ``due_at``
  is ``None`` when the server has no explicit date, the reasons are always
  enumerated, and the list order puts unknown dates last instead of ranking them
  as the worst. No interval constant is presented as scientifically optimal;
* legacy ``review_tasks`` are untouched. Their read-only union projection lives
  in ``app/services/legacy_review_adapter.py``.

All SQL lives in ``app/storage/review_session_repository.py``; this module owns
validation, state decisions and transaction boundaries.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from app.storage import database as storage_database
from app.storage.activity_repository import (
    get_activity,
    get_document_current_revision,
    get_learning_unit_revision,
    get_observation,
)
from app.storage.database import connection, get_readonly_connection
from app.storage.goal_intent_repository import get_capability, get_goal, get_phase
from app.storage.note_repository import get_note, get_note_revision
from app.storage.repositories import get_learning_unit
from app.storage.migrations.m0009_review_feedback import (
    FEEDBACK_SOURCE_TYPES,
    FEEDBACK_VERDICTS,
)
from app.storage.migrations.m0006_review_sessions import (
    PROMPT_INTERACTIONS,
    PROMPT_ORIGINS,
    RESPONSE_SOURCE_TYPES,
    SCHEDULE_STATES,
    SCOPE_KINDS,
    SELF_ASSESSMENTS,
    SESSION_STATES,
    TEACHING_ARTIFACT_KINDS,
)
from app.storage.review_session_repository import (
    close_teaching_segment as _close_teaching_segment,
    find_feedback_by_dedupe_key,
    find_hint_by_dedupe_key,
    find_open_teaching_segment,
    find_prompt_by_dedupe_key,
    find_response_by_dedupe_key,
    find_schedule_by_dedupe_key,
    find_session_by_idempotency_key,
    find_teaching_segment_by_dedupe_key,
    get_prompt,
    get_response,
    get_schedule,
    get_session as _get_session_row,
    get_teaching_segment as _get_teaching_segment_row,
    insert_feedback,
    insert_hint,
    insert_prompt,
    insert_response,
    insert_schedule,
    insert_session,
    insert_teaching_segment,
    list_hints,
    list_prompts,
    list_responses,
    list_schedules as _list_schedules,
    list_session_feedbacks,
    list_sessions as _list_sessions,
    list_teaching_segments,
    next_prompt_sequence,
    transition_session,
    update_schedule_state,
)

APPLIED = "applied"
ALREADY_APPLIED = "already_applied"

#: Required and optional keys per scope kind. Unknown keys are refused instead
#: of being silently stored: the union is frozen by this table, not by hope.
SCOPE_FIELDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "concept": (("conceptId",), ("label", "goalId")),
    "note": (("noteId",), ("noteRevision", "title")),
    "resource_section": (("documentId", "unitId"), ("contentRevisionId", "title")),
    "capability": (("capabilityId",), ("label", "goalId")),
    "phase": (("phaseId",), ("label", "goalId")),
}

#: Allowed schedule transitions. ``reviewed`` is terminal and means "a review
#: happened", not "learned".
SCHEDULE_TRANSITIONS: dict[str, frozenset[str]] = {
    "scheduled": frozenset({"deferred", "ignored", "reviewed"}),
    "deferred": frozenset({"scheduled", "ignored", "reviewed"}),
    "ignored": frozenset({"scheduled"}),
    "reviewed": frozenset(),
}


class ReviewSessionError(ValueError):
    """Domain error carrying a frozen contract code and an HTTP status."""

    def __init__(self, code: str, message: str, status: int = 422) -> None:
        self.code = code
        self.status = status
        super().__init__(message)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def default_db_path() -> Path:
    """Resolve the active database path for the API layer (gate G10)."""
    return storage_database.get_default_database_path()


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _fingerprint(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_text(value: object, *, code: str, message: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ReviewSessionError(code, message)
    return text


def _require_member(value: object, allowed: tuple[str, ...] | frozenset[str], *, code: str, message: str) -> str:
    text = _require_text(value, code=code, message=message)
    if text not in allowed:
        raise ReviewSessionError(code, message)
    return text


def validate_scope(scope_kind: object, scope: object) -> dict[str, Any]:
    """Validate one scope against its frozen shape and return it normalized.

    Refusals are explicit: an unknown kind, a missing or blank required field,
    an unknown key, or a nested value that is not a scalar. Silently accepting
    a broken scope would make "review this note" point at nothing.
    """
    kind = _require_member(
        scope_kind,
        SCOPE_KINDS,
        code="INVALID_REVIEW_SCOPE",
        message="不支持的复习范围类型。",
    )
    if not isinstance(scope, Mapping):
        raise ReviewSessionError("INVALID_REVIEW_SCOPE", "复习范围必须是一个对象。")
    required, optional = SCOPE_FIELDS[kind]
    allowed = set(required) | set(optional)
    unknown = sorted(set(scope) - allowed)
    if unknown:
        raise ReviewSessionError(
            "INVALID_REVIEW_SCOPE",
            f"复习范围包含未知字段：{', '.join(unknown)}。",
        )
    normalized: dict[str, Any] = {}
    for key in required:
        normalized[key] = _require_text(
            scope.get(key),
            code="INVALID_REVIEW_SCOPE",
            message=f"复习范围缺少必填字段：{key}。",
        )
    for key in optional:
        if key not in scope:
            continue
        value = scope[key]
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise ReviewSessionError(
                "INVALID_REVIEW_SCOPE",
                f"复习范围字段 {key} 必须是字符串或整数。",
            )
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise ReviewSessionError(
                    "INVALID_REVIEW_SCOPE",
                    f"复习范围字段 {key} 不能为空。",
                )
        normalized[key] = value
    return normalized


def _verified_scope(conn: sqlite3.Connection, scope_kind: str, scope: Mapping[str, Any]) -> dict[str, Any]:
    """Check the scope against the server's own rows and freeze its revision.

    W6-03 requires stable ids *and* the revision that was reviewed. W4 (notes),
    W1 (documents/units) and W5 (goals/capabilities/phases) own those rows, so
    this function only reads them through their repositories:

    * ``note``: the note must exist and not be soft-deleted; ``noteRevision`` is
      kept when the caller froze one (an older revision is legitimately
      reviewable) and filled from the note's current revision otherwise;
    * ``resource_section``: the unit must exist and belong to the document;
      ``contentRevisionId`` is compared with the unit's revision
      (``REVISION_CONFLICT`` when they differ) and filled from it otherwise;
    * ``capability`` / ``phase``: the row must exist, and a supplied ``goalId``
      must be that row's goal (``INVALID_REVIEW_SCOPE`` otherwise);
    * ``concept``: there is no concept table (concepts are user words); a
      supplied ``goalId`` must still reference an existing goal.

    A frozen revision is a record of what the learner reviewed, never a claim
    that the current content is verified.
    """
    frozen = dict(scope)
    if scope_kind == "note":
        note = get_note(conn, str(frozen["noteId"]))
        if note is None or note["deleted_at"] is not None:
            raise ReviewSessionError("RESOURCE_NOT_FOUND", "笔记不存在或已删除。", 404)
        revision = frozen.get("noteRevision")
        current = int(note["current_revision"])
        if revision is None:
            frozen["noteRevision"] = current
        else:
            if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
                raise ReviewSessionError("INVALID_REVIEW_SCOPE", "笔记修订号必须是正整数。")
            if get_note_revision(conn, str(frozen["noteId"]), revision) is None:
                raise ReviewSessionError(
                    "RESOURCE_NOT_FOUND", f"笔记修订 {revision} 不存在。", 404
                )
        return frozen
    if scope_kind == "resource_section":
        document_id = str(frozen["documentId"])
        unit_id = str(frozen["unitId"])
        if get_document_current_revision(conn, document_id) is None:
            raise ReviewSessionError("RESOURCE_NOT_FOUND", "资料不存在。", 404)
        unit = get_learning_unit(conn, unit_id)
        if unit is None or unit["document_id"] != document_id:
            raise ReviewSessionError("RESOURCE_NOT_FOUND", "学习单元不属于该资料。", 404)
        unit_revision = get_learning_unit_revision(conn, unit_id)
        revision = frozen.get("contentRevisionId")
        if revision is None:
            if unit_revision is not None:
                frozen["contentRevisionId"] = unit_revision
        elif unit_revision is not None and str(revision) != unit_revision:
            raise ReviewSessionError(
                "REVISION_CONFLICT", "学习单元已在别处更新，请重新读取后再创建复习。", 409
            )
        return frozen
    if scope_kind == "capability":
        capability = get_capability(conn, str(frozen["capabilityId"]))
        if capability is None:
            raise ReviewSessionError("RESOURCE_NOT_FOUND", "能力维度不存在。", 404)
        if frozen.get("goalId") is not None and str(frozen["goalId"]) != capability["goal_id"]:
            raise ReviewSessionError("INVALID_REVIEW_SCOPE", "能力维度不属于该目标。")
        return frozen
    if scope_kind == "phase":
        phase = get_phase(conn, str(frozen["phaseId"]))
        if phase is None:
            raise ReviewSessionError("RESOURCE_NOT_FOUND", "阶段不存在。", 404)
        if frozen.get("goalId") is not None and str(frozen["goalId"]) != phase["goal_id"]:
            raise ReviewSessionError("INVALID_REVIEW_SCOPE", "阶段不属于该目标。")
        return frozen
    goal_id = frozen.get("goalId")
    if goal_id is not None and get_goal(conn, str(goal_id)) is None:
        raise ReviewSessionError("RESOURCE_NOT_FOUND", "目标不存在。", 404)
    return frozen


def _scope_json(scope: Mapping[str, Any]) -> str:
    return json.dumps(dict(scope), ensure_ascii=False, sort_keys=True)


# ---------------------------------------------------------------------------
# Row -> payload
# ---------------------------------------------------------------------------


def _prompt_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "sessionId": row["session_id"],
        "sequence": int(row["sequence"]),
        "interaction": row["interaction"],
        "body": row["body"],
        "origin": row["origin"],
        "originRef": row["origin_ref"],
        "createdAt": row["created_at"],
    }


def _hint_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "sessionId": row["session_id"],
        "promptId": row["prompt_id"],
        "level": None if row["level"] is None else int(row["level"]),
        "body": row["body"],
        "revealedAt": row["revealed_at"],
        "createdAt": row["created_at"],
    }


def _feedback_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "responseId": row["response_id"],
        "sourceType": row["source_type"],
        "verdict": row["verdict"],
        "body": row["body"],
        "modelRef": row["model_ref"],
        "producedAt": row["produced_at"],
        "createdAt": row["created_at"],
        # Feedback is attributed feedback, not a mastered state.
        "mastery": None,
        "capabilityConclusion": None,
    }


def _response_dict(
    row: sqlite3.Row, feedbacks: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {
        "id": row["id"],
        "sessionId": row["session_id"],
        "promptId": row["prompt_id"],
        "body": row["body"],
        "selfAssessment": row["self_assessment"],
        "selfAssessmentSource": None if row["self_assessment"] is None else row["source_type"],
        "sourceType": row["source_type"],
        "hintUsed": bool(row["hint_used"]),
        "occurredAt": row["occurred_at"],
        "observationId": row["observation_id"],
        "createdAt": row["created_at"],
        "feedbacks": list(feedbacks or ()),
        # A self-report and a recorded answer are facts; neither is a verdict.
        "verification": None,
        "capabilityConclusion": None,
    }


def _teaching_segment_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "sessionId": row["session_id"],
        "reason": row["reason"],
        "state": row["state"],
        "artifactKind": row["artifact_kind"],
        "artifactId": row["artifact_id"],
        # Opaque client reference to the answer draft that must survive the
        # teaching detour. The draft itself stays in the workspace draft store.
        "draftRef": row["draft_ref"],
        "startedAt": row["started_at"],
        "endedAt": row["ended_at"],
    }


def _schedule_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "sessionId": row["session_id"],
        "scopeKind": row["scope_kind"],
        "scope": None if row["scope_json"] is None else json.loads(row["scope_json"]),
        "dueAt": row["due_at"],
        "state": row["state"],
        "reason": row["reason"],
        "evidence": json.loads(row["evidence_json"] or "{}"),
        "revision": int(row["revision"]),
        # A check schedule never carries a mastery judgement.
        "mastery": None,
        "capabilityConclusion": None,
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _session_dict(
    conn: sqlite3.Connection, row: sqlite3.Row, *, include_records: bool = False
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": row["id"],
        "scopeKind": row["scope_kind"],
        "scope": json.loads(row["scope_json"]),
        "state": row["state"],
        "revision": int(row["revision"]),
        "activityId": row["activity_id"],
        "title": row["title"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "startedAt": row["started_at"],
        "endedAt": row["ended_at"],
        # A session never asserts mastery or a capability conclusion. These keys
        # are explicit nulls so no client can read a missing field as "still
        # loading" and then label completion as mastery.
        "mastery": None,
        "capabilityConclusion": None,
    }
    if include_records:
        responses = list_responses(conn, row["id"])
        feedback_by_response: dict[str, list[dict[str, Any]]] = {}
        for feedback in list_session_feedbacks(conn, row["id"]):
            feedback_by_response.setdefault(str(feedback["response_id"]), []).append(
                _feedback_dict(feedback)
            )
        payload["records"] = {
            "prompts": [_prompt_dict(item) for item in list_prompts(conn, row["id"])],
            "hints": [_hint_dict(item) for item in list_hints(conn, row["id"])],
            "responses": [
                _response_dict(item, feedback_by_response.get(str(item["id"])))
                for item in responses
            ],
            "teachingSegments": [
                _teaching_segment_dict(item)
                for item in list_teaching_segments(conn, row["id"])
            ],
        }
    return payload


def _require_session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row:
    row = _get_session_row(conn, session_id)
    if row is None:
        raise ReviewSessionError("RESOURCE_NOT_FOUND", "复习会话不存在。", 404)
    return row


def _require_editable(row: sqlite3.Row, action: str) -> None:
    if row["state"] not in ("prepared", "active"):
        raise ReviewSessionError(
            "INVALID_SESSION_TRANSITION",
            f"会话已{('完成' if row['state'] == 'completed' else '放弃')}，不能再{action}。",
            409,
        )


def _require_prompt_in_session(
    conn: sqlite3.Connection, session_id: str, prompt_id: str | None
) -> str | None:
    if prompt_id is None:
        return None
    prompt = get_prompt(conn, prompt_id)
    if prompt is None or prompt["session_id"] != session_id:
        raise ReviewSessionError("INVALID_PROMPT_REF", "题目不属于该复习会话。", 422)
    return prompt_id


# ---------------------------------------------------------------------------
# Composable in-transaction entry points
#
# A study-thread command owns one SQLite transaction that may also append a
# review prompt / hint / response. These helpers run on the caller's connection
# and never begin, commit or roll back. They reuse the same validation and
# insert primitives as the public functions; the caller's command receipt is
# the idempotency boundary, so a retried command never reaches them twice.
# ---------------------------------------------------------------------------


def get_session_in_tx(
    conn: sqlite3.Connection, session_id: str, *, include_records: bool = True
) -> dict[str, Any]:
    row = _get_session_row(conn, session_id)
    if row is None:
        raise ReviewSessionError("RESOURCE_NOT_FOUND", "复习会话不存在。", 404)
    return _session_dict(conn, row, include_records=include_records)


def create_session_in_tx(
    conn: sqlite3.Connection,
    *,
    scope_kind: str,
    scope: Mapping[str, Any],
    activity_id: str | None = None,
    title: str | None = None,
    session_id: str | None = None,
    timestamp: str | None = None,
    idempotency_key: str | None = None,
    request_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Create a ``prepared`` session inside the caller's transaction."""
    normalized = validate_scope(scope_kind, scope)
    created_at = timestamp or _now()
    identifier = session_id or f"review-session-{uuid.uuid4().hex}"
    if _get_session_row(conn, identifier) is not None:
        raise ReviewSessionError("IDEMPOTENCY_CONFLICT", "复习会话标识已存在。", 409)
    if activity_id is not None and get_activity(conn, activity_id) is None:
        raise ReviewSessionError("RESOURCE_NOT_FOUND", "活动不存在。", 404)
    verified = _verified_scope(conn, scope_kind, normalized)
    insert_session(
        conn,
        id=identifier,
        scope_kind=scope_kind,
        scope_json=_scope_json(verified),
        state="prepared",
        revision=1,
        activity_id=activity_id,
        title=None
        if title is None
        else _require_text(title, code="INVALID_TITLE", message="标题不能为空。"),
        idempotency_key=idempotency_key,
        request_fingerprint=request_fingerprint,
        created_at=created_at,
        updated_at=created_at,
        started_at=None,
        ended_at=None,
    )
    return _session_dict(conn, _require_session(conn, identifier), include_records=True)


def activate_session_in_tx(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    expected_revision: int,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """``prepared`` → ``active`` inside the caller's transaction."""
    row = _require_session(conn, session_id)
    if row["state"] != "prepared":
        raise ReviewSessionError(
            "INVALID_SESSION_TRANSITION",
            f"不能从 {row['state']} 开始复习。",
            409,
        )
    now = timestamp or _now()
    updated = transition_session(
        conn,
        session_id=session_id,
        from_state="prepared",
        to_state="active",
        expected_revision=int(expected_revision),
        updated_at=now,
        started_at=now,
        ended_at=None,
    )
    if updated != 1:
        raise ReviewSessionError(
            "REVISION_CONFLICT", "复习会话状态已变化，请重新读取。", 409
        )
    return _session_dict(conn, _require_session(conn, session_id), include_records=True)


def record_prompt_in_tx(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    interaction: str,
    body: str,
    origin: str,
    origin_ref: str | None = None,
    dedupe_key: str | None = None,
    prompt_id: str | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Record a prompt inside the caller's transaction."""
    interaction_value = _require_member(
        interaction,
        PROMPT_INTERACTIONS,
        code="INVALID_PROMPT",
        message="不支持的作答方式。",
    )
    origin_value = _require_member(
        origin, PROMPT_ORIGINS, code="INVALID_PROMPT", message="不支持的题目来源。"
    )
    body_value = _require_text(body, code="INVALID_PROMPT", message="题目内容不能为空。")
    key = dedupe_key or f"prompt-{uuid.uuid4().hex}"
    fingerprint = _fingerprint(
        {
            "sessionId": session_id,
            "interaction": interaction_value,
            "body": body_value,
            "origin": origin_value,
            "originRef": origin_ref,
        }
    )
    _require_editable(_require_session(conn, session_id), "新增题目")
    insert_prompt(
        conn,
        id=prompt_id or f"review-prompt-{uuid.uuid4().hex}",
        session_id=session_id,
        sequence=next_prompt_sequence(conn, session_id),
        interaction=interaction_value,
        body=body_value,
        origin=origin_value,
        origin_ref=None
        if origin_ref is None
        else _require_text(origin_ref, code="INVALID_PROMPT", message="来源标识不能为空。"),
        dedupe_key=key,
        request_fingerprint=fingerprint,
        created_at=timestamp or _now(),
    )
    return _prompt_dict(find_prompt_by_dedupe_key(conn, key))


def record_hint_in_tx(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    body: str,
    prompt_id: str | None = None,
    level: int | None = None,
    revealed_at: str | None = None,
    dedupe_key: str | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Record a revealed hint inside the caller's transaction."""
    body_value = _require_text(body, code="INVALID_HINT", message="提示内容不能为空。")
    if level is not None and (
        isinstance(level, bool) or not isinstance(level, int) or level < 1
    ):
        raise ReviewSessionError("INVALID_HINT", "提示层级必须是正整数。")
    key = dedupe_key or f"hint-{uuid.uuid4().hex}"
    fingerprint = _fingerprint(
        {
            "sessionId": session_id,
            "promptId": prompt_id,
            "level": level,
            "body": body_value,
            "revealedAt": revealed_at,
        }
    )
    _require_editable(_require_session(conn, session_id), "新增提示")
    _require_prompt_in_session(conn, session_id, prompt_id)
    insert_hint(
        conn,
        id=f"review-hint-{uuid.uuid4().hex}",
        session_id=session_id,
        prompt_id=prompt_id,
        level=level,
        body=body_value,
        revealed_at=revealed_at or timestamp or _now(),
        dedupe_key=key,
        request_fingerprint=fingerprint,
        created_at=timestamp or _now(),
    )
    return _hint_dict(find_hint_by_dedupe_key(conn, key))


def hints_for_prompt_in_tx(
    conn: sqlite3.Connection, session_id: str, prompt_id: str | None
) -> list[dict[str, Any]]:
    """Hints already recorded for this prompt *before* the answer is submitted."""
    return [
        _hint_dict(row)
        for row in list_hints(conn, session_id)
        if row["prompt_id"] == prompt_id
    ]


def record_response_in_tx(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    body: str,
    prompt_id: str | None = None,
    self_assessment: str | None = None,
    source_type: str = "user_report",
    hint_used: bool = False,
    occurred_at: str | None = None,
    observation_id: str | None = None,
    dedupe_key: str | None = None,
    response_id: str | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Record an answer inside the caller's transaction."""
    body_value = _require_text(body, code="INVALID_RESPONSE", message="回答内容不能为空。")
    source_value = _require_member(
        source_type,
        RESPONSE_SOURCE_TYPES,
        code="INVALID_SOURCE_TYPE",
        message="不支持的来源类型。",
    )
    assessment = None
    if self_assessment is not None:
        assessment = _require_member(
            self_assessment,
            SELF_ASSESSMENTS,
            code="INVALID_SELF_ASSESSMENT",
            message="不支持的自评档位。",
        )
    key = dedupe_key or f"response-{uuid.uuid4().hex}"
    fingerprint = _fingerprint(
        {
            "sessionId": session_id,
            "promptId": prompt_id,
            "body": body_value,
            "selfAssessment": assessment,
            "sourceType": source_value,
            "hintUsed": bool(hint_used),
            "occurredAt": occurred_at,
            "observationId": observation_id,
        }
    )
    row = _require_session(conn, session_id)
    if row["state"] != "active":
        raise ReviewSessionError(
            "INVALID_SESSION_TRANSITION",
            "只有进行中的复习会话可以记录回答。",
            409,
        )
    _require_prompt_in_session(conn, session_id, prompt_id)
    if assessment is not None and source_value != "user_report":
        raise ReviewSessionError(
            "INVALID_SELF_ASSESSMENT_SOURCE",
            "自评只能使用用户自报来源。",
        )
    if observation_id is not None and get_observation(conn, observation_id) is None:
        raise ReviewSessionError("RESOURCE_NOT_FOUND", "观察记录不存在。", 404)
    insert_response(
        conn,
        id=response_id or f"review-response-{uuid.uuid4().hex}",
        session_id=session_id,
        prompt_id=prompt_id,
        body=body_value,
        self_assessment=assessment,
        source_type=source_value,
        hint_used=1 if hint_used else 0,
        occurred_at=occurred_at or timestamp or _now(),
        observation_id=observation_id,
        dedupe_key=key,
        request_fingerprint=fingerprint,
        created_at=timestamp or _now(),
    )
    return _response_dict(find_response_by_dedupe_key(conn, key))


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


def create_session(
    *,
    scope_kind: str,
    scope: Mapping[str, Any],
    db_path: Path | str,
    activity_id: str | None = None,
    title: str | None = None,
    idempotency_key: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Create a ``prepared`` session bound to one validated scope."""
    normalized = validate_scope(scope_kind, scope)
    created_at = _now()
    identifier = session_id or f"review-session-{uuid.uuid4().hex}"
    key = None if idempotency_key is None else _require_text(
        idempotency_key,
        code="INVALID_IDEMPOTENCY_KEY",
        message="幂等标识不能为空。",
    )
    fingerprint = None if key is None else _fingerprint(
        {
            "scopeKind": scope_kind,
            "scope": normalized,
            "activityId": activity_id,
            "title": title,
        }
    )

    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if key is not None:
            prior = find_session_by_idempotency_key(conn, key)
            if prior is not None:
                if prior["request_fingerprint"] != fingerprint:
                    raise ReviewSessionError(
                        "IDEMPOTENCY_CONFLICT",
                        "同一幂等标识不能创建不同的复习会话。",
                        409,
                    )
                payload = _session_dict(conn, prior, include_records=True)
                conn.rollback()
                return {"status": ALREADY_APPLIED, "session": payload}
        payload = create_session_in_tx(
            conn,
            scope_kind=scope_kind,
            scope=normalized,
            activity_id=activity_id,
            title=title,
            session_id=identifier,
            timestamp=created_at,
            idempotency_key=key,
            request_fingerprint=fingerprint,
        )
        conn.commit()
    return {"status": APPLIED, "session": payload}

def get_session(
    session_id: str, *, db_path: Path | str, include_records: bool = True
) -> dict[str, Any]:
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        row = _get_session_row(conn, session_id)
        if row is None:
            raise ReviewSessionError("RESOURCE_NOT_FOUND", "复习会话不存在。", 404)
        return _session_dict(conn, row, include_records=include_records)


def list_sessions(
    *,
    db_path: Path | str,
    scope_kind: str | None = None,
    states: Sequence[str] | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List the newest sessions, optionally narrowed by scope and state.

    ``states`` is a *selection*, not a post-filter: the storage query applies it
    before the window, so an older ``prepared`` session is not hidden behind
    newer ``completed`` ones. Omitting ``states`` keeps the legacy listing - all
    states, same order, same window - so existing callers are unaffected.
    """
    if scope_kind is not None and scope_kind not in SCOPE_KINDS:
        raise ReviewSessionError("INVALID_REVIEW_SCOPE", "不支持的复习范围类型。")
    selected = _normalize_states(states)
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        return [
            _session_dict(conn, row)
            for row in _list_sessions(
                conn,
                scope_kind=scope_kind,
                states=selected,
                limit=max(1, min(int(limit), 200)),
            )
        ]


def _normalize_states(states: Sequence[str] | None) -> tuple[str, ...] | None:
    """Validate an explicit state selection; ``None`` means "every state".

    An empty selection is refused instead of silently reading as "no filter":
    a caller that asked for a subset and got the whole table would believe its
    filter applied when it did not.
    """
    if states is None:
        return None
    requested = tuple(states)
    if not requested:
        raise ReviewSessionError(
            "INVALID_SESSION_STATE", "复习会话状态筛选不能为空。", 422
        )
    for state in requested:
        _require_member(
            state,
            SESSION_STATES,
            code="INVALID_SESSION_STATE",
            message="不支持的复习会话状态。",
        )
    return tuple(dict.fromkeys(requested))


def activate_session(
    session_id: str, *, db_path: Path | str, expected_revision: int
) -> dict[str, Any]:
    """``prepared`` → ``active``. Parsing the scope is not a transition."""
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        payload = activate_session_in_tx(
            conn, session_id, expected_revision=expected_revision
        )
        conn.commit()
    return payload

def close_session(
    session_id: str,
    *,
    db_path: Path | str,
    expected_revision: int,
    state: str = "completed",
) -> dict[str, Any]:
    """End the activity. ``completed`` is *not* verification or mastery."""
    target = _require_member(
        state,
        ("completed", "abandoned"),
        code="INVALID_SESSION_TRANSITION",
        message="不支持的会话结束状态。",
    )
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _require_session(conn, session_id)
        current = str(row["state"])
        allowed = {"active": ("completed", "abandoned"), "prepared": ("abandoned",)}
        if target not in allowed.get(current, ()):
            raise ReviewSessionError(
                "INVALID_SESSION_TRANSITION",
                f"不能从 {current} 变为 {target}。",
                409,
            )
        now = _now()
        updated = transition_session(
            conn,
            session_id=session_id,
            from_state=current,
            to_state=target,
            expected_revision=int(expected_revision),
            updated_at=now,
            started_at=None,
            ended_at=now,
        )
        if updated != 1:
            raise ReviewSessionError(
                "REVISION_CONFLICT", "复习会话状态已变化，请重新读取。", 409
            )
        payload = _session_dict(
            conn, _require_session(conn, session_id), include_records=True
        )
        conn.commit()
    return payload


# ---------------------------------------------------------------------------
# Prompts, hints and responses
# ---------------------------------------------------------------------------


def record_prompt(
    session_id: str,
    *,
    interaction: str,
    body: str,
    origin: str,
    db_path: Path | str,
    origin_ref: str | None = None,
    dedupe_key: str | None = None,
    prompt_id: str | None = None,
) -> dict[str, Any]:
    """Record what was asked. A hint is *not* part of this row."""
    interaction_value = _require_member(
        interaction,
        PROMPT_INTERACTIONS,
        code="INVALID_PROMPT",
        message="不支持的作答方式。",
    )
    origin_value = _require_member(
        origin, PROMPT_ORIGINS, code="INVALID_PROMPT", message="不支持的题目来源。"
    )
    body_value = _require_text(body, code="INVALID_PROMPT", message="题目内容不能为空。")
    key = dedupe_key or f"prompt-{uuid.uuid4().hex}"
    payload_fingerprint = _fingerprint(
        {
            "sessionId": session_id,
            "interaction": interaction_value,
            "body": body_value,
            "origin": origin_value,
            "originRef": origin_ref,
        }
    )

    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _require_session(conn, session_id)
        prior = find_prompt_by_dedupe_key(conn, key)
        if prior is not None:
            if prior["request_fingerprint"] != payload_fingerprint:
                raise ReviewSessionError(
                    "IDEMPOTENCY_CONFLICT", "同一记录标识不能写入不同的题目。", 409
                )
            conn.rollback()
            return {"status": ALREADY_APPLIED, "prompt": _prompt_dict(prior)}
        _require_editable(row, "新增题目")
        payload = record_prompt_in_tx(
            conn,
            session_id,
            interaction=interaction_value,
            body=body_value,
            origin=origin_value,
            origin_ref=origin_ref,
            dedupe_key=key,
            prompt_id=prompt_id,
        )
        conn.commit()
    return {"status": APPLIED, "prompt": payload}

def record_hint(
    session_id: str,
    *,
    body: str,
    db_path: Path | str,
    prompt_id: str | None = None,
    level: int | None = None,
    revealed_at: str | None = None,
    dedupe_key: str | None = None,
) -> dict[str, Any]:
    """Record a revealed hint as its own fact, tied to the session.

    A hint is an observation *condition*: it stays in the record even when the
    learner later answers correctly. Nothing updates or removes a hint row
    (append-only triggers), and the follow-up suggestion keeps reporting
    ``hint_was_used`` regardless of the later self-assessment.
    """
    body_value = _require_text(body, code="INVALID_HINT", message="提示内容不能为空。")
    if level is not None:
        if isinstance(level, bool) or not isinstance(level, int) or level < 1:
            raise ReviewSessionError("INVALID_HINT", "提示层级必须是正整数。")
    key = dedupe_key or f"hint-{uuid.uuid4().hex}"
    payload_fingerprint = _fingerprint(
        {
            "sessionId": session_id,
            "promptId": prompt_id,
            "level": level,
            "body": body_value,
            "revealedAt": revealed_at,
        }
    )

    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _require_session(conn, session_id)
        prior = find_hint_by_dedupe_key(conn, key)
        if prior is not None:
            if prior["request_fingerprint"] != payload_fingerprint:
                raise ReviewSessionError(
                    "IDEMPOTENCY_CONFLICT", "同一记录标识不能写入不同的提示。", 409
                )
            conn.rollback()
            return {"status": ALREADY_APPLIED, "hint": _hint_dict(prior)}
        _require_editable(row, "新增提示")
        _require_prompt_in_session(conn, session_id, prompt_id)
        payload = record_hint_in_tx(
            conn,
            session_id,
            body=body_value,
            prompt_id=prompt_id,
            level=level,
            revealed_at=revealed_at,
            dedupe_key=key,
        )
        conn.commit()
    return {"status": APPLIED, "hint": payload}

def record_response(
    session_id: str,
    *,
    body: str,
    db_path: Path | str,
    prompt_id: str | None = None,
    self_assessment: str | None = None,
    source_type: str = "user_report",
    hint_used: bool = False,
    occurred_at: str | None = None,
    observation_id: str | None = None,
    dedupe_key: str | None = None,
) -> dict[str, Any]:
    """Record what the learner actually wrote.

    Only an ``active`` session accepts responses: an answer written against a
    session that has not started (or has ended) is not evidence of anything.
    """
    body_value = _require_text(body, code="INVALID_RESPONSE", message="回答内容不能为空。")
    source_value = _require_member(
        source_type,
        RESPONSE_SOURCE_TYPES,
        code="INVALID_SOURCE_TYPE",
        message="不支持的来源类型。",
    )
    assessment = None
    if self_assessment is not None:
        assessment = _require_member(
            self_assessment,
            SELF_ASSESSMENTS,
            code="INVALID_SELF_ASSESSMENT",
            message="不支持的自评档位。",
        )
    key = dedupe_key or f"response-{uuid.uuid4().hex}"
    payload_fingerprint = _fingerprint(
        {
            "sessionId": session_id,
            "promptId": prompt_id,
            "body": body_value,
            "selfAssessment": assessment,
            "sourceType": source_value,
            "hintUsed": bool(hint_used),
            "occurredAt": occurred_at,
            "observationId": observation_id,
        }
    )

    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _require_session(conn, session_id)
        prior = find_response_by_dedupe_key(conn, key)
        if prior is not None:
            if prior["request_fingerprint"] != payload_fingerprint:
                raise ReviewSessionError(
                    "IDEMPOTENCY_CONFLICT", "同一记录标识不能写入不同的回答。", 409
                )
            conn.rollback()
            return {"status": ALREADY_APPLIED, "response": _response_dict(prior)}
        if row["state"] != "active":
            raise ReviewSessionError(
                "INVALID_SESSION_TRANSITION",
                "只有进行中的复习会话可以记录回答。",
                409,
            )
        _require_prompt_in_session(conn, session_id, prompt_id)
        # Old responses can be replayed without rewriting history, but new model
        # judgments belong in record_feedback rather than learner self-reports.
        if assessment is not None and source_value != "user_report":
            raise ReviewSessionError(
                "INVALID_SELF_ASSESSMENT_SOURCE",
                "自评只能使用用户自报来源。",
            )
        if observation_id is not None and get_observation(conn, observation_id) is None:
            raise ReviewSessionError("RESOURCE_NOT_FOUND", "观察记录不存在。", 404)
        payload = record_response_in_tx(
            conn,
            session_id,
            body=body_value,
            prompt_id=prompt_id,
            self_assessment=assessment,
            source_type=source_value,
            hint_used=hint_used,
            occurred_at=occurred_at,
            observation_id=observation_id,
            dedupe_key=key,
        )
        conn.commit()
    return {"status": APPLIED, "response": payload}

def record_feedback(
    response_id: str,
    *,
    body: str,
    db_path: Path | str,
    session_id: str | None = None,
    source_type: str = "model_inference",
    verdict: str | None = None,
    model_ref: str | None = None,
    produced_at: str | None = None,
    dedupe_key: str | None = None,
) -> dict[str, Any]:
    """Attach attributed feedback to one response, as its own fact.

    A newly recorded self-assessment stays on ``response.selfAssessment`` and
    ``record_response`` requires its source to be ``user_report``. Historical
    rows retain their stored source. A model (or explicit user) judgement is
    stored here with its own ``sourceType`` and an optional ``verdict``.
    Keeping them apart is what lets the UI show "我的自评" and
    "自动判定（模型）" as two statements instead of one blended score.

    Feedback may arrive after the session ended (a model reply can be slower
    than the activity); the row is still attributed to the response that
    existed when it was produced. It never writes ``weakness_items`` /
    ``review_tasks`` and never asserts mastery.
    """
    body_value = _require_text(body, code="INVALID_FEEDBACK", message="反馈内容不能为空。")
    source_value = _require_member(
        source_type,
        FEEDBACK_SOURCE_TYPES,
        code="INVALID_FEEDBACK_SOURCE",
        message="不支持的反馈来源。",
    )
    verdict_value = None
    if verdict is not None:
        verdict_value = _require_member(
            verdict,
            FEEDBACK_VERDICTS,
            code="INVALID_FEEDBACK_VERDICT",
            message="不支持的反馈结论。",
        )
    model = None if model_ref is None else _require_text(
        model_ref, code="INVALID_FEEDBACK", message="模型标识不能为空。"
    )
    key = dedupe_key or f"feedback-{uuid.uuid4().hex}"
    payload_fingerprint = _fingerprint(
        {
            "responseId": response_id,
            "sourceType": source_value,
            "verdict": verdict_value,
            "body": body_value,
            "modelRef": model,
            "producedAt": produced_at,
        }
    )

    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        response = get_response(conn, response_id)
        if response is None:
            raise ReviewSessionError("RESOURCE_NOT_FOUND", "回答不存在。", 404)
        if session_id is not None and str(response["session_id"]) != session_id:
            # A feedback call must not write into another review session.
            raise ReviewSessionError("RESOURCE_NOT_FOUND", "回答不属于该复习会话。", 404)
        _require_session(conn, str(response["session_id"]))
        prior = find_feedback_by_dedupe_key(conn, key)
        if prior is not None:
            if prior["request_fingerprint"] != payload_fingerprint:
                raise ReviewSessionError(
                    "IDEMPOTENCY_CONFLICT", "同一记录标识不能写入不同的反馈。", 409
                )
            payload = _feedback_dict(prior)
            conn.rollback()
            return {"status": ALREADY_APPLIED, "feedback": payload}
        insert_feedback(
            conn,
            id=f"review-feedback-{uuid.uuid4().hex}",
            response_id=response_id,
            source_type=source_value,
            verdict=verdict_value,
            body=body_value,
            model_ref=model,
            produced_at=produced_at or _now(),
            dedupe_key=key,
            request_fingerprint=payload_fingerprint,
            created_at=_now(),
        )
        payload = _feedback_dict(find_feedback_by_dedupe_key(conn, key))
        conn.commit()
    return {"status": APPLIED, "feedback": payload}


# ---------------------------------------------------------------------------
# Teaching segments
# ---------------------------------------------------------------------------


def open_teaching_segment(
    session_id: str,
    *,
    reason: str,
    db_path: Path | str,
    artifact_kind: str | None = None,
    artifact_id: str | None = None,
    draft_ref: str | None = None,
    dedupe_key: str | None = None,
) -> dict[str, Any]:
    """Open a teaching segment inside the same session/activity.

    ``draft_ref`` is the opaque key of the answer draft the learner must return
    to. Storing it here (not the draft text) is what keeps "review → teaching →
    review" on the same session, the same ``activity_id`` and the same draft.

    At most one segment is open per session: a second request returns the
    existing open segment instead of creating a parallel one, so a transport
    retry cannot fork the learner's place.
    """
    reason_value = _require_text(
        reason, code="INVALID_TEACHING_SEGMENT", message="转教学的原因不能为空。"
    )
    if (artifact_kind is None) != (artifact_id is None):
        raise ReviewSessionError(
            "INVALID_TEACHING_SEGMENT", "教学产物类型与标识必须同时提供。", 422
        )
    kind = None
    if artifact_kind is not None:
        kind = _require_member(
            artifact_kind,
            TEACHING_ARTIFACT_KINDS,
            code="INVALID_TEACHING_SEGMENT",
            message="不支持的教学产物类型。",
        )
    artifact = None if artifact_id is None else _require_text(
        artifact_id, code="INVALID_TEACHING_SEGMENT", message="教学产物标识不能为空。"
    )
    draft = None if draft_ref is None else _require_text(
        draft_ref, code="INVALID_TEACHING_SEGMENT", message="草稿引用不能为空。"
    )
    key = dedupe_key or f"teaching-{uuid.uuid4().hex}"
    payload_fingerprint = _fingerprint(
        {
            "sessionId": session_id,
            "reason": reason_value,
            "artifactKind": kind,
            "artifactId": artifact,
            "draftRef": draft,
        }
    )

    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        session = _require_session(conn, session_id)
        if session["state"] != "active":
            raise ReviewSessionError(
                "INVALID_SESSION_TRANSITION",
                "只有进行中的复习会话可以转入教学。",
                409,
            )
        prior = find_teaching_segment_by_dedupe_key(conn, key)
        if prior is not None:
            if prior["request_fingerprint"] != payload_fingerprint:
                raise ReviewSessionError(
                    "IDEMPOTENCY_CONFLICT", "同一记录标识不能写入不同的教学片段。", 409
                )
            payload = _teaching_segment_dict(prior)
            conn.rollback()
            return {"status": ALREADY_APPLIED, "segment": payload}
        open_row = find_open_teaching_segment(conn, session_id)
        if open_row is not None:
            payload = _teaching_segment_dict(open_row)
            conn.rollback()
            return {"status": "already_open", "segment": payload}
        now = _now()
        insert_teaching_segment(
            conn,
            id=f"review-teaching-{uuid.uuid4().hex}",
            session_id=session_id,
            reason=reason_value,
            state="open",
            artifact_kind=kind,
            artifact_id=artifact,
            draft_ref=draft,
            started_at=now,
            ended_at=None,
            dedupe_key=key,
            request_fingerprint=payload_fingerprint,
            created_at=now,
            updated_at=now,
        )
        payload = _teaching_segment_dict(find_teaching_segment_by_dedupe_key(conn, key))
        conn.commit()
    return {"status": APPLIED, "segment": payload}


def close_teaching_segment(
    segment_id: str, *, db_path: Path | str, ended_at: str | None = None
) -> dict[str, Any]:
    """Close a teaching segment and return to the *same* session.

    The response carries the session (same id, same activity, same records) and
    the segment's ``draftRef``, so the client restores its draft instead of
    starting a new review.
    """
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _get_teaching_segment_row(conn, segment_id)
        if row is None:
            raise ReviewSessionError("RESOURCE_NOT_FOUND", "教学片段不存在。", 404)
        session = _require_session(conn, str(row["session_id"]))
        if row["state"] == "closed":
            payload = _teaching_segment_dict(row)
            resumed = _session_dict(conn, session, include_records=True)
            conn.rollback()
            return {"status": "already_closed", "segment": payload, "session": resumed}
        now = _now()
        updated = _close_teaching_segment(
            conn, segment_id=segment_id, ended_at=ended_at or now, updated_at=now
        )
        if updated != 1:
            raise ReviewSessionError(
                "REVISION_CONFLICT", "教学片段状态已变化，请重新读取。", 409
            )
        payload = _teaching_segment_dict(_get_teaching_segment_row(conn, segment_id))
        resumed = _session_dict(
            conn, _require_session(conn, str(row["session_id"])), include_records=True
        )
        conn.commit()
    return {"status": APPLIED, "segment": payload, "session": resumed}


# ---------------------------------------------------------------------------
# Follow-up checks
# ---------------------------------------------------------------------------


def _suggestion(session: sqlite3.Row, conn: sqlite3.Connection, due_at: str | None) -> dict[str, Any]:
    prompts = list_prompts(conn, session["id"])
    hints = list_hints(conn, session["id"])
    responses = list_responses(conn, session["id"])
    segments = list_teaching_segments(conn, session["id"])
    answered_prompts = {row["prompt_id"] for row in responses if row["prompt_id"]}
    unanswered = [row["id"] for row in prompts if row["id"] not in answered_prompts]
    # Historical responses may contain inferred assessments. Only an actual
    # user report can contribute to self-reported reasons or evidence.
    assessments = [
        row["self_assessment"] for row in responses
        if row["self_assessment"] and row["source_type"] == "user_report"
    ]
    reasons: list[str] = []
    if due_at is None:
        reasons.append("no_explicit_due_date")
    else:
        reasons.append("explicit_due_at")
    if any(row["state"] == "closed" for row in segments):
        reasons.append("teaching_segment_closed")
    if unanswered:
        reasons.append("unanswered_prompt")
    if hints:
        reasons.append("hint_was_used")
    for value in ("unsure", "partial"):
        if value in assessments:
            reasons.append(f"self_reported_{value}")
            break
    if session["state"] != "completed":
        reasons.append(f"session_state_{session['state']}")
    evidence = {
        "promptCount": len(prompts),
        "unansweredPromptCount": len(unanswered),
        "hintCount": len(hints),
        "responseCount": len(responses),
        "teachingSegmentCount": len(segments),
        "selfAssessments": sorted(set(assessments)),
    }
    return {
        "sessionId": session["id"],
        "dueAt": due_at,
        "reasons": reasons,
        "evidence": evidence,
        "orderingBasis": "explicit_due_at_or_user_choice",
        # No interval is presented as科学最优 and no mastery rate is derived.
        "mastery": None,
        "capabilityConclusion": None,
    }


def suggest_next_check(
    session_id: str,
    *,
    db_path: Path | str,
    due_at: str | None = None,
) -> dict[str, Any]:
    """Explainable suggestion. Unknown date stays ``None``; nothing is scored."""
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        session = _require_session(conn, session_id)
        return _suggestion(session, conn, due_at)


def schedule_next_check(
    session_id: str,
    *,
    db_path: Path | str,
    due_at: str | None = None,
    dedupe_key: str | None = None,
) -> dict[str, Any]:
    """Persist one suggestion for a session (never a mastery judgement)."""
    key = dedupe_key or f"schedule-{uuid.uuid4().hex}"
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        session = _require_session(conn, session_id)
        suggestion = _suggestion(session, conn, due_at)
        prior = find_schedule_by_dedupe_key(conn, key)
        fingerprint = _fingerprint(
            {"sessionId": session_id, "dueAt": due_at, "reasons": suggestion["reasons"]}
        )
        if prior is not None:
            try:
                previous_evidence = json.loads(prior["evidence_json"])
            except (ValueError, TypeError):
                previous_evidence = None
            if prior["request_fingerprint"] != fingerprint:
                # Older suggestions could classify a model-inferred assessment
                # as a self-report. Preserve an exact retry only when removing
                # that erroneous reason is the sole change; keep the original
                # schedule and its frozen evidence untouched.
                previous_reasons = prior["reason"].split(",")
                current_reasons = suggestion["reasons"]
                removed = [reason for reason in previous_reasons if reason not in current_reasons]
                legacy_reason = removed[0] if len(removed) == 1 else None
                legacy_assessment = {
                    "self_reported_partial": "partial",
                    "self_reported_unsure": "unsure",
                }.get(legacy_reason)
                historical_responses = list_responses(conn, session_id)
                if isinstance(previous_evidence, dict) and legacy_assessment is not None:
                    previous_assessments = previous_evidence.get("selfAssessments")
                    if isinstance(previous_assessments, list):
                        previous_evidence["selfAssessments"] = [
                            value for value in previous_assessments if value != legacy_assessment
                        ]
                is_legacy_retry = (
                    legacy_assessment is not None
                    and previous_evidence == suggestion["evidence"]
                    and [reason for reason in previous_reasons if reason != legacy_reason] == current_reasons
                    and any(
                        row["self_assessment"] == legacy_assessment and row["source_type"] != "user_report"
                        for row in historical_responses
                    )
                    and prior["request_fingerprint"] == _fingerprint({
                        "sessionId": session_id, "dueAt": due_at, "reasons": previous_reasons,
                    })
                )
                if not is_legacy_retry:
                    raise ReviewSessionError(
                        "IDEMPOTENCY_CONFLICT", "同一记录标识不能写入不同的检查建议。", 409
                    )
            elif previous_evidence != suggestion["evidence"]:
                raise ReviewSessionError(
                    "IDEMPOTENCY_CONFLICT", "同一记录标识不能写入不同的检查建议。", 409
                )
            payload = _schedule_dict(prior)
            conn.rollback()
            return {"status": ALREADY_APPLIED, "schedule": payload, "suggestion": suggestion}
        now = _now()
        insert_schedule(
            conn,
            id=f"review-schedule-{uuid.uuid4().hex}",
            session_id=session_id,
            scope_kind=session["scope_kind"],
            scope_json=session["scope_json"],
            due_at=due_at,
            state="scheduled",
            reason=",".join(suggestion["reasons"]) or "no_explicit_due_date",
            evidence_json=json.dumps(suggestion["evidence"], ensure_ascii=False, sort_keys=True),
            revision=1,
            dedupe_key=key,
            request_fingerprint=fingerprint,
            created_at=now,
            updated_at=now,
        )
        payload = _schedule_dict(find_schedule_by_dedupe_key(conn, key))
        conn.commit()
    return {"status": APPLIED, "schedule": payload, "suggestion": suggestion}


def list_schedules(
    *,
    db_path: Path | str,
    session_id: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Explicit due dates first and ascending; unknown dates last, not worst."""
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        return [
            _schedule_dict(row)
            for row in _list_schedules(
                conn, session_id=session_id, limit=max(1, min(int(limit), 200))
            )
        ]


def defer_check(
    schedule_id: str,
    *,
    db_path: Path | str,
    expected_revision: int,
    due_at: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Manual "check again later". A null ``due_at`` stays null, not "worst"."""
    return update_schedule(
        schedule_id,
        db_path=db_path,
        state="deferred",
        expected_revision=expected_revision,
        due_at=due_at,
        reason=reason or "user_deferred",
    )


def ignore_check(
    schedule_id: str,
    *,
    db_path: Path | str,
    expected_revision: int,
    reason: str | None = None,
) -> dict[str, Any]:
    """Manual "do not suggest this again"; it says nothing about learning."""
    return update_schedule(
        schedule_id,
        db_path=db_path,
        state="ignored",
        expected_revision=expected_revision,
        reason=reason or "user_ignored",
    )


def update_schedule(
    schedule_id: str,
    *,
    db_path: Path | str,
    state: str,
    expected_revision: int,
    due_at: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Defer, ignore or mark a check reviewed - never "mastered"."""
    target = _require_member(
        state, SCHEDULE_STATES, code="INVALID_SCHEDULE_STATE", message="不支持的检查状态。"
    )
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = get_schedule(conn, schedule_id)
        if row is None:
            raise ReviewSessionError("RESOURCE_NOT_FOUND", "检查建议不存在。", 404)
        current = str(row["state"])
        if target != current and target not in SCHEDULE_TRANSITIONS[current]:
            raise ReviewSessionError(
                "INVALID_SCHEDULE_TRANSITION",
                f"不能从 {current} 变为 {target}。",
                409,
            )
        now = _now()
        updated = update_schedule_state(
            conn,
            schedule_id=schedule_id,
            state=target,
            due_at=due_at if due_at is not None else row["due_at"],
            reason=reason or str(row["reason"]),
            expected_revision=int(expected_revision),
            updated_at=now,
        )
        if updated != 1:
            raise ReviewSessionError(
                "REVISION_CONFLICT", "检查建议已变化，请重新读取。", 409
            )
        payload = _schedule_dict(get_schedule(conn, schedule_id))
        conn.commit()
    return payload


__all__ = [
    "ALREADY_APPLIED",
    "APPLIED",
    "SCOPE_FIELDS",
    "ReviewSessionError",
    "activate_session",
    "close_session",
    "close_teaching_segment",
    "create_session",
    "defer_check",
    "default_db_path",
    "get_session",
    "ignore_check",
    "list_schedules",
    "list_sessions",
    "open_teaching_segment",
    "record_feedback",
    "record_hint",
    "record_prompt",
    "record_response",
    "schedule_next_check",
    "suggest_next_check",
    "update_schedule",
    "validate_scope",
]
