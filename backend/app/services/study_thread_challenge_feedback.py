"""Optional model commentary on one saved challenge answer.

A commentary is a separate command from starting or submitting a challenge, and
it owns nothing the challenge row owns: it never rewrites the answer, the verdict
or the thread. It is deduped by response id, so one saved answer carries at most
one model commentary.

The commentary is this thread's answer, so its model call follows the thread's
conversation (#520): the thread id the command already holds is resolved to that
conversation here, rather than an API parameter restating an identity the caller
already gave. Which value the wire carries stays
``provider_headers.session_id_for``'s judgement.

Two requests can arrive together (a double click, a retried request that carries
no idempotency key, a second backend process). Waiting to see whether a row
already exists is not enough: both would pass the empty check and both would pay
for a generation. The check and the generation are therefore serialised per
response id, and the loser is told the commentary is being generated instead of
being handed a second generation or an unmapped server error.
"""
from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from app.services import os_file_lock, review_session_service
from app.services.review_session_service import ReviewSessionError
from app.services.study_thread_challenge_projection import get_challenge_submission
from app.services.study_thread_common import (
    ALREADY_APPLIED,
    StudyThreadError,
    readable_thread_connection,
    require_thread,
)

#: One lock file per answer, beside the database that owns the answer. The claim is
#: an exclusive OS lock on that file, so it excludes the other threads of this
#: process *and* the other processes reading the same database, and the kernel
#: drops it when the holder dies. Requests about *different* answers get different
#: files, so they never wait for or refuse each other; nothing here is a global
#: lock. A duplicate that still reaches the write is refused by the feedback row's
#: own unique ``dedupe_key`` and mapped to 409.
_CLAIM_DIRNAME = ".feedback-claims"


def _claim_path(db_path: Path | str, response_id: str) -> Path:
    """Where this answer's claim lives: derived from ``db_path``, never from config.

    The database path is resolved first: one database named by a relative path in
    one process and by an absolute path in another is still one database, and two
    claim files for it would let both processes generate. The response id is
    hashed into the file name: it is not guaranteed to be a short,
    filesystem-safe name, and the path must not grow with it.
    """
    database_path = Path(db_path).resolve()
    digest = hashlib.sha256(
        f"{database_path}\0{response_id}".encode("utf-8")
    ).hexdigest()
    return database_path.parent / _CLAIM_DIRNAME / f"{digest}.lock"


def _claim_feedback(
    db_path: Path | str, response_id: str
) -> os_file_lock.ExclusiveFileLock | None:
    """Take this answer's generation claim; ``None`` means someone else holds it.

    The lock file is not removed on release: any unlink would let a second caller
    create a fresh file and lock it while this holder still owns the unlinked
    inode. The file is never read, so leaving it costs one empty name per answer
    and nothing else.
    """
    try:
        return os_file_lock.ExclusiveFileLock.acquire(
            _claim_path(db_path, response_id)
        )
    except os_file_lock.FileLockBusy:
        return None


def _recorded_feedback(submission: Mapping[str, Any]) -> dict[str, Any] | None:
    """The model commentary already recorded for this answer, if any.

    The snapshot holds only *this* answer's commentary, so a stale feedback on
    another answer can never be returned as this one's.
    """
    for feedback in submission.get("feedbacks") or ():
        if feedback.get("sourceType") == "model_inference":
            return dict(feedback)
    return None


def _thread_conversation_id(thread_id: str, db_path: Path | str) -> str | None:
    """The conversation the thread belongs to, or ``None`` if it has none (#520).

    The commentary is *this thread's* answer, so its model call follows the
    thread's conversation -- the same id the DSH run path pins for that
    conversation -- and the caller already holds the thread id, so this module
    resolves it here instead of growing an API parameter that would only restate
    it. Read-only, and only an identity lookup: which value reaches the wire, and
    whether the endpoint carries one, stays ``provider_headers.session_id_for``.
    """
    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, thread_id)
        value = thread["conversation_id"]
    return str(value) if value else None


