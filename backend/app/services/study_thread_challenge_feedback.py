"""Optional model commentary on one saved challenge answer.

A commentary is a separate command from starting or submitting a challenge, and
it owns nothing the challenge row owns: it never rewrites the answer, the verdict
or the thread. It is deduped by response id, so one saved answer carries at most
one model commentary.

Two requests can arrive together (a double click, a retried request that carries
no idempotency key). Waiting to see whether a row already exists is not enough:
both would pass the empty check and both would pay for a generation. The check
and the generation are therefore serialised per response id, and the loser is
told the commentary is being generated instead of being handed a second
generation or an unmapped server error.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Mapping

from app.services import review_session_service
from app.services.review_session_service import ReviewSessionError
from app.services.study_thread_challenge_projection import get_challenge_submission
from app.services.study_thread_common import ALREADY_APPLIED, StudyThreadError


#: Answers with a generation in flight in this process, keyed by the database that
#: owns the answer and the answer id. ``_INFLIGHT_LOCK`` is only held for the
#: membership check, never across the model call: two clicks on one answer must
#: cost one generation, and requests about *different* answers (or *different*
#: databases in one process) must never wait for or refuse each other. A crashed
#: process drops the whole set with itself, so no claim can outlive the work it
#: guards; a duplicate that reaches the write from another process is still
#: refused by the feedback row's own unique ``dedupe_key`` and mapped to 409.
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT: set[tuple[str, str]] = set()


def _claim_key(db_path: Path | str, response_id: str) -> tuple[str, str]:
    return (str(db_path), response_id)


def _claim_feedback(key: tuple[str, str]) -> bool:
    """Take this answer's generation claim; ``False`` means someone else holds it."""
    with _INFLIGHT_LOCK:
        if key in _INFLIGHT:
            return False
        _INFLIGHT.add(key)
        return True


def _release_feedback(key: tuple[str, str]) -> None:
    with _INFLIGHT_LOCK:
        _INFLIGHT.discard(key)


def _recorded_feedback(submission: Mapping[str, Any]) -> dict[str, Any] | None:
    """The model commentary already recorded for this answer, if any.

    The snapshot holds only *this* answer's commentary, so a stale feedback on
    another answer can never be returned as this one's.
    """
    for feedback in submission.get("feedbacks") or ():
        if feedback.get("sourceType") == "model_inference":
            return dict(feedback)
    return None


def model_comment(
    *,
    prompt_body: str,
    answer_text: str,
    hint_used: bool,
) -> tuple[str, str]:
    try:
        from app.services import study_thread_coaching as coaching

        body, model_ref = coaching.comment_on_response(
            prompt_body=prompt_body,
            answer_text=answer_text,
            hint_used=hint_used,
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

    The check and the generation are serialised per response id, so two requests
    that arrive together cannot both pass the empty check and both pay for a
    generation. The loser is told the commentary is being generated (409) and can
    re-read it. Both refusals keep the ``IDEMPOTENCY_CONFLICT`` code the owner of
    the feedback row already uses for "one commentary per answer", so nothing new
    enters the error vocabulary.
    """
    submission = get_challenge_submission(thread_id, prompt_id, db_path=db_path)
    response_id = submission["responseId"]
    if response_id is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "这道题还没有已保存的作答。", 404)

    recorded = _recorded_feedback(submission)
    if recorded is not None:
        return {"status": ALREADY_APPLIED, "feedback": recorded}

    claim = _claim_key(db_path, str(response_id))
    if not _claim_feedback(claim):
        # Another request in this process is already generating for this answer.
        # Refusing is what keeps the model call count at one; it is not swallowed.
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
        _release_feedback(claim)
