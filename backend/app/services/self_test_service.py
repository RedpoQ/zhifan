"""Lightweight timed self-tests over existing practice Questions (Issue #872).

Owns only self-test session state; Question/Answer/judgment/Weakness/FSRS/Evidence
stay with existing owners. Pre-submit delivery hides answers/criteria; timer values
derive from persisted start/deadline; empty drafts are unanswered, skips use the
declared skip Attempt and never count wrong; submission is idempotent.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Mapping
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.models.answer_submission import AnswerIdempotencyConflict
from app.models.question_delivery import (
    LearnerTextContractError,
    learner_delivery,
    learner_delivery_stem,
)
from app.models.question_types import normalize_question_type
from app.services.answer_review_service import attempt_review_projection_in_connection
from app.services.answer_service import (
    is_locally_judgeable_question,
    submit_answer_in_connection,
)
from app.storage import (
    connection,
    database as storage_database,
    get_answer_attempt,
    get_document,
    get_question,
    get_readonly_connection,
    list_learning_units,
    list_questions,
)
from app.storage.history import (
    SupersededScopeError,
    is_current_unit,
    require_current_unit,
)
from app.storage.self_test_repository import (
    find_self_test_by_idempotency_key,
    get_self_test,
    get_self_test_item,
    insert_self_test,
    insert_self_test_item,
    list_self_test_items,
    mark_self_test_started,
    mark_self_test_submitted,
    set_self_test_item_attempt,
    update_self_test_item_draft,
)

SCOPE_KINDS = ("document", "learning_unit")
DEFAULT_DURATION_SECONDS = 300
MIN_DURATION_SECONDS, MAX_DURATION_SECONDS = 30, 7200
DEFAULT_MAX_ITEMS, MAX_ITEMS = 20, 50
SELF_TEST_PROVENANCE = "timed_self_test"
_RESULT_VALUES = ("correct", "partial", "wrong", "unknown")
_FINGERPRINT_FIELDS = (
    "type", "interaction_mode", "stem", "answer", "explanation", "options_json",
    "correct_answers_json", "distractors_json", "evaluation_json", "source_refs_json",
    "difficulty", "objective_version_id",
)


class SelfTestError(ValueError):
    """A refused self-test operation with the HTTP status the API maps."""

    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def default_db_path() -> Path:
    """Resolve the active database path for the API layer (gate G10)."""
    return storage_database.get_default_database_path()


def _resolve_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds")


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _fingerprint(payload: Any) -> str:
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _json_object(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _json_list(value: object) -> list[Any]:
    if not value:
        return []
    try:
        parsed = json.loads(str(value))
    except (json.JSONDecodeError, TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _source_refs(question: object) -> list[dict[str, Any]]:
    return [
        {key: ref.get(key) for key in ("page", "excerpt", "chunkId")}
        for ref in _json_list(question["source_refs_json"]) if isinstance(ref, dict)
    ]


def _question_fingerprint(question: object) -> str:
    return _fingerprint({field: question[field] for field in _FINGERPRINT_FIELDS})


def _require_text(value: object, *, code: str, message: str, status: int = 422) -> str:
    text = str(value or "").strip()
    if not text:
        raise SelfTestError(code, message, status)
    return text


def _normalize_duration(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SelfTestError("INVALID_SELF_TEST_REQUEST", "计时时长必须是整数秒。", 422)
    if value < MIN_DURATION_SECONDS or value > MAX_DURATION_SECONDS:
        raise SelfTestError(
            "INVALID_SELF_TEST_REQUEST",
            f"计时时长必须在 {MIN_DURATION_SECONDS}–{MAX_DURATION_SECONDS} 秒之间。",
            422,
        )
    return value


def _normalize_max_items(value: object) -> int:
    if value is None:
        return DEFAULT_MAX_ITEMS
    if isinstance(value, bool) or not isinstance(value, int):
        raise SelfTestError("INVALID_SELF_TEST_REQUEST", "题目数量上限须为整数。", 422)
    if value < 1 or value > MAX_ITEMS:
        raise SelfTestError(
            "INVALID_SELF_TEST_REQUEST", f"题目数量上限须在 1–{MAX_ITEMS} 之间。", 422,
        )
    return value


def _is_self_test_candidate(row: sqlite3.Row) -> bool:
    return row["objective_version_id"] is None and is_locally_judgeable_question(row)


def _candidate_questions(
    conn: sqlite3.Connection, scope_kind: str, scope_id: str
) -> list[sqlite3.Row]:
    units: list[sqlite3.Row] = []
    if scope_kind == "learning_unit":
        try:
            unit = require_current_unit(conn, scope_id)
        except SupersededScopeError as exc:
            raise SelfTestError("SELF_TEST_SCOPE_UNAVAILABLE", str(exc), 409) from exc
        if unit is None:
            raise SelfTestError("SELF_TEST_SCOPE_NOT_FOUND", "学习单元不存在。", 404)
        units = [unit]
    else:
        document = get_document(conn, scope_id)
        if document is None:
            raise SelfTestError("SELF_TEST_SCOPE_NOT_FOUND", "资料不存在。", 404)
        if str(document["status"]) != "ready":
            raise SelfTestError(
                "SELF_TEST_SCOPE_UNAVAILABLE",
                "资料还没有完成解析，不能开始自测。", 409,
            )
        units = [
            unit for unit in list_learning_units(conn, scope_id)
            if is_current_unit(conn, str(unit["id"]))
        ]

    candidates: list[sqlite3.Row] = []
    seen: set[str] = set()
    for unit in units:
        for row in list_questions(conn, str(unit["id"])):
            question_id = str(row["id"])
            if question_id in seen:
                continue
            if not _is_self_test_candidate(row):
                continue
            seen.add(question_id)
            candidates.append(row)
    if not candidates:
        raise SelfTestError(
            "SELF_TEST_NO_QUESTIONS",
            "这个范围里还没有可判定答案的题目；请先生成或保存题目。", 409,
        )
    return candidates


def _delivery_item(item: sqlite3.Row, question: sqlite3.Row) -> dict[str, Any]:
    try:
        interaction_mode, options = learner_delivery(question)
        stem = learner_delivery_stem(question)
    except LearnerTextContractError as exc:
        raise SelfTestError(
            "SELF_TEST_ITEM_UNAVAILABLE", "自测中的题目无法按学习者可读形式展示。", 409,
        ) from exc
    return {
        "id": str(item["id"]),
        "sequence": int(item["sequence"]),
        "questionId": str(item["question_id"]),
        "type": normalize_question_type(question["type"]),
        "interactionMode": interaction_mode,
        "stem": stem,
        "options": [
            {"key": str(option.get("key") or ""), "text": str(option.get("text") or "")}
            for option in options
        ],
        "difficulty": question["difficulty"],
        "draftAnswer": str(item["draft_answer"] or ""),
        "draftAnswerPayload": _json_object(item["draft_answer_payload_json"]),
        "markedDoubt": bool(item["marked_doubt"]),
        "skipped": bool(item["skipped"]),
    }


def _item_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    answered = sum(
        1 for item in items
        if not item["skipped"] and item["draftAnswer"].strip()
    )
    skipped = sum(1 for item in items if item["skipped"])
    return {
        "total": len(items),
        "answered": answered,
        "skipped": skipped,
        "unanswered": len(items) - answered - skipped,
        "markedDoubt": sum(1 for item in items if item["markedDoubt"]),
    }


def _feedback_item(
    conn: sqlite3.Connection, item: sqlite3.Row, question: sqlite3.Row
) -> dict[str, Any]:
    if item["skipped"]:
        status = "skipped"
    elif str(item["draft_answer"] or "").strip():
        status = "answered"
    else:
        status = "unanswered"
    attempt = (
        get_answer_attempt(conn, str(item["attempt_id"]))
        if item["attempt_id"] is not None else None
    )
    result = str(attempt["result"]) if attempt is not None else None
    missing_points = (
        _json_list(attempt["missing_points_json"]) if attempt is not None else []
    )
    evaluation = _json_object(attempt["evaluation_json"]) if attempt is not None else {}
    review = None
    if attempt is not None:
        review = attempt_review_projection_in_connection(
            conn, str(attempt["id"])
        ).get("latestReview")
    return {
        "itemId": str(item["id"]),
        "questionId": str(item["question_id"]),
        "sequence": int(item["sequence"]),
        "status": status,
        "result": result,
        "attemptId": str(attempt["id"]) if attempt is not None else None,
        "markedDoubt": bool(item["marked_doubt"]),
        "skipped": bool(item["skipped"]),
        "missingPoints": [str(point) for point in missing_points],
        "errorReason": (
            str(attempt["error_reason"] or "") if attempt is not None else ""
        ),
        "evaluation": {
            key: value for key, value in evaluation.items()
            if key in {"interactionMode", "matchRatio"}
        },
        "explanation": str(question["explanation"] or ""),
        "sourceRefs": _source_refs(question),
        "review": review,
    }


def _session_view(
    conn: sqlite3.Connection, row: sqlite3.Row, *, now: datetime
) -> dict[str, Any]:
    item_rows = list_self_test_items(conn, str(row["id"]))
    delivery_items: list[dict[str, Any]] = []
    question_rows: dict[str, sqlite3.Row] = {}
    for item in item_rows:
        question = get_question(conn, str(item["question_id"]))
        if question is None:
            raise SelfTestError(
                "SELF_TEST_ITEM_UNAVAILABLE", "自测题目缺失。", 409,
            )
        question_rows[str(item["id"])] = question
        delivery_items.append(_delivery_item(item, question))

    started_at = row["started_at"]
    deadline_at = row["deadline_at"]
    remaining: int | None = None
    expired = False
    if started_at is not None and deadline_at is not None:
        deadline = _parse_iso(str(deadline_at))
        remaining = max(0, int((deadline - now).total_seconds()))
        expired = now >= deadline

    view: dict[str, Any] = {
        "id": str(row["id"]),
        "scopeKind": str(row["scope_kind"]),
        "scopeId": str(row["scope_id"]),
        "title": row["title"],
        "status": str(row["status"]),
        "durationSeconds": int(row["duration_seconds"]),
        "startedAt": started_at,
        "deadlineAt": deadline_at,
        "serverNow": _iso(now),
        "remainingSeconds": remaining,
        "expired": expired,
        "revision": int(row["revision"]),
        "items": delivery_items,
        "counts": _item_counts(delivery_items),
    }
    if str(row["status"]) == "submitted":
        feedback_items: list[dict[str, Any]] = []
        counts = {
            "total": len(item_rows),
            "answered": 0,
            "skipped": 0,
            "unanswered": 0,
            "markedDoubt": 0,
            "correct": 0,
            "partial": 0,
            "wrong": 0,
            "unknown": 0,
        }
        for item in item_rows:
            question = question_rows[str(item["id"])]
            entry = _feedback_item(conn, item, question)
            feedback_items.append(entry)
            if entry["markedDoubt"]:
                counts["markedDoubt"] += 1
            if entry["status"] == "skipped":
                counts["skipped"] += 1
            elif entry["status"] == "unanswered":
                counts["unanswered"] += 1
            else:
                counts["answered"] += 1
                result = entry["result"]
                if result in _RESULT_VALUES:
                    counts[result] += 1
                else:
                    counts["unknown"] += 1
        view["feedback"] = {
            "submittedAt": row["submitted_at"],
            "counts": counts,
            "items": feedback_items,
            "schedulingAdvanced": False,
            "formalEvidenceWritten": False,
        }
    return view


def _submission_fingerprint(items: list[sqlite3.Row]) -> str:
    return _fingerprint([
        {
            "itemId": str(item["id"]),
            "questionId": str(item["question_id"]),
            "answer": str(item["draft_answer"] or ""),
            "answerPayload": _json_object(item["draft_answer_payload_json"]),
            "markedDoubt": bool(item["marked_doubt"]),
            "skipped": bool(item["skipped"]),
        }
        for item in items
    ])


def create_self_test(
    *,
    scope_kind: str,
    scope_id: str,
    db_path: Path | str,
    duration_seconds: int = DEFAULT_DURATION_SECONDS,
    max_items: int | None = None,
    title: str | None = None,
    idempotency_key: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Create a prepared self-test with a fixed Question/definition snapshot."""
    if scope_kind not in SCOPE_KINDS:
        raise SelfTestError(
            "INVALID_SELF_TEST_REQUEST", "自测范围只能是资料或学习单元。", 422,
        )
    normalized_scope_id = _require_text(
        scope_id, code="INVALID_SELF_TEST_REQUEST", message="自测范围标识不能为空。"
    )
    duration = _normalize_duration(duration_seconds)
    limit = _normalize_max_items(max_items)
    normalized_title = None
    if title is not None:
        normalized_title = _require_text(
            title, code="INVALID_SELF_TEST_REQUEST", message="自测标题不能为空。"
        )
    key = None
    if idempotency_key is not None:
        key = _require_text(
            idempotency_key,
            code="INVALID_IDEMPOTENCY_KEY",
            message="幂等标识不能为空。",
        )
    fingerprint = None if key is None else _fingerprint({
        "scopeKind": scope_kind,
        "scopeId": normalized_scope_id,
        "durationSeconds": duration,
        "maxItems": limit,
        "title": normalized_title,
    })
    resolved_now = _resolve_now(now)
    created_at = _iso(resolved_now)
    identifier = f"self-test-{uuid.uuid4().hex[:12]}"

    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            if key is not None:
                prior = find_self_test_by_idempotency_key(conn, key)
                if prior is not None:
                    if str(prior["request_fingerprint"]) != fingerprint:
                        raise SelfTestError(
                            "IDEMPOTENCY_CONFLICT",
                            "同一幂等标识不能创建不同范围或设置的定时自测。",
                            409,
                        )
                    view = _session_view(conn, prior, now=resolved_now)
                    view["replayed"] = True
                    conn.commit()
                    return view
            candidates = _candidate_questions(
                conn, scope_kind, normalized_scope_id
            )[:limit]
            insert_self_test(
                conn,
                id=identifier,
                scope_kind=scope_kind,
                scope_id=normalized_scope_id,
                title=normalized_title,
                duration_seconds=duration,
                idempotency_key=key,
                request_fingerprint=fingerprint,
                created_at=created_at,
                updated_at=created_at,
            )
            for sequence, question in enumerate(candidates, start=1):
                insert_self_test_item(
                    conn,
                    id=f"{identifier}-item-{sequence:02d}",
                    self_test_id=identifier,
                    sequence=sequence,
                    question_id=str(question["id"]),
                    question_fingerprint=_question_fingerprint(question),
                    created_at=created_at,
                    updated_at=created_at,
                )
            row = get_self_test(conn, identifier)
            if row is None:
                raise SelfTestError("SELF_TEST_NOT_FOUND", "自测创建后无法读回。", 409)
            view = _session_view(conn, row, now=resolved_now)
            view["replayed"] = False
            conn.commit()
            return view
        except Exception:
            conn.rollback()
            raise


