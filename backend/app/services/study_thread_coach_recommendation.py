"""Accept one coach recommendation, and report every recommendation's status (#351).

Two rules live here, and they are the same rule read two ways:

* **the receipt decides**. An accepted recommendation is recognised by the
  committed command receipt keyed ``coach-recommendation:<recommendationId>``, not
  by a mutable status column. A practice recommendation's acceptance *is* the
  ``start_challenge`` command it created, so the challenge row and that receipt
  commit in one transaction — a crash between them cannot leave a challenge that
  no retry recognises. ``explain_step`` has no resource to create, so it commits
  its own receipt.
* **the receipt is checked before the version**. The first acceptance advances the
  thread revision, so a check that reads the version first would call the second
  click of the same button "expired". Order is: look for a receipt, then decide
  whether the request is stale.

Status is therefore a projection, computed at read time from what the thread owner
already committed: ``accepted`` (a receipt exists), ``expired`` (the thread moved
past the revision the recommendation was written at and nothing was accepted), or
``available``.

The third rule is the slot rule: one active challenge per thread, owned by
``study_thread_challenge.start_challenge``. This module never writes that slot; it
refuses with ``active_challenge_conflict`` and lets the owner keep its own state.

The fourth is that **accepting is not sending** (#390). An ``explain_step``
receipt only records that the learner took the route; the prompt it carries is
sent by a separate command (``app.services.agent.coach_explain_dispatch``), which
is why the transcript reports ``status`` and ``explainRunId`` separately: the
first is the receipt, the second is the run that actually went out.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from app.services import study_thread_challenge as challenge_service
from app.services import study_thread_challenge_projection as challenge_projection
from app.services.agent import coach_review
from app.services.study_thread_common import (
    ALREADY_APPLIED,
    APPLIED,
    StudyThreadError,
    load_json,
    readable_thread_connection,
    require_id,
    require_revision,
    require_thread,
    writable_thread_connection,
)
from app.services.study_thread_common import (
    now_iso as _now,
)
from app.services.study_thread_receipts import (
    COACH_RECOMMENDATION_COMMAND,
    COACH_RECOMMENDATION_RECEIPT_PREFIX,
    fingerprint_payload,
    replay_receipt,
    store_receipt,
)
from app.storage.agent_repository import find_message_ref
from app.storage.study_thread_repository import (
    find_receipt,
    latest_thread_command_receipt,
)
from app.storage.study_thread_repository import (
    get_thread as _get_thread_row,
)

#: Receipt key namespace. One recommendation has one acceptance, forever.
RECEIPT_PREFIX = COACH_RECOMMENDATION_RECEIPT_PREFIX
STATUS_AVAILABLE = "available"
STATUS_ACCEPTED = "accepted"
STATUS_EXPIRED = "expired"

REASON_RECOMMENDATION_NOT_FOUND = "recommendation_not_found"
REASON_RECOMMENDATION_EXPIRED = "recommendation_expired"
REASON_RECOMMENDATION_NOT_ACCEPTED = "recommendation_not_accepted"
REASON_RECOMMENDATION_NOT_EXPLAIN = "recommendation_not_explain"
REASON_THREAD_REVISION_STALE = "thread_revision_stale"
REASON_ACTIVE_CHALLENGE_CONFLICT = "active_challenge_conflict"


def receipt_key(recommendation_id: str) -> str:
    """The committed acceptance receipt of one recommendation."""

    return f"{RECEIPT_PREFIX}{recommendation_id}"


# ---------------------------------------------------------------------------
# Status projection (read only)
# ---------------------------------------------------------------------------


def attach_recommendations(
    messages: Iterable[Mapping[str, Any]], *, db_path: Path | str
) -> list[dict[str, Any]]:
    """Add ``recommendations`` to the messages that carry one.

    The message refs (owned by the Agent store) say *which* recommendations this
    reply published; the receipt and the thread revision (owned here) say what
    happened to each. Nothing is written: a read of the transcript never changes a
    recommendation's state.
    """

    decorated: list[dict[str, Any]] = [dict(message) for message in messages]
    pending: list[tuple[int, list[dict[str, Any]]]] = []
    for index, message in enumerate(decorated):
        fields = _message_recommendation_fields(message.get("refs"))
        if fields:
            pending.append((index, fields))
    if not pending:
        return decorated
    with readable_thread_connection(db_path) as conn:
        revisions: dict[str, int | None] = {}
        for index, fields in pending:
            conversation_id = str(decorated[index].get("conversationId") or "")
            for item in fields:
                thread_id = str(item["threadId"])
                if thread_id not in revisions:
                    thread = _get_thread_row(conn, thread_id)
                    revisions[thread_id] = (
                        None if thread is None else int(thread["revision"])
                    )
                recommendation_id = str(item["recommendationId"])
                item["status"] = _status_for(
                    conn,
                    recommendation_id=recommendation_id,
                    thread_id=thread_id,
                    accepted_revision=int(item["threadRevision"]),
                    current_revision=revisions[thread_id],
                )
                if item["kind"] == coach_review.KIND_EXPLAIN_STEP:
                    # Accepted and sent are two facts: the receipt says the learner
                    # took this route, the run ref says the prompt actually went out.
                    item["explainRunId"] = dispatched_explain_run(
                        conn,
                        conversation_id=conversation_id,
                        recommendation_id=recommendation_id,
                    )
            decorated[index]["recommendations"] = fields
    return decorated


def _message_recommendation_fields(refs: object) -> list[dict[str, Any]]:
    if not isinstance(refs, (list, tuple)):
        return []
    fields: list[dict[str, Any]] = []
    for ref in refs:
        projected = coach_review.recommendation_fields(ref)
        if projected is not None:
            fields.append(projected)
    return fields


def _status_for(
    conn: sqlite3.Connection,
    *,
    recommendation_id: str,
    thread_id: str,
    accepted_revision: int,
    current_revision: int | None,
) -> str:
    if _acceptance_receipt(conn, thread_id, receipt_key(recommendation_id)) is not None:
        return STATUS_ACCEPTED
    if current_revision is None or current_revision != accepted_revision:
        # A missing thread cannot accept anything, and a moved thread means the
        # task the recommendation was written about is no longer current.
        return STATUS_EXPIRED
    return STATUS_AVAILABLE


def _acceptance_receipt(
    conn: sqlite3.Connection, thread_id: str, key: str
) -> sqlite3.Row | None:
    row = find_receipt(conn, key)
    if row is None or row["thread_id"] != thread_id or row["command"] != COACH_RECOMMENDATION_COMMAND:
        return None
    return row


# ---------------------------------------------------------------------------
# Delivery (#390): accepting is not sending
# ---------------------------------------------------------------------------


def latest_accepted_explanation(conn: sqlite3.Connection, thread: sqlite3.Row) -> str | None:
    """One still-relevant, user-accepted explanation, not a pending dispatch."""
    row = latest_thread_command_receipt(conn, thread["id"], COACH_RECOMMENDATION_COMMAND)
    if row is None:
        return None
    key = row["idempotency_key"]
    if not key.startswith(RECEIPT_PREFIX):
        return None
    stored = load_json(row["result_json"], {}) or {}
    target = stored.get("target") or {}
    if stored.get("threadId") != thread["id"] or target.get("kind") != coach_review.KIND_EXPLAIN_STEP:
        return None
    try:
        ref = _find_recommendation(conn, thread, key[len(RECEIPT_PREFIX):])
    except StudyThreadError as exc:
        if exc.code != "RESOURCE_NOT_FOUND":
            raise
        return None
    if ref.get("threadRevision") != thread["revision"]:
        return None
    return str(target.get("prompt") or "").strip() or None


def dispatched_explain_run(
    conn: sqlite3.Connection, *, conversation_id: str, recommendation_id: str
) -> str | None:
    """The run id of the explain delivery persisted for this recommendation.

    The send fact is the user message the dispatch command wrote: it carries the
    ``coach_recommendation_explain_run`` ref and, next to it, the run command's own
    ``agent_run_input`` ref that names the run. Reading it is how a retry replays
    the first send instead of starting a second one.
    """

    if not conversation_id:
        return None
    message = find_message_ref(
        conn,
        conversation_id=conversation_id,
        ref_kind=coach_review.EXPLAIN_RUN_REF_KIND,
        key="recommendationId",
        value=recommendation_id,
    )
    if message is None:
        return None
    return coach_review.run_id_from_refs(load_json(message["refs_json"], []) or [])


def explain_delivery(
    thread_id: str, recommendation_id: str, *, db_path: Path | str
) -> dict[str, str]:
    """What an explain delivery must send, read from the committed acceptance.

    The prompt comes from the receipt the learner's acceptance committed — never
    from the request — so a client cannot make the run say something the accepted
    recommendation does not. Every refusal is a frozen ``reason``: the
    recommendation is not this thread's, it was never accepted, or it is a
    practice recommendation that belongs to the challenge slot instead.
    """

    identifier = require_id(thread_id, what="学习线程标识")
    recommendation = require_id(recommendation_id, what="建议标识")
    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, identifier)
        _find_recommendation(conn, thread, recommendation)
        receipt = _acceptance_receipt(conn, identifier, receipt_key(recommendation))
        conversation_id = thread["conversation_id"]
        stored = None if receipt is None else load_json(receipt["result_json"], None)
    if not isinstance(stored, Mapping):
        raise StudyThreadError(
            "REVISION_CONFLICT",
            "这条建议还没有被接受，请先接受这一步，再让它发送。",
            409,
            details={
                "reason": REASON_RECOMMENDATION_NOT_ACCEPTED,
                "recommendationId": recommendation,
            },
        )
    target = stored.get("target")
    if not isinstance(target, Mapping) or target.get("kind") != coach_review.KIND_EXPLAIN_STEP:
        raise StudyThreadError(
            "REVISION_CONFLICT",
            "这条建议的下一步是正式练习，请用接受打开它，而不是发送这一步解释。",
            409,
            details={
                "reason": REASON_RECOMMENDATION_NOT_EXPLAIN,
                "recommendationId": recommendation,
            },
        )
    prompt = str(target.get("prompt") or "").strip()
    if not prompt or conversation_id is None:
        raise StudyThreadError(
            "RESOURCE_NOT_FOUND",
            "这条建议的接受回执已不可读取，请刷新线程。",
            404,
            details={
                "reason": REASON_RECOMMENDATION_NOT_FOUND,
                "recommendationId": recommendation,
            },
        )
    return {
        "threadId": identifier,
        "recommendationId": recommendation,
        "conversationId": str(conversation_id),
        "prompt": prompt,
    }


# ---------------------------------------------------------------------------
# Acceptance
# ---------------------------------------------------------------------------


def accept_recommendation(
    thread_id: str,
    recommendation_id: str,
    *,
    expected_thread_revision: int,
    db_path: Path | str,
) -> dict[str, Any]:
    """Open the recommended next step exactly once, and replay it after that."""

    identifier = require_id(thread_id, what="学习线程标识")
    recommendation = require_id(recommendation_id, what="建议标识")
    expected = require_revision(
        expected_thread_revision, field="expectedThreadRevision"
    )
    key = receipt_key(recommendation)

    # One read-only look, then the writers are called with **no** read
    # transaction open: SQLite's default journal mode cannot commit a write while
    # another connection of this process holds a read snapshot, and the challenge
    # owner opens its own writer. Every fact read here is re-checked inside the
    # writer that acts on it, so this pass is a fast path, not the decision.
    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, identifier)
        ref = _find_recommendation(conn, thread, recommendation)
        replayed = _acceptance_receipt(conn, identifier, key)
        already = (
            None if replayed is None else _replayed(replayed, thread=thread)
        )
        kind = str(ref.get("recommendationKind") or "")
        recommended_revision = int(ref["threadRevision"])
        current_revision = int(thread["revision"])

    if already is not None:
        return already
    if expected != recommended_revision:
        # The client is quoting a version this recommendation never carried: the
        # thread it is looking at has moved on.
        raise _stale(current_revision)
    if current_revision != recommended_revision:
        raise _expired(
            "这条建议已经过期，请刷新线程后再处理当前作答。",
            recommendation=recommendation,
            extra={
                "recommendedRevision": recommended_revision,
                "currentRevision": current_revision,
            },
        )
    if kind == coach_review.KIND_PRACTICE_QUESTION:
        return _accept_practice(
            identifier,
            recommendation=recommendation,
            ref=ref,
            expected=recommended_revision,
            key=key,
            current_revision=current_revision,
            db_path=db_path,
        )
    return _accept_explain(
        identifier,
        recommendation=recommendation,
        ref=ref,
        key=key,
        current_revision=current_revision,
        db_path=db_path,
    )


def _stale(current_revision: int) -> StudyThreadError:
    return StudyThreadError(
        "REVISION_CONFLICT",
        "学习线程已在别处更新，请重新读取后再试。",
        409,
        details={
            "reason": REASON_THREAD_REVISION_STALE,
            "currentRevision": current_revision,
        },
    )


def _find_recommendation(
    conn: sqlite3.Connection, thread: sqlite3.Row, recommendation_id: str
) -> dict[str, Any]:
    """The recommendation this thread's own transcript published."""

    conversation_id = thread["conversation_id"]
    ref: Mapping[str, Any] | None = None
    if conversation_id is not None:
        message = find_message_ref(
            conn,
            conversation_id=str(conversation_id),
            ref_kind=coach_review.RECOMMENDATION_REF_KIND,
            key="recommendationId",
            value=recommendation_id,
        )
        if message is not None:
            for candidate in load_json(message["refs_json"], []) or ():
                if (
                    isinstance(candidate, Mapping)
                    and candidate.get("kind") == coach_review.RECOMMENDATION_REF_KIND
                    and candidate.get("recommendationId") == recommendation_id
                ):
                    ref = candidate
                    break
    if ref is None or str(ref.get("threadId") or "") != str(thread["id"]):
        raise StudyThreadError(
            "RESOURCE_NOT_FOUND",
            "这条建议不属于当前学习线程，或已经不可读取。",
            404,
            details={
                "reason": REASON_RECOMMENDATION_NOT_FOUND,
                "recommendationId": recommendation_id,
            },
        )
    return dict(ref)


