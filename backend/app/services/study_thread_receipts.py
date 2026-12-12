"""Replay and store study-thread command receipts in the caller’s transaction.

This module also owns the receipt **key namespace**. A receipt used to be a pure
replay cache; three of the commands below write a row that is the only record of
committed business state (a practice pack version, the submit lock of one pack
item, a coach recommendation's acceptance). Those rows are guarded against
``DELETE`` by ``0574_study_thread_receipt_guards``, and their key prefixes are
reserved here so a client cannot take one.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from app.services.study_thread_common import (
    ALREADY_APPLIED,
    MAX_ID_LENGTH,
    StudyThreadError,
    require_text,
)
from app.storage.study_thread_repository import find_receipt, insert_receipt

COACH_RECOMMENDATION_COMMAND = "accept_coach_recommendation"

#: Key namespaces the services own. A receipt wearing one of these prefixes is
#: internal by construction: a practice pack version, a coach acceptance.
#: ``require_key`` keeps a client from choosing one, so a client key can never
#: collide with, or masquerade as, an internal receipt (#553 T12a).
PRACTICE_PACK_RECEIPT_PREFIX = "practice-pack:"
COACH_RECOMMENDATION_RECEIPT_PREFIX = "coach-recommendation:"
RESERVED_RECEIPT_PREFIXES = (
    PRACTICE_PACK_RECEIPT_PREFIX,
    COACH_RECOMMENDATION_RECEIPT_PREFIX,
)


def reserved_prefix_of(key: str) -> str | None:
    """The reserved namespace ``key`` sits in, or ``None`` for a client key."""
    for prefix in RESERVED_RECEIPT_PREFIXES:
        if key.startswith(prefix):
            return prefix
    return None


def fingerprint_payload(payload: Mapping[str, Any]) -> str:
    import hashlib

    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def require_key(value: object, *, internal: bool = False) -> str:
    """A client idempotency key, refused when it takes a reserved namespace.

    ``internal=True`` is for the one caller that legitimately commits under a
    reserved key: the coach acceptance, whose receipt key *is* its identity. It is
    a keyword on the challenge command, not on the API-facing wrapper, so a client
    cannot reach it.
    """
    key = require_text(
        value,
        code="INVALID_IDEMPOTENCY_KEY",
        message="幂等标识不能为空。",
        max_length=MAX_ID_LENGTH,
    )
    if internal:
        return key
    prefix = reserved_prefix_of(key)
    if prefix is not None:
        raise StudyThreadError(
            "INVALID_IDEMPOTENCY_KEY",
            f"幂等标识不能使用保留前缀 {prefix}，请改用请求自己的标识。",
            422,
        )
    return key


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