def start_self_test(
    self_test_id: str, *, db_path: Path | str, now: datetime | None = None
) -> dict[str, Any]:
    """Start (or re-read) a self-test; an already-started timer is never reset."""
    resolved_now = _resolve_now(now)
    timestamp = _iso(resolved_now)
    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            row = get_self_test(conn, self_test_id)
            if row is None:
                raise SelfTestError("SELF_TEST_NOT_FOUND", "定时自测不存在。", 404)
            if str(row["status"]) == "prepared":
                deadline = resolved_now + timedelta(
                    seconds=int(row["duration_seconds"])
                )
                updated = mark_self_test_started(
                    conn,
                    self_test_id=self_test_id,
                    started_at=timestamp,
                    deadline_at=_iso(deadline),
                    updated_at=timestamp,
                )
                if updated != 1:
                    raise SelfTestError(
                        "SELF_TEST_STATE_CONFLICT", "自测状态已变化，请重新读取。", 409,
                    )
                row = get_self_test(conn, self_test_id)
                if row is None:
                    raise SelfTestError("SELF_TEST_NOT_FOUND", "定时自测不存在。", 404)
            view = _session_view(conn, row, now=resolved_now)
            conn.commit()
            return view
        except Exception:
            conn.rollback()
            raise


def read_self_test(
    self_test_id: str, *, db_path: Path | str, now: datetime | None = None
) -> dict[str, Any]:
    """Read-only projection; remaining time is derived from the persisted deadline."""
    resolved_now = _resolve_now(now)
    with closing(get_readonly_connection(Path(db_path))) as conn:
        conn.execute("BEGIN;")
        row = get_self_test(conn, self_test_id)
        if row is None:
            raise SelfTestError("SELF_TEST_NOT_FOUND", "定时自测不存在。", 404)
        return _session_view(conn, row, now=resolved_now)