def _accept_practice(
    thread_id: str,
    *,
    recommendation: str,
    ref: Mapping[str, Any],
    expected: int,
    key: str,
    current_revision: int,
    db_path: Path | str,
) -> dict[str, Any]:
    """Open the recommended question in the thread's single formal slot.

    The slot rule is *not* decided here. ``start_challenge`` owns it, and it
    decides it inside its own write transaction **after** replaying the receipt:
    two concurrent acceptances of the same recommendation therefore end as
    ``applied`` + ``already_applied``, never as ``active_challenge_conflict`` —
    the second one finds the first one's receipt before it looks at the slot.
    Passing ``allow_active_reuse=False`` is what tells the owner that an open
    challenge belonging to *another* command is a conflict, not an answer.
    """

    question_id = str(ref.get("practiceQuestionId") or "")
    listing = challenge_projection.list_practice_questions(thread_id, db_path=db_path)
    available = {
        str(item.get("questionId"))
        for item in listing.get("questions") or ()
        if item.get("judgeable") and str(item.get("stem") or "").strip()
    }
    if listing.get("sourceStatus") != "ready" or question_id not in available:
        raise _expired(
            "建议引用的题目已不可用或已不属于本线程的资料范围，请刷新线程。",
            recommendation=recommendation,
            extra={"practiceQuestionId": question_id},
        )
    try:
        # The command itself commits the challenge and its receipt together, under
        # this recommendation's key: the acceptance *is* that command.
        result = challenge_service.start_challenge(
            thread_id,
            db_path=db_path,
            idempotency_key=key,
            expected_thread_revision=expected,
            mode="manual",
            practice_question_id=question_id,
            allow_active_reuse=False,
            # The receipt key is this recommendation's acceptance identity.
            internal_receipt_key=True,
            clock=_now,
        )
    except StudyThreadError as exc:
        raise _map_owner_refusal(exc, recommendation=recommendation) from exc
    challenge = result["challenge"]
    # The owner committed the thread's new revision with the challenge; its own
    # result carries it, so no second read (and no second connection) is needed.
    revision = int((result.get("thread") or {}).get("revision") or current_revision)
    return {
        "status": (
            ALREADY_APPLIED if result.get("status") == ALREADY_APPLIED else APPLIED
        ),
        "threadId": thread_id,
        "threadRevision": revision,
        "target": {
            "kind": "challenge",
            "challengeId": str(challenge["id"]),
            "promptId": str(challenge["promptId"]),
        },
    }


