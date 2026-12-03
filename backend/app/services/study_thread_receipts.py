"""Replay and store study-thread command receipts in the caller’s transaction."""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Mapping

from app.services.study_thread_common import (
    ALREADY_APPLIED,
    MAX_ID_LENGTH,
    StudyThreadError,
    require_text,
)
from app.storage.study_thread_repository import find_receipt, insert_receipt

COACH_RECOMMENDATION_COMMAND = "accept_coach_recommendation"


def fingerprint_payload(payload: Mapping[str, Any]) -> str:
    import hashlib

    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def require_key(value: object) -> str:
    return require_text(
        value,
        code="INVALID_IDEMPOTENCY_KEY",
        message="幂等标识不能为空。",
        max_length=MAX_ID_LENGTH,
    )


def replay_receipt(
    conn: sqlite3.Connection, key: str, fingerprint: str
) -> dict[str, Any] | None:
    row = find_receipt(conn, key)
    if row is None:
        return None
    if row["request_fingerprint"] != fingerprint:
        raise StudyThreadError(
            "IDEMPOTENCY_CONFLICT",
            "同一幂等键已被用于不同内容，请改用新的请求标识。",
            409,
            details={"threadId": row["thread_id"]},
        )
    result = json.loads(row["result_json"])
    result["status"] = ALREADY_APPLIED
    return result


def store_receipt(
    conn: sqlite3.Connection,
    *,
    key: str,
    thread_id: str,
    command: str,
    fingerprint: str,
    result: Mapping[str, Any],
    timestamp: str,
) -> None:
    insert_receipt(
        conn,
        idempotency_key=key,
        thread_id=thread_id,
        command=command,
        request_fingerprint=fingerprint,
        result_json=json.dumps(dict(result), ensure_ascii=False, sort_keys=True),
        created_at=timestamp,
    )