def update_self_test_item(
    self_test_id: str,
    item_id: str,
    *,
    db_path: Path | str,
    answer: str | None = None,
    answer_payload: Mapping[str, Any] | None = None,
    marked_doubt: bool | None = None,
    skipped: bool | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Persist one draft answer / doubt mark / skip while the test is active."""
    if all(
        value is None for value in (answer, answer_payload, marked_doubt, skipped)
    ):
        raise SelfTestError(
            "INVALID_SELF_TEST_ITEM", "至少需要提供一个作答、标疑或跳过字段。", 422,
        )
    if answer is not None and not isinstance(answer, str):
        raise SelfTestError("INVALID_SELF_TEST_ITEM", "作答必须是文本。", 422)
    if answer_payload is not None and not isinstance(answer_payload, Mapping):
        raise SelfTestError("INVALID_SELF_TEST_ITEM", "作答附加数据必须是对象。", 422)
    resolved_now = _resolve_now(now)
    timestamp = _iso(resolved_now)
    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            row = get_self_test(conn, self_test_id)
            if row is None:
                raise SelfTestError("SELF_TEST_NOT_FOUND", "定时自测不存在。", 404)
            if str(row["status"]) == "prepared":
                raise SelfTestError(
                    "SELF_TEST_NOT_STARTED", "请先开始自测计时，再保存作答。", 409,
                )
            if str(row["status"]) == "submitted":
                raise SelfTestError(
                    "SELF_TEST_ITEM_LOCKED", "这次自测已经交卷，作答不能再修改。", 409,
                )
            deadline = _parse_iso(str(row["deadline_at"]))
            if resolved_now >= deadline:
                raise SelfTestError(
                    "SELF_TEST_EXPIRED", "时间已到，作答已冻结；可交卷。", 409,
                )
            item = get_self_test_item(conn, self_test_id, item_id)
            if item is None:
                raise SelfTestError("SELF_TEST_ITEM_NOT_FOUND", "自测题目不存在。", 404)

            new_answer = str(item["draft_answer"] or "")
            new_payload = _json_object(item["draft_answer_payload_json"])
            new_skipped = bool(item["skipped"])
            new_doubt = bool(item["marked_doubt"])

            if answer is not None:
                if skipped is True and answer.strip():
                    raise SelfTestError(
                        "INVALID_SELF_TEST_ITEM", "跳过时不能同时提交作答。", 422,
                    )
                new_answer = answer
                if answer.strip():
                    new_skipped = False
            if answer_payload is not None:
                if skipped is True and dict(answer_payload):
                    raise SelfTestError(
                        "INVALID_SELF_TEST_ITEM",
                        "跳过时不能同时提交作答附加数据。",
                        422,
                    )
                new_payload = dict(answer_payload)
                if new_payload:
                    new_skipped = False
            if skipped is True:
                if (answer is not None and answer.strip()) or (
                    answer_payload is not None and dict(answer_payload)
                ):
                    raise SelfTestError(
                        "INVALID_SELF_TEST_ITEM", "跳过时不能同时提交作答。", 422,
                    )
                new_skipped = True
                new_answer = ""
                new_payload = {}
            elif skipped is False:
                new_skipped = False
            if marked_doubt is not None:
                new_doubt = bool(marked_doubt)
            if new_skipped and (new_answer.strip() or new_payload):
                raise SelfTestError(
                    "INVALID_SELF_TEST_ITEM", "跳过与作答不能同时保存。", 422,
                )

            updated = update_self_test_item_draft(
                conn,
                self_test_id=self_test_id,
                item_id=item_id,
                draft_answer=new_answer,
                draft_answer_payload_json=json.dumps(
                    new_payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                marked_doubt=1 if new_doubt else 0,
                skipped=1 if new_skipped else 0,
                updated_at=timestamp,
            )
            if updated != 1:
                raise SelfTestError(
                    "SELF_TEST_STATE_CONFLICT", "自测题目状态已变化。", 409
                )
            view = _session_view(conn, row, now=resolved_now)
            conn.commit()
            return view
        except Exception:
            conn.rollback()
            raise


def submit_self_test(
    self_test_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Finalize the test: judge answered items through the Answer owner once."""
    key = None
    if idempotency_key is not None:
        key = _require_text(
            idempotency_key,
            code="INVALID_IDEMPOTENCY_KEY",
            message="幂等标识不能为空。",
        )
    resolved_now = _resolve_now(now)
    submitted_at = _iso(resolved_now)
    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            row = get_self_test(conn, self_test_id)
            if row is None:
                raise SelfTestError("SELF_TEST_NOT_FOUND", "定时自测不存在。", 404)
            if str(row["status"]) == "submitted":
                stored_key = str(row["submission_idempotency_key"] or "")
                if key is not None and stored_key == key:
                    view = _session_view(conn, row, now=resolved_now)
                    view["replayed"] = True
                    conn.commit()
                    return view
                raise SelfTestError(
                    "SELF_TEST_ALREADY_SUBMITTED",
                    "这次自测已经交卷；重放请使用第一次交卷的幂等标识。",
                    409,
                )
            if str(row["status"]) != "active":
                raise SelfTestError(
                    "SELF_TEST_NOT_STARTED", "自测还没有开始计时，不能交卷。", 409,
                )
            items = list_self_test_items(conn, self_test_id)
            for item in items:
                question = get_question(conn, str(item["question_id"]))
                if question is None or (
                    _question_fingerprint(question) != str(item["question_fingerprint"])
                ):
                    raise SelfTestError(
                        "SELF_TEST_QUESTION_CHANGED",
                        "自测题目或答案在创建后发生变化，不能按原快照判分。",
                        409,
                    )
            for item in items:
                item_id = str(item["id"])
                question_id = str(item["question_id"])
                draft = str(item["draft_answer"] or "")
                payload = _json_object(item["draft_answer_payload_json"])
                if item["skipped"]:
                    action = "skip"
                    user_answer = ""
                    answer_payload: dict[str, Any] = {}
                elif draft.strip():
                    action = "answer"
                    user_answer = draft
                    answer_payload = payload
                else:
                    continue
                try:
                    result = submit_answer_in_connection(
                        conn,
                        question_id,
                        user_answer,
                        answer_payload=answer_payload,
                        timestamp=submitted_at,
                        sync_weakness=False,
                        action=action,
                        provenance=SELF_TEST_PROVENANCE,
                        idempotency_key=f"self-test:{self_test_id}:{item_id}",
                    )
                except AnswerIdempotencyConflict as exc:
                    raise SelfTestError(
                        "SELF_TEST_IDEMPOTENCY_CONFLICT",
                        "自测题目已被另一个提交占用同一幂等键。",
                        409,
                    ) from exc
                except ValueError as exc:
                    raise SelfTestError(
                        "SELF_TEST_QUESTION_UNAVAILABLE",
                        f"自测题目当前不能作答：{exc}",
                        409,
                    ) from exc
                if result is None:
                    raise SelfTestError(
                        "SELF_TEST_QUESTION_UNAVAILABLE", "自测题目不存在。", 409,
                    )
                updated = set_self_test_item_attempt(
                    conn,
                    self_test_id=self_test_id,
                    item_id=item_id,
                    attempt_id=result.attempt_id,
                    updated_at=submitted_at,
                )
                if updated != 1:
                    raise SelfTestError(
                        "SELF_TEST_STATE_CONFLICT", "自测题目状态已变化。", 409,
                    )
            submission_key = key or f"submit-{uuid.uuid4().hex[:12]}"
            marked = mark_self_test_submitted(
                conn,
                self_test_id=self_test_id,
                submitted_at=submitted_at,
                submission_idempotency_key=submission_key,
                submission_fingerprint=_submission_fingerprint(items),
                updated_at=submitted_at,
            )
            if marked != 1:
                raise SelfTestError(
                    "SELF_TEST_STATE_CONFLICT", "自测状态已变化，请重新读取。", 409,
                )
            updated_row = get_self_test(conn, self_test_id)
            if updated_row is None:
                raise SelfTestError("SELF_TEST_NOT_FOUND", "定时自测不存在。", 404)
            view = _session_view(conn, updated_row, now=resolved_now)
            view["replayed"] = False
            conn.commit()
            return view
        except Exception:
            conn.rollback()
            raise