def _map_owner_refusal(
    exc: StudyThreadError, *, recommendation: str
) -> StudyThreadError:
    """Translate the challenge owner's refusal into the frozen review vocabulary.

    The owner is authoritative about *why* it refused; the review contract only
    promises the client three reasons it can act on. A refusal that is about the
    thread having moved, or about the question no longer being bindable, is an
    expired recommendation; a conflict the owner raised deliberately keeps its own
    reason untouched.
    """

    reason = str(exc.details.get("reason") or "")
    if reason == REASON_ACTIVE_CHALLENGE_CONFLICT or reason == REASON_RECOMMENDATION_EXPIRED:
        return exc
    if exc.code == "REVISION_CONFLICT":
        return _expired(
            "这条建议已经过期，请刷新线程后再处理当前作答。",
            recommendation=recommendation,
            extra=dict(exc.details),
            code="REVISION_CONFLICT",
        )
    if exc.code in ("INVALID_CHALLENGE", "RESOURCE_NOT_FOUND"):
        return _expired(
            "建议引用的题目已不可用，请刷新线程。",
            recommendation=recommendation,
            extra=dict(exc.details),
        )
    return exc


def _expired(
    message: str,
    *,
    recommendation: str,
    extra: Mapping[str, Any] | None = None,
    code: str = "REVISION_CONFLICT",
) -> StudyThreadError:
    details: dict[str, Any] = {
        "reason": REASON_RECOMMENDATION_EXPIRED,
        "recommendationId": recommendation,
    }
    details.update(dict(extra or {}))
    return StudyThreadError(code, message, 409, details=details)


