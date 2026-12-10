"""Learning activities and observations (application layer).

Boundary (DESKTOP_V1_CONTRACTS §2, plan §5.3):

* an activity records *that something happened*, an observation records *one
  fact with a source*. Neither is a capability claim, a score, or "mastered";
* ``source_type`` is one of exactly four frozen values;
* a correction appends a row that ``supersedes`` the previous one; the old row
  is never updated (the storage triggers reject UPDATE/DELETE);
* every write is idempotent on ``dedupe_key``: same key + same request
  fingerprint returns the original row (``already_applied``), same key +
  different fingerprint raises ``IDEMPOTENCY_CONFLICT``;
* ``expected_revision`` is checked against the *server's* current revision
  before anything is written; a mismatch raises ``REVISION_CONFLICT`` and the
  caller keeps its draft;
* legacy attempts are never copied. ``list_legacy_observation_refs`` returns
  references to ``answer_attempts`` rows through the storage adapter.

All SQL lives in ``app/storage/activity_repository.py``; this module owns the
decisions (what is valid, what is a replay, what is a conflict) and the
transaction boundaries.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.storage import database as storage_database
from app.storage.activity_repository import (
    find_external_record_by_dedupe_key,
    find_observation_by_dedupe_key,
    get_document_current_revision,
    get_learning_unit_revision,
    insert_activity,
    insert_external_learning_record,
    insert_learning_observation,
    link_activity_goal,
    link_activity_resource,
    list_activity_goals,
    list_activity_resources,
    list_legacy_attempt_refs,
    update_activity_completion,
)
from app.storage.activity_repository import (
    get_activity as _get_activity_row,
)
from app.storage.activity_repository import (
    get_external_learning_record as _get_external_record_row,
)
from app.storage.activity_repository import (
    get_observation as _get_observation_row,
)
from app.storage.activity_repository import (
    list_activity_observations as _list_activity_observations,
)
from app.storage.database import (
    connection,
    get_readonly_connection,
    readonly_connection,
)
from app.storage.repositories import get_document

ACTIVITY_KINDS = frozenset({"reading", "practice", "review", "external", "teaching"})
ACTIVITY_START_STATUSES = frozenset({"planned", "active"})
SOURCE_TYPES = frozenset({"user_report", "app_observed", "imported_artifact", "model_inference"})
RESOURCE_KINDS = frozenset({"note", "document", "reading", "lesson", "openui", "practice", "review"})

APPLIED = "applied"
ALREADY_APPLIED = "already_applied"

#: Resource kinds whose current revision the server can verify today.
REVISION_VERIFIABLE_KINDS = frozenset({"document", "reading"})

#: Provenance fields of one external record (#118). These bounds are the same
#: numbers the column CHECKs in ``m0118_external_record_source_fields`` enforce:
#: the Service owns the rule, the column refuses a writer that bypasses it.
PLATFORM_MAX_LENGTH = 80
SOURCE_URL_MAX_LENGTH = 2048
SOURCE_URL_PREFIXES = ("http://", "https://")


class ActivityError(ValueError):
    """Domain error carrying a frozen contract code and an HTTP status."""

    def __init__(self, code: str, message: str, status: int = 422) -> None:
        self.code = code
        self.status = status
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class ObservationWrite:
    observation: dict[str, Any]
    status: str


@dataclass(frozen=True, slots=True)
class ExternalRecordWrite:
    activity: dict[str, Any]
    record: dict[str, Any]
    status: str


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def default_db_path() -> Path:
    """Resolve the active database path for callers that may not import storage.

    The API layer is forbidden from importing ``app.storage`` (architecture gate
    G10), so it asks the application layer instead. The attribute is read at
    call time so tests can monkeypatch the storage module.
    """
    return storage_database.get_default_database_path()


def _fingerprint(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_text(value: object, *, code: str, message: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ActivityError(code, message)
    return text


def _require_member(value: object, allowed: Iterable[str], *, code: str, message: str) -> str:
    text = _require_text(value, code=code, message=message)
    if text not in set(allowed):
        raise ActivityError(code, message)
    return text


def _normalize_resource(resource: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if resource is None:
        return None
    kind = _require_member(
        resource.get("kind"), RESOURCE_KINDS, code="INVALID_RESOURCE_REF", message="资源类型不受支持。"
    )
    resource_id = _require_text(
        resource.get("id"), code="INVALID_RESOURCE_REF", message="资源标识不能为空。"
    )
    revision = resource.get("revision", resource.get("contentRevisionId"))
    return {"kind": kind, "id": resource_id, "revision": None if revision is None else str(revision)}


def _current_revision(
    conn: sqlite3.Connection, resource: Mapping[str, Any]
) -> str | None:
    if resource["kind"] == "document":
        return get_document_current_revision(conn, resource["id"])
    return get_learning_unit_revision(conn, resource["id"])


def _require_expected_revision(
    conn: sqlite3.Connection,
    resource: Mapping[str, Any] | None,
    expected_revision: str | None,
) -> None:
    """Enforce ``expectedRevision`` from the server side.

    Only resources whose revision the server owns can be verified. Asking for a
    revision check on any other kind is refused instead of silently accepted.
    """
    if expected_revision is None:
        return
    if resource is None or resource["kind"] not in REVISION_VERIFIABLE_KINDS:
        raise ActivityError(
            "SOURCE_UNAVAILABLE",
            "该来源暂不支持版本校验。",
            409,
        )
    current = _current_revision(conn, resource)
    if current is None:
        raise ActivityError("RESOURCE_NOT_FOUND", "资源不存在。", 404)
    if current != str(expected_revision):
        raise ActivityError(
            "REVISION_CONFLICT",
            "资源已在别处更新，请保留本地草稿并重新读取。",
            409,
        )


def _optional_platform(value: object) -> str | None:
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


def _optional_source_url(value: object) -> str | None:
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
            "INVALID_EXTERNAL_RECORD", f"原始链接不能超过 {SOURCE_URL_MAX_LENGTH} 个字符。"
        )
    if not text.lower().startswith(SOURCE_URL_PREFIXES):
        raise ActivityError(
            "INVALID_EXTERNAL_RECORD", "原始链接必须以 http:// 或 https:// 开头。"
        )
    return text


def _activity_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "activityKind": row["activity_kind"],
        "title": row["title"],
        "status": row["status"],
        "startedAt": row["started_at"],
        "endedAt": row["ended_at"],
        "durationSeconds": row["duration_seconds"],
        "timezone": row["timezone"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "resources": [
            {
                "kind": link["resource_kind"],
                "id": link["resource_id"],
                "revision": link["resource_revision"],
            }
            for link in list_activity_resources(conn, row["id"])
        ],
        "goalIds": [link["goal_id"] for link in list_activity_goals(conn, row["id"])],
    }


def _observation_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "activityId": row["activity_id"],
        "resourceRef": {
            "kind": row["resource_kind"],
            "id": row["resource_id"],
            "revision": row["observed_revision"],
        },
        "sourceType": row["source_type"],
        "method": row["method"],
        "hintUsed": bool(row["hint_used"]),
        "occurredAt": row["occurred_at"],
        "observedRevision": row["observed_revision"],
        "body": row["body"],
        "details": json.loads(row["details_json"] or "{}"),
        "dedupeKey": row["dedupe_key"],
        "supersedesId": row["supersedes_id"],
        "createdAt": row["created_at"],
        # Observations are facts. They never update weakness/review state and
        # never assert that anything was mastered.
        "capabilityConclusion": None,
    }


def _external_record_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "activityId": row["activity_id"],
        "rawText": row["raw_text"],
        "parsed": json.loads(row["parsed_json"] or "{}"),
        "occurredOn": row["occurred_on"],
        "timezone": row["timezone"],
        "reportedAt": row["reported_at"],
        # Provenance (#118): NULL means "not recorded", never "unknown platform".
        "platform": row["platform"],
        "sourceUrl": row["source_url"],
        "sourceType": "user_report",
        "dedupeKey": row["dedupe_key"],
        "createdAt": row["created_at"],
        "verification": "not_verified",
    }


def _require_activity(conn: sqlite3.Connection, activity_id: str) -> sqlite3.Row:
    row = _get_activity_row(conn, activity_id)
    if row is None:
        raise ActivityError("RESOURCE_NOT_FOUND", "活动不存在。", 404)
    return row


# ---------------------------------------------------------------------------
# In-connection entry points (BA-3)
#
# The public write functions below keep owning connection + transaction and
# delegate to these; a caller that already owns one SQLite transaction (a study
# thread command) can reuse the *same* validation and write primitives so its
# observation, answer/weakness and schedule commit atomically.
# ---------------------------------------------------------------------------


def get_activity_in_tx(
    conn: sqlite3.Connection, activity_id: str
) -> dict[str, Any] | None:
    """Read one activity on the caller's connection (no transaction here)."""
    row = _get_activity_row(conn, activity_id)
    if row is None:
        return None
    return _activity_dict(conn, row)


