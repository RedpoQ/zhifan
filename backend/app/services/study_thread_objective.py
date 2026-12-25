"""Seal an Objective inside one study thread and remember which version it is.

Two owners, one command, one transaction (#153):

* the sealed version, its grounding snapshot, its Questions, its Attempts and
  its Evidence belong to the learning-semantics layer; this module never writes
  them by hand, it calls ``goal_objective_service.insert_objective_version``;
* the pointer "this thread's Objective is that version" belongs to the study
  thread domain; it is written with ``study_thread_repository``'s row primitive.

Why one transaction instead of "seal, then bind": a learner who seals a goal and
loses the connection must not be left with a version nothing points at. The
version row and the thread's pointer are committed together, and the command
receipt is committed with them, so a retry with the same idempotency key replays
the committed answer instead of sealing a second version.

The friendly default this enables is narrow on purpose: the normal entry reopens
the version the learner last sealed *in this thread*. It is never "the newest
version overall", never a title match, and never a guess for a thread whose
Objective cannot be proven to belong to it. A version that is not bound stays
readable through its own URL, which is what old rows keep.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.services import goal_objective_service as objectives
from app.services.study_thread_common import (
    APPLIED,
    StudyThreadError,
    load_json,
    now_iso,
    require_id,
    require_thread,
    writable_thread_connection,
)
from app.services.study_thread_receipts import (
    fingerprint_payload,
    replay_receipt,
    require_key,
    store_receipt,
)
from app.services.study_thread_scope import source_status
from app.storage.study_thread_repository import bind_objective_version

COMMAND = "seal_thread_objective"

#: ``bundle.sourceState.status`` for a thread the workbench shows the Objective
#: section in. The command refuses anything else, so the wire contract and the
#: visible UI cannot disagree about which threads may seal a goal.
NO_MATERIAL_STATUS = "none"


def seal_objective_version(
    thread_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    action_text: str,
    content_text: str,
    criterion: Mapping[str, Any],
    condition: Mapping[str, Any] | None = None,
    construct_family: str = "retrieval_access",
) -> dict[str, Any]:
    """Seal one zero-material Objective version for this thread and bind it.

    The definition is validated by ``prepare_objective`` (and revalidated inside
    the write lock by ``insert_objective_version``), so an invalid criterion
    answers ``ValueError`` before anything is written; the API maps that to
    ``INVALID_OBJECTIVE``. A missing or deleted thread answers
    ``RESOURCE_NOT_FOUND`` and seals nothing.

    The thread must still be source-free at write time, decided by the same
    ``source_status`` the bundle projects: a thread bound to a Document range is
    the material journey, which this entry does not serve. That check runs inside
    the transaction and before the seal, so a refusal writes neither a version
    nor a receipt.
    """
    identifier = require_id(thread_id, what="学习线程标识")
    key = require_key(idempotency_key)
    candidate = objectives.prepare_objective(
        action_text=action_text,
        content_text=content_text,
        condition=None if condition is None else dict(condition),
        criterion=dict(criterion),
        construct_family=construct_family,
        # The thread-scoped entry is the free-exploration journey: a definition
        # with no material. A material selection is refused by the route instead
        # of being silently dropped here.
        sources=(),
    )
    fingerprint = fingerprint_payload(
        {
            "op": COMMAND,
            "threadId": identifier,
            "actionText": candidate.action_text,
            "contentText": candidate.content_text,
            "condition": candidate.condition_json,
            "criterion": candidate.criterion_json,
            "constructFamily": candidate.construct_family,
        }
    )
    timestamp = now_iso()
    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        if source_status(conn, load_json(thread["source_json"], None))[0] != NO_MATERIAL_STATUS:
            raise StudyThreadError(
                "THREAD_HAS_SOURCE",
                "这条线程绑定了资料来源，能力目标只在无来源线程里密封。",
                409,
            )
        sealed = objectives.insert_objective_version(conn, candidate)
        version_id = str(sealed["id"])
        if bind_objective_version(
            conn,
            thread_id=identifier,
            objective_version_id=version_id,
            updated_at=timestamp,
        ) != 1:
            # require_thread already proved the row exists; a zero here means it
            # was soft-deleted inside this transaction, which must not be
            # reported as a successful bind.
            raise StudyThreadError("RESOURCE_NOT_FOUND", "学习线程不存在。", 404)
        result = {
            "status": APPLIED,
            "objectiveVersion": objectives.read_objective_version_in_tx(conn, version_id),
        }
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=COMMAND,
            fingerprint=fingerprint,
            result=result,
            timestamp=timestamp,
        )
        conn.commit()
    return result