def _accept_explain(
    thread_id: str,
    *,
    recommendation: str,
    ref: Mapping[str, Any],
    key: str,
    current_revision: int,
    db_path: Path | str,
) -> dict[str, Any]:
    """Record that the learner took the "explain one step" route.

    Nothing is created and no message is sent: the result is the prompt the client
    puts into the coach panel's existing composer. The receipt exists so the
    button is idempotent and the recommendation stops being ``available``.
    """

    prompt = str(ref.get("explainPrompt") or "").strip()
    if not prompt:
        raise StudyThreadError(
            "REVISION_CONFLICT",
            "这条建议的内容已不可用，请刷新线程。",
            409,
            details={
                "reason": REASON_RECOMMENDATION_EXPIRED,
                "recommendationId": recommendation,
            },
        )
    target = {"kind": coach_review.KIND_EXPLAIN_STEP, "prompt": prompt}
    fingerprint = fingerprint_payload(
        {
            "op": COACH_RECOMMENDATION_COMMAND,
            "threadId": thread_id,
            "recommendationId": recommendation,
            "kind": coach_review.KIND_EXPLAIN_STEP,
            "threadRevision": int(ref["threadRevision"]),
        }
    )
    timestamp = _now()
    recommended_revision = int(ref["threadRevision"])
    status = APPLIED
    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            # A concurrent acceptance of this same recommendation won the lock.
            status = ALREADY_APPLIED
            target = dict(replayed["target"])
            current_revision = int(require_thread(conn, thread_id)["revision"])
        else:
            # The version is checked again *under the write lock*: the thread can
            # move between the read above and this transaction, and writing a
            # receipt against a stale revision would make an expired
            # recommendation look accepted.
            thread = require_thread(conn, thread_id)
            if int(thread["revision"]) != recommended_revision:
                raise _expired(
                    "这条建议已经过期，请刷新线程后再处理当前作答。",
                    recommendation=recommendation,
                    extra={
                        "recommendedRevision": recommended_revision,
                        "currentRevision": int(thread["revision"]),
                    },
                )
            store_receipt(
                conn,
                key=key,
                thread_id=thread_id,
                command=COACH_RECOMMENDATION_COMMAND,
                fingerprint=fingerprint,
                result={"threadId": thread_id, "target": target},
                timestamp=timestamp,
            )
            current_revision = int(thread["revision"])
        conn.commit()
    return {
        "status": status,
        "threadId": thread_id,
        "threadRevision": current_revision,
        "target": target,
    }


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _replayed(
    receipt: sqlite3.Row, *, thread: sqlite3.Row
) -> dict[str, Any]:
    """The committed acceptance, returned with the *current* thread revision."""

    result = load_json(receipt["result_json"], None)
    if not isinstance(result, Mapping):
        raise StudyThreadError(
            "RESOURCE_NOT_FOUND",
            "这条建议的接受回执不可读取，请刷新线程。",
            404,
            details={"reason": REASON_RECOMMENDATION_NOT_FOUND},
        )
    challenge = result.get("challenge")
    if isinstance(challenge, Mapping):
        target: dict[str, Any] = {
            "kind": "challenge",
            "challengeId": str(challenge["id"]),
            "promptId": str(challenge["promptId"]),
        }
    else:
        stored = result.get("target")
        if not isinstance(stored, Mapping):
            raise StudyThreadError(
                "RESOURCE_NOT_FOUND",
                "这条建议的接受回执不可读取，请刷新线程。",
                404,
                details={"reason": REASON_RECOMMENDATION_NOT_FOUND},
            )
        target = dict(stored)
    return {
        "status": ALREADY_APPLIED,
        "threadId": str(thread["id"]),
        "threadRevision": int(thread["revision"]),
        "target": target,
    }


__all__ = [
    "REASON_ACTIVE_CHALLENGE_CONFLICT",
    "REASON_RECOMMENDATION_EXPIRED",
    "REASON_RECOMMENDATION_NOT_ACCEPTED",
    "REASON_RECOMMENDATION_NOT_EXPLAIN",
    "REASON_RECOMMENDATION_NOT_FOUND",
    "REASON_THREAD_REVISION_STALE",
    "RECEIPT_PREFIX",
    "STATUS_ACCEPTED",
    "STATUS_AVAILABLE",
    "STATUS_EXPIRED",
    "accept_recommendation",
    "attach_recommendations",
    "dispatched_explain_run",
    "explain_delivery",
    "receipt_key",
]