def start_activity_in_connection(
    conn: sqlite3.Connection,
    *,
    activity_kind: str,
    title: str | None = None,
    status: str = "active",
    started_at: str | None = None,
    timezone: str | None = None,
    resources: Iterable[Mapping[str, Any]] = (),
    goal_ids: Iterable[str] = (),
    activity_id: str | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Validate and insert one activity on the caller's connection."""
    kind = _require_member(
        activity_kind, ACTIVITY_KINDS, code="INVALID_ACTIVITY_KIND", message="不支持的活动类型。"
    )
    lifecycle = _require_member(
        status, ACTIVITY_START_STATUSES, code="INVALID_ACTIVITY_STATUS", message="不支持的活动状态。"
    )
    normalized = [ref for ref in (_normalize_resource(resource) for resource in resources) if ref]
    resolved_timestamp = timestamp or _now()
    instant = started_at or resolved_timestamp
    identifier = activity_id or f"activity-{uuid.uuid4().hex}"
    if _get_activity_row(conn, identifier) is not None:
        raise ActivityError("IDEMPOTENCY_CONFLICT", "活动标识已存在。", 409)
    insert_activity(
        conn,
        id=identifier,
        activity_kind=kind,
        title=None if title is None or not str(title).strip() else str(title).strip(),
        status=lifecycle,
        started_at=instant,
        ended_at=None,
        duration_seconds=None,
        timezone=timezone,
        created_at=resolved_timestamp,
        updated_at=resolved_timestamp,
    )
    for resource in normalized:
        link_activity_resource(
            conn,
            activity_id=identifier,
            resource_kind=resource["kind"],
            resource_id=resource["id"],
            resource_revision=resource["revision"],
            created_at=resolved_timestamp,
        )
    for goal_id in goal_ids:
        goal = _require_text(goal_id, code="INVALID_GOAL_REF", message="目标标识不能为空。")
        try:
            link_activity_goal(
                conn, activity_id=identifier, goal_id=goal, created_at=resolved_timestamp
            )
        except sqlite3.IntegrityError as exc:
            raise ActivityError("RESOURCE_NOT_FOUND", "目标不存在。", 404) from exc
    return _activity_dict(conn, _get_activity_row(conn, identifier))


def record_observation_in_connection(
    conn: sqlite3.Connection,
    *,
    activity_id: str,
    resource: Mapping[str, Any],
    source_type: str,
    method: str,
    dedupe_key: str,
    occurred_at: str | None = None,
    observed_revision: str | None = None,
    hint_used: bool = False,
    body: str = "",
    details: Mapping[str, Any] | None = None,
    supersedes_id: str | None = None,
    expected_revision: str | None = None,
    observation_id: str | None = None,
    timestamp: str | None = None,
) -> ObservationWrite:
    """Validate and append one observation on the caller's connection.

    Replays on ``dedupe_key`` return the original row; the caller's transaction
    is never begun, committed or rolled back here.
    """
    key = _require_text(dedupe_key, code="INVALID_DEDUPE_KEY", message="去重键不能为空。")
    source = _require_member(
        source_type, SOURCE_TYPES, code="INVALID_SOURCE_TYPE", message="不支持的观察来源。"
    )
    how = _require_text(method, code="INVALID_OBSERVATION_METHOD", message="观察方法不能为空。")
    normalized = _normalize_resource(resource)
    if normalized is None:
        raise ActivityError("INVALID_RESOURCE_REF", "观察必须引用一个资源。")
    detail_payload = dict(details or {})
    fingerprint = _fingerprint(
        {
            "activityId": activity_id,
            "resource": normalized,
            "sourceType": source,
            "method": how,
            "occurredAt": occurred_at,
            "observedRevision": observed_revision,
            "hintUsed": bool(hint_used),
            "body": body,
            "details": detail_payload,
            "supersedesId": supersedes_id,
            "expectedRevision": expected_revision,
        }
    )
    resolved_timestamp = timestamp or _now()
    prior = find_observation_by_dedupe_key(conn, key)
    if prior is not None:
        if prior["request_fingerprint"] != fingerprint:
            raise ActivityError(
                "IDEMPOTENCY_CONFLICT", "同一去重键不能提交不同的观察内容。", 409
            )
        return ObservationWrite(_observation_dict(prior), ALREADY_APPLIED)

    _require_activity(conn, activity_id)
    _require_expected_revision(conn, normalized, expected_revision)
    if supersedes_id is not None:
        previous = _get_observation_row(conn, str(supersedes_id))
        if previous is None:
            raise ActivityError("RESOURCE_NOT_FOUND", "被修正的观察不存在。", 404)

    link_activity_resource(
        conn,
        activity_id=activity_id,
        resource_kind=normalized["kind"],
        resource_id=normalized["id"],
        resource_revision=observed_revision or normalized["revision"],
        created_at=resolved_timestamp,
    )
    identifier = observation_id or f"observation-{uuid.uuid4().hex}"
    try:
        insert_learning_observation(
            conn,
            id=identifier,
            activity_id=activity_id,
            resource_kind=normalized["kind"],
            resource_id=normalized["id"],
            source_type=source,
            method=how,
            hint_used=bool(hint_used),
            occurred_at=occurred_at or resolved_timestamp,
            observed_revision=None if observed_revision is None else str(observed_revision),
            body=str(body or ""),
            details_json=json.dumps(detail_payload, ensure_ascii=False, sort_keys=True),
            dedupe_key=key,
            request_fingerprint=fingerprint,
            supersedes_id=None if supersedes_id is None else str(supersedes_id),
            created_at=resolved_timestamp,
        )
    except sqlite3.IntegrityError as exc:
        raise _translate_integrity_error(exc) from exc
    return ObservationWrite(
        _observation_dict(_get_observation_row(conn, identifier)), APPLIED
    )


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def start_activity(
    *,
    activity_kind: str,
    db_path: Path | str,
    title: str | None = None,
    status: str = "active",
    started_at: str | None = None,
    timezone: str | None = None,
    resources: Iterable[Mapping[str, Any]] = (),
    goal_ids: Iterable[str] = (),
    activity_id: str | None = None,
) -> dict[str, Any]:
    """Record that an activity happened. No capability claim is stored."""
    timestamp = _now()
    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            activity = start_activity_in_connection(
                conn,
                activity_kind=activity_kind,
                title=title,
                status=status,
                started_at=started_at,
                timezone=timezone,
                resources=resources,
                goal_ids=goal_ids,
                activity_id=activity_id,
                timestamp=timestamp,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return activity


def complete_activity(
    activity_id: str,
    *,
    db_path: Path | str,
    status: str = "completed",
    ended_at: str | None = None,
) -> dict[str, Any]:
    """Close an activity. Only ``active`` may be closed; nothing cascades."""
    lifecycle = _require_member(
        status, {"completed", "abandoned"}, code="INVALID_ACTIVITY_STATUS", message="不支持的活动状态。"
    )
    timestamp = _now()
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _require_activity(conn, activity_id)
        if row["status"] != "active":
            raise ActivityError(
                "REVISION_CONFLICT", "活动已结束，不能重复关闭。", 409
            )
        finished = ended_at or timestamp
        updated = update_activity_completion(
            conn,
            activity_id=activity_id,
            status=lifecycle,
            ended_at=finished,
            duration_seconds=None,
            updated_at=timestamp,
            expected_status="active",
        )
        if updated != 1:
            raise ActivityError("REVISION_CONFLICT", "活动状态已变化，请重新读取。", 409)
        result = _activity_dict(conn, _get_activity_row(conn, activity_id))
        conn.commit()
    return result


def record_observation(
    *,
    activity_id: str,
    resource: Mapping[str, Any],
    source_type: str,
    method: str,
    dedupe_key: str,
    db_path: Path | str,
    occurred_at: str | None = None,
    observed_revision: str | None = None,
    hint_used: bool = False,
    body: str = "",
    details: Mapping[str, Any] | None = None,
    supersedes_id: str | None = None,
    expected_revision: str | None = None,
    observation_id: str | None = None,
) -> ObservationWrite:
    """Append one observation; replays on ``dedupe_key`` return the original row."""
    timestamp = _now()
    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            write = record_observation_in_connection(
                conn,
                activity_id=activity_id,
                resource=resource,
                source_type=source_type,
                method=method,
                dedupe_key=dedupe_key,
                occurred_at=occurred_at,
                observed_revision=observed_revision,
                hint_used=hint_used,
                body=body,
                details=details,
                supersedes_id=supersedes_id,
                expected_revision=expected_revision,
                observation_id=observation_id,
                timestamp=timestamp,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return write


def record_external_learning(
    *,
    raw_text: str,
    dedupe_key: str,
    db_path: Path | str,
    parsed: Mapping[str, Any] | None = None,
    occurred_on: str | None = None,
    timezone: str | None = None,
    reported_at: str | None = None,
    resource: Mapping[str, Any] | None = None,
    activity_id: str | None = None,
    platform: str | None = None,
    source_url: str | None = None,
) -> ExternalRecordWrite:
    """Store a user-reported external learning record exactly once.

    The report keeps the learner's own words (``rawText``) next to the parsed
    numbers, is labelled ``user_report`` and is never presented as verified.
    ``platform`` and ``source_url`` (#118) are optional provenance for the same
    record: omitted or blank is stored as ``NULL``, and a stated value counts as
    content, so the same dedupe key with a different platform or link is refused
    as a conflict instead of silently replaying the old row.
    """
    trimmed_text = _require_text(
        raw_text, code="INVALID_EXTERNAL_RECORD", message="外部学习记录不能为空。"
    )
    key = _require_text(dedupe_key, code="INVALID_DEDUPE_KEY", message="去重键不能为空。")
    if occurred_on is not None:
        _validate_calendar_date(occurred_on)
    platform_label = _optional_platform(platform)
    source = _optional_source_url(source_url)
    normalized = _normalize_resource(resource)
    detail_payload = dict(parsed or {})
    fingerprint_payload = {
        "rawText": raw_text,
        "parsed": detail_payload,
        "occurredOn": occurred_on,
        "timezone": timezone,
        "resource": normalized,
        "activityId": activity_id,
        "reportedAt": reported_at,
    }
    # Only *stated* provenance enters the fingerprint. A request that never sent
    # these fields therefore hashes exactly like the payloads written before
    # 0118 existed, which keeps those records replayable under their old key
    # (``tests/test_activities_api.py::test_legacy_external_record_can_be_read_and_replayed``
    # pins one such fingerprint).
    if platform_label is not None:
        fingerprint_payload["platform"] = platform_label
    if source is not None:
        fingerprint_payload["sourceUrl"] = source
    fingerprint = _fingerprint({**fingerprint_payload, "rawTextPreserved": True})
    timestamp = _now()

    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        prior = find_external_record_by_dedupe_key(conn, key)
        if prior is not None:
            # Older records fingerprinted the trimmed input. Keep those replays
            # working while detecting whitespace changes on new records.
            prior_fingerprint = prior["request_fingerprint"]
            if prior_fingerprint != fingerprint and prior_fingerprint != _fingerprint(
                {**fingerprint_payload, "rawText": trimmed_text}
            ):
                raise ActivityError(
                    "IDEMPOTENCY_CONFLICT", "同一去重键不能提交不同的外部学习记录。", 409
                )
            activity = _activity_dict(conn, _require_activity(conn, prior["activity_id"]))
            replay = ExternalRecordWrite(activity, _external_record_dict(prior), ALREADY_APPLIED)
            conn.commit()
            return replay

        if activity_id is None:
            identifier = f"activity-{uuid.uuid4().hex}"
            insert_activity(
                conn,
                id=identifier,
                activity_kind="external",
                title=None,
                status="completed",
                started_at=reported_at or timestamp,
                ended_at=reported_at or timestamp,
                duration_seconds=None,
                timezone=timezone,
                created_at=timestamp,
                updated_at=timestamp,
            )
        else:
            identifier = activity_id
            _require_activity(conn, identifier)
        if normalized is not None:
            link_activity_resource(
                conn,
                activity_id=identifier,
                resource_kind=normalized["kind"],
                resource_id=normalized["id"],
                resource_revision=normalized["revision"],
                created_at=timestamp,
            )
        record_id = f"external-{uuid.uuid4().hex}"
        try:
            insert_external_learning_record(
                conn,
                id=record_id,
                activity_id=identifier,
                raw_text=raw_text,
                parsed_json=json.dumps(detail_payload, ensure_ascii=False, sort_keys=True),
                occurred_on=occurred_on,
                timezone=timezone,
                reported_at=reported_at or timestamp,
                dedupe_key=key,
                request_fingerprint=fingerprint,
                created_at=timestamp,
                platform=platform_label,
                source_url=source,
            )
        except sqlite3.IntegrityError as exc:
            raise _translate_integrity_error(exc) from exc
        row = _get_external_record_row(conn, record_id)
        activity = _activity_dict(conn, _require_activity(conn, identifier))
        record = _external_record_dict(row)
        conn.commit()
    return ExternalRecordWrite(activity, record, APPLIED)


def _validate_calendar_date(value: str) -> None:
    text = str(value)
    try:
        if len(text) != 10 or text[4] != "-" or text[7] != "-":
            raise ValueError("shape")
        datetime.fromisoformat(text)
    except ValueError as exc:
        raise ActivityError(
            "INVALID_EXTERNAL_RECORD", "日期必须是本地日历日 YYYY-MM-DD。", 422
        ) from exc


def _translate_integrity_error(exc: sqlite3.IntegrityError) -> ActivityError:
    message = str(exc)
    if "already superseded" in message:
        return ActivityError("REVISION_CONFLICT", "该观察已被修正过，不能重复修正。", 409)
    if "already used" in message or "already exists" in message:
        return ActivityError("IDEMPOTENCY_CONFLICT", "同一标识已存在。", 409)
    return ActivityError("INVALID_OBSERVATION_SUBMISSION", "观察内容不合法。", 422)


# ---------------------------------------------------------------------------
# Reads (read-only connections; never create, migrate or write the database)
# ---------------------------------------------------------------------------


def get_external_learning_record(record_id: str, *, db_path: Path | str) -> dict[str, Any]:
    with readonly_connection(db_path) as conn:
        row = _get_external_record_row(conn, record_id)
        if row is None:
            raise ActivityError("RESOURCE_NOT_FOUND", "外部学习记录不存在。", 404)
        return _external_record_dict(row)


def get_activity(activity_id: str, *, db_path: Path | str) -> dict[str, Any]:
    with closing(get_readonly_connection(db_path)) as conn:
        return _activity_dict(conn, _require_activity(conn, activity_id))


def list_observations(activity_id: str, *, db_path: Path | str) -> dict[str, Any]:
    with closing(get_readonly_connection(db_path)) as conn:
        _require_activity(conn, activity_id)
        return {
            "activityId": activity_id,
            "observations": [
                _observation_dict(row) for row in _list_activity_observations(conn, activity_id)
            ],
        }


def list_legacy_observation_refs(
    document_id: str, *, db_path: Path | str, limit: int = 100
) -> dict[str, Any]:
    """Read-only adapter: point at existing attempts instead of copying them."""
    if limit < 1 or limit > 500:
        raise ActivityError("INVALID_PAGE_LIMIT", "分页上限必须在 1..500 之间。", 422)
    with closing(get_readonly_connection(db_path)) as conn:
        if get_document(conn, document_id) is None:
            raise ActivityError("RESOURCE_NOT_FOUND", "资料不存在。", 404)
        return {
            "documentId": document_id,
            "refs": list_legacy_attempt_refs(conn, document_id=document_id, limit=limit),
            "copied": False,
        }
