"""Persist a pack hint exposure as an idempotent non-mastery observation."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.services.study_thread_common import (
    APPLIED,
    now_iso,
    require_id,
    require_thread,
    writable_thread_connection,
)
from app.services.study_thread_pack_review_state import (
    HINT_EXPOSURE_METHOD,
    HINT_EXPOSURE_TAG,
)
from app.services.study_thread_pack_submission import record_observation_in_tx
from app.services.study_thread_practice_pack import load_current_pack
from app.services.study_thread_receipts import (
    fingerprint_payload,
    replay_receipt,
    require_key,
    store_receipt,
)

HINT_EXPOSURE_COMMAND = "record_practice_pack_hint_exposure"


def record_practice_pack_hint_exposure(
    thread_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
) -> dict[str, Any]:
    """Record one idempotent hint-exposure observation for the active pack."""
    identifier = require_id(thread_id, what="学习线程标识")
    key = require_key(idempotency_key)
    fingerprint = fingerprint_payload(
        {"op": HINT_EXPOSURE_COMMAND, "threadId": identifier}
    )
    timestamp = now_iso()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        _target, pack = load_current_pack(conn, thread)
        pack_id = str(pack.get("packId") or "") or None
        observation_id = record_observation_in_tx(
            conn,
            thread_id=identifier,
            item=None,
            pack_id=pack_id,
            selected_label="学习者查看了本组提示",
            hint_used=True,
            idempotency_key=key,
            timestamp=timestamp,
            method=HINT_EXPOSURE_METHOD,
            extra_details={
                "tag": HINT_EXPOSURE_TAG,
                "assistance": "hint",
                "answerExposure": "hint_shown",
                "independentMastery": False,
            },
        )
        result_payload: dict[str, Any] = {
            "status": APPLIED,
            "threadId": identifier,
            "packId": pack_id,
            "observationId": observation_id,
            "tag": HINT_EXPOSURE_TAG,
            "tagLabel": "已查看提示",
            "independentMastery": False,
        }
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=HINT_EXPOSURE_COMMAND,
            fingerprint=fingerprint,
            result=result_payload,
            timestamp=timestamp,
        )
        conn.commit()
    return result_payload
