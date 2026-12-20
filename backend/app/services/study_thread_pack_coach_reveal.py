"""Record a coach reveal as a non-mastery observation on a pack item."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.services import evidence_recovery_flag
from app.services.study_thread_common import (
    APPLIED,
    StudyThreadError,
    now_iso,
    require_id,
    require_thread,
    writable_thread_connection,
)
from app.services.study_thread_pack_submission import record_observation_in_tx
from app.services.study_thread_practice_pack import (
    find_pack_item,
    load_current_pack,
)
from app.services.study_thread_receipts import (
    fingerprint_payload,
    replay_receipt,
    require_key,
    store_receipt,
)

COACH_REVEAL_COMMAND = "record_practice_pack_coach_reveal"
COACH_REVEAL_TAG = "coach_revealed_needs_review"


def record_practice_pack_coach_reveal(
    thread_id: str,
    item_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
) -> dict[str, Any]:
    """Record a non-mastery observation when the learner asks for a reveal."""
    if not evidence_recovery_flag.is_enabled():
        raise StudyThreadError(
            "FEATURE_DISABLED",
            "该实验开关未开启。",
            404,
        )
    identifier = require_id(thread_id, what="学习线程标识")
    item_identifier = require_id(item_id, what="题包题目标识")
    key = require_key(idempotency_key)
    fingerprint = fingerprint_payload(
        {
            "op": COACH_REVEAL_COMMAND,
            "threadId": identifier,
            "itemId": item_identifier,
        }
    )
    timestamp = now_iso()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        _target, pack = load_current_pack(conn, thread)
        item = find_pack_item(pack, item_identifier)
        observation_id = record_observation_in_tx(
            conn,
            thread_id=identifier,
            item=item,
            selected_label="学习者请求教练直接讲解（未独立作答）",
            hint_used=True,
            idempotency_key=key,
            timestamp=timestamp,
            method="practice_pack_coach_reveal",
            extra_details={
                "tag": COACH_REVEAL_TAG,
                "assistance": "assisted",
                "answerExposure": "exposed",
                "independentMastery": False,
            },
        )
        result_payload: dict[str, Any] = {
            "status": APPLIED,
            "threadId": identifier,
            "itemId": item_identifier,
            "packId": str(pack.get("packId") or "") or None,
            "observationId": observation_id,
            "tag": COACH_REVEAL_TAG,
            "tagLabel": "教练已讲 · 需回看",
            "independentMastery": False,
        }
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=COACH_REVEAL_COMMAND,
            fingerprint=fingerprint,
            result=result_payload,
            timestamp=timestamp,
        )
        conn.commit()
    return result_payload