def model_comment(
    *,
    prompt_body: str,
    answer_text: str,
    hint_used: bool,
    conversation_id: str | None = None,
) -> tuple[str, str]:
    """One commentary generation, in the answer's own conversation (#520)."""
    try:
        from app.services import study_thread_coaching as coaching

        body, model_ref = coaching.comment_on_response(
            prompt_body=prompt_body,
            answer_text=answer_text,
            hint_used=hint_used,
            conversation_id=conversation_id,
        )
    except ImportError as exc:  # pragma: no cover - owned by another slice
        raise StudyThreadError(
            "MODEL_COMMENTARY_FAILED", "模型点评暂不可用，已保存的作答不受影响。", 503
        ) from exc
    except Exception as exc:  # noqa: BLE001 - map the owner's failure vocabulary
        from app.services.llm_client import LLMClientError
        from app.services.model_access import ModelUnavailable

        if isinstance(exc, ModelUnavailable):
            raise StudyThreadError(
                "MODEL_NOT_CONFIGURED",
                getattr(exc, "message", "还没有可用的模型。"),
                503,
                details={"reason": exc.reason, "settingsPath": exc.settings_path},
            ) from exc
        if isinstance(exc, LLMClientError):
            raise StudyThreadError(
                "MODEL_COMMENTARY_FAILED",
                "模型点评失败，已保存的作答不受影响。",
                503,
                details={"reason": type(exc).__name__},
            ) from exc
        raise StudyThreadError(
            "MODEL_COMMENTARY_FAILED", "模型点评失败，已保存的作答不受影响。", 503
        ) from exc
    if not isinstance(body, str) or not body.strip():
        raise StudyThreadError(
            "MODEL_COMMENTARY_FAILED", "模型没有返回可用点评，已保存的作答不受影响。", 503
        )
    if not isinstance(model_ref, str) or not model_ref.strip():
        raise StudyThreadError(
            "MODEL_COMMENTARY_FAILED", "模型点评缺少来源标识，已保存的作答不受影响。", 503
        )
    return body.strip(), model_ref.strip()


def record_challenge_feedback(
    thread_id: str,
    prompt_id: str,
    *,
    db_path: Path | str,
    comment: Callable[..., tuple[str, str]] = model_comment,
) -> dict[str, Any]:
    """Optional model commentary on one saved answer.

    Deduped by response id *before* the model call: a retry after a failed save,
    or a second click, returns the already recorded feedback instead of paying
    for another generation. The answer itself is never rewritten.

    The check and the generation are serialised per response id by an exclusive OS
    lock, so two requests that arrive together - in one process or in two - cannot
    both pass the empty check and both pay for a generation. The loser is told the
    commentary is being generated (409) and can re-read it. Both refusals keep the
    ``IDEMPOTENCY_CONFLICT`` code the owner of the feedback row already uses for
    "one commentary per answer", so nothing new enters the error vocabulary.

    The claim is released only after the generation and its write have finished.
    The lock file stays behind on purpose (``os_file_lock``): removing it would
    open the window where a second caller locks a fresh file while this holder
    still owns the unlinked one. A leftover file is harmless - the kernel dropped
    the lock with its holder, and the next caller locks the same file again.
    """
    submission = get_challenge_submission(thread_id, prompt_id, db_path=db_path)
    response_id = submission["responseId"]
    if response_id is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "这道题还没有已保存的作答。", 404)

    recorded = _recorded_feedback(submission)
    if recorded is not None:
        return {"status": ALREADY_APPLIED, "feedback": recorded}

    claim = _claim_feedback(db_path, str(response_id))
    if claim is None:
        # Another request - this process or another one - is already generating
        # for this answer. Refusing is what keeps the model call count at one; it
        # is not swallowed.
        raise StudyThreadError(
            "IDEMPOTENCY_CONFLICT",
            "这条作答的点评正在生成，请稍候再读取。",
            409,
            details={
                "reason": "feedback_in_flight",
                "threadId": thread_id,
                "promptId": prompt_id,
            },
        )
    try:
        # Re-check under the claim: a writer that committed between the read above
        # and this claim must cost no generation at all.
        submission = get_challenge_submission(thread_id, prompt_id, db_path=db_path)
        recorded = _recorded_feedback(submission)
        if recorded is not None:
            return {"status": ALREADY_APPLIED, "feedback": recorded}
        body, model_ref = comment(
            prompt_body=submission["promptBody"],
            answer_text=submission["answerText"],
            hint_used=bool(submission["hintUsed"]),
            conversation_id=_thread_conversation_id(thread_id, db_path),
        )
        try:
            recorded = review_session_service.record_feedback(
                str(response_id),
                db_path=db_path,
                session_id=submission["reviewSessionId"],
                body=body,
                source_type="model_inference",
                verdict=None,
                model_ref=model_ref,
                dedupe_key=f"study-thread-feedback-{response_id}",
            )
        except ReviewSessionError as exc:
            # The feedback row's owner refused the write (its unique ``dedupe_key``,
            # or the answer is gone). That is a stated 409/404, not a server error:
            # mapping it here is what ``writable_thread_connection`` does for every
            # other thread command whose write crosses an owner boundary, so it is
            # carried the same way - the owner's code, message and status, and no
            # details the owner never produced.
            raise StudyThreadError(exc.code, str(exc), exc.status) from exc
        return {"status": recorded["status"], "feedback": recorded["feedback"]}
    finally:
        claim.release()
