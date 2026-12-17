"""Optional model commentary on one saved challenge answer.

A commentary is a separate command from starting or submitting a challenge, and
it owns nothing the challenge row owns: it never rewrites the answer, the verdict
or the thread. It is deduped by response id, so one saved answer carries at most
one model commentary.

When the saved answer was judged *wrong*, the commentary is the #709 correction:
the model's structured cause + correction + approach + transfer question is
rendered into the same append-only feedback row, and the transfer question is
written once as a judgeable Question through the pack and Question owners (its
id is derived from the saved answer, so a retry converges on the same row).
Nothing about the earlier answer, verdict or feedback is rewritten, and the
response also names the stored transfer question id.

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
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from app.services import model_call_record, os_file_lock, review_session_service
from app.services.review_session_service import ReviewSessionError
from app.services.study_thread_challenge_projection import (
    get_challenge_submission,
    saved_submission,
)
from app.services.study_thread_common import (
    ALREADY_APPLIED,
    StudyThreadError,
    load_json,
    readable_thread_connection,
    require_thread,
    writable_thread_connection,
)
from app.storage.repositories import get_question
from app.storage.study_thread_repository import list_challenges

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
    hint_used: bool | None | Mapping[str, object],
    conversation_id: str | None = None,
    correction: Mapping[str, object] | None = None,
) -> tuple[str, str]:
    """One commentary generation, in the answer's own conversation (#520).

    ``correction`` is passed only for a judged-wrong answer (#709): the model
    then returns the structured cause/correction/approach/transfer payload
    instead of the brief prose commentary.
    """
    try:
        from app.services import study_thread_coaching as coaching

        kwargs: dict[str, Any] = {
            "prompt_body": prompt_body,
            "answer_text": answer_text,
            "hint_used": hint_used,
            "conversation_id": conversation_id,
        }
        if correction is not None:
            kwargs["correction"] = correction
        body, model_ref = coaching.comment_on_response(**kwargs)
    except ImportError as exc:  # pragma: no cover - owned by another slice
        raise StudyThreadError(
            "MODEL_COMMENTARY_FAILED", "模型点评暂不可用，已保存的作答不受影响。", 503
        ) from exc
    except Exception as exc:  # noqa: BLE001 - map the owner's failure vocabulary
        from app.services.llm_client import LLMClientError, LLMResponseError
        from app.services.model_access import ModelUnavailable

        if isinstance(exc, ModelUnavailable):
            raise StudyThreadError(
                "MODEL_NOT_CONFIGURED",
                getattr(exc, "message", "还没有可用的模型。"),
                503,
                details={"reason": exc.reason, "settingsPath": exc.settings_path},
            ) from exc
        position = getattr(exc, "position", None)
        if (
            isinstance(exc, LLMResponseError)
            and position in model_call_record.REPLY_REJECTION_POSITIONS
        ):
            subject = (
                "错因与纠正"
                if position in model_call_record.CORRECTION_REPLY_POSITIONS
                else "点评"
            )
            raise StudyThreadError(
                "MODEL_COMMENTARY_FAILED",
                f"模型返回的{subject}未通过校验，没有保存；已保存的作答不受影响，可稍后重试。",
                503,
                details={
                    "reason": "commentary_reply_rejected",
                    "rule": str(exc),
                    "position": position,
                },
            ) from exc
        if isinstance(exc, LLMClientError):
            details: dict[str, Any] = {"reason": type(exc).__name__}
            if position:
                details["position"] = position
            raise StudyThreadError(
                "MODEL_COMMENTARY_FAILED",
                "模型点评失败，已保存的作答不受影响，可稍后重试。",
                503,
                details=details,
            ) from exc
        raise StudyThreadError(
            "MODEL_COMMENTARY_FAILED",
            "模型点评失败，已保存的作答不受影响，可稍后重试。",
            503,
        ) from exc
    if not isinstance(body, str) or not body.strip():
        raise StudyThreadError(
            "MODEL_COMMENTARY_FAILED",
            "模型没有返回可用点评，已保存的作答不受影响，可稍后重试。",
            503,
            details={"reason": "commentary_reply_empty"},
        )
    if not isinstance(model_ref, str) or not model_ref.strip():
        raise StudyThreadError(
            "MODEL_COMMENTARY_FAILED",
            "模型点评缺少来源标识，已保存的作答不受影响。",
            503,
            details={"reason": "commentary_model_ref_missing"},
        )
    return body.strip(), model_ref.strip()


def transfer_question_id_for(response_id: str) -> str:
    """The stable Question id of the transfer question written for one answer.

    Derived from the saved answer, not from wall-clock time or a random uuid: a
    retry of the same feedback converges on the same Question row instead of
    appending a second copy of the migration question.
    """

    digest = hashlib.sha256(f"transfer\0{response_id}".encode()).hexdigest()
    return f"question-transfer-{digest[:16]}"


def _correction_failure(
    rule: str,
    position: str = model_call_record.POSITION_CORRECTION_REPLY,
) -> StudyThreadError:
    return StudyThreadError(
        "MODEL_COMMENTARY_FAILED",
        "模型没有返回可用的错因与纠正，已保存的作答不受影响，可稍后重试。",
        503,
        details={
            "reason": "commentary_reply_rejected",
            "rule": rule,
            "position": position,
        },
    )


def _correction_payload(body: str, *, transfer_required: bool) -> dict[str, Any]:
    """Parse the structured correction a judged-wrong answer's feedback carries."""

    try:
        payload = json.loads(body)
    except (TypeError, ValueError) as exc:
        raise _correction_failure("模型返回的纠错不是有效 JSON。") from exc
    if not isinstance(payload, dict):
        raise _correction_failure("模型返回的纠错不是有效 JSON。")
    if payload.get("status") != "correction":
        raise _correction_failure("模型没有声明它给出了错因与纠正。")
    for field, position, rule in (
        (
            "cause",
            model_call_record.POSITION_CORRECTION_CAUSE,
            "模型没有给出可用的错因（cause）。",
        ),
        (
            "correction",
            model_call_record.POSITION_CORRECTION_CORRECTION,
            "模型没有给出可用的纠正（correction）。",
        ),
    ):
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip():
            raise _correction_failure(rule, position)
    approach = payload.get("approach")
    if not isinstance(approach, str) or not approach.strip():
        raise _correction_failure(
            "模型没有声明有效的讲解方式（approach）。",
            model_call_record.POSITION_CORRECTION_APPROACH,
        )
    transfer = payload.get("transfer")
    transfer_position = model_call_record.POSITION_CORRECTION_TRANSFER
    if transfer is not None:
        if (
            not isinstance(transfer, Mapping)
            or not isinstance(transfer.get("prompt"), str)
            or not str(transfer["prompt"]).strip()
            or not isinstance(transfer.get("questionId"), str)
            or not str(transfer["questionId"]).strip()
        ):
            raise _correction_failure(
                "模型返回的迁移题缺少可用题面或题目标识。", transfer_position
            )
    elif transfer_required:
        raise _correction_failure(
            "答错后的纠错必须附一道可判定的迁移题（transfer）。", transfer_position
        )
    return payload


def _consecutive_wrong_count(thread_id: str, db_path: Path | str) -> int:
    """How many answered questions in a row, newest first, were judged wrong.

    Read-only through the challenge projection's own snapshot: an unanswered or
    retired challenge is not an answer and does not break the streak; the first
    answered question that was not ``wrong`` does.
    """

    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, thread_id)
        count = 0
        for challenge in list_challenges(conn, thread_id):
            snapshot = saved_submission(conn, thread, challenge)
            if snapshot is None:
                continue
            judgement = snapshot.get("formalJudgement") or {}
            if str(judgement.get("result") or "") != "wrong":
                break
            if str(judgement.get("source") or "") != "app_judged":
                break
            count += 1
        return count


def _source_unit(thread_id: str, db_path: Path | str) -> tuple[str | None, str | None]:
    """The ready source unit this thread may bind a Question to, or ``None``."""

    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, thread_id)
        source = load_json(thread["source_json"], None)
        if not isinstance(source, Mapping):
            return None, None
        unit_id = source.get("learningUnitId")
        if not unit_id:
            return None, None
        from app.services.study_thread_scope import source_status

        status, _detail = source_status(conn, source)
        if status != "ready":
            return None, None
        revision = source.get("contentRevisionId")
        return str(unit_id), (str(revision) if revision else None)


def _persist_transfer_question(
    thread_id: str,
    transfer: Mapping[str, Any],
    *,
    db_path: Path | str,
) -> str:
    """Write the transfer question through the pack + Question owners (#709).

    Not a second question path: the normalized transfer item goes through
    ``pack_to_questions`` and ``question_service.save_questions_in_connection``,
    the same admission/freezing owner every practice-pack question uses. The
    row is keyed by the deterministic id derived from the saved answer, so a
    retry finds the committed row instead of inserting a second one.
    """

    from app.models.question_delivery import LearnerTextContractError
    from app.services import question_service
    from app.services.study_thread_pack_items import pack_to_questions

    question_id = str(transfer["questionId"])
    unit_id, content_revision_id = _source_unit(thread_id, db_path)
    questions = pack_to_questions(
        {"items": [dict(transfer)]},
        unit_id=unit_id,
        content_revision_id=content_revision_id,
        generation_path="study_thread_transfer_correction_v1",
    )
    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if get_question(conn, question_id) is None:
            try:
                question_service.save_questions_in_connection(conn, questions)
            except (LearnerTextContractError, ValueError) as exc:
                raise StudyThreadError(
                    "MODEL_COMMENTARY_FAILED",
                    "模型返回的迁移题面不符合题面要求，已保存的作答不受影响，可稍后重试。",
                    503,
                    details={
                        "reason": "commentary_reply_rejected",
                        "rule": str(exc),
                        "position": model_call_record.POSITION_CORRECTION_TRANSFER,
                    },
                ) from exc
        conn.commit()
    return question_id


def _existing_transfer_question(
    response_id: str, db_path: Path | str
) -> str | None:
    """The stored transfer question of this answer, when one was committed."""

    question_id = transfer_question_id_for(response_id)
    with readable_thread_connection(db_path) as conn:
        if get_question(conn, question_id) is None:
            return None
    return question_id


def _applied_result(
    status: str,
    feedback: Mapping[str, Any],
    *,
    response_id: str,
    db_path: Path | str,
) -> dict[str, Any]:
    result: dict[str, Any] = {"status": status, "feedback": feedback}
    transfer_question_id = _existing_transfer_question(response_id, db_path)
    if transfer_question_id is not None:
        result["transferQuestionId"] = transfer_question_id
    return result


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
        return _applied_result(
            ALREADY_APPLIED,
            recorded,
            response_id=str(response_id),
            db_path=db_path,
        )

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
            return _applied_result(
                ALREADY_APPLIED,
                recorded,
                response_id=str(response_id),
                db_path=db_path,
            )
        judgement = submission.get("formalJudgement") or {}
        wrong_answer = (
            str(judgement.get("result") or "") == "wrong"
            and str(judgement.get("source") or "") == "app_judged"
        )
        if wrong_answer:
            consecutive_wrong = _consecutive_wrong_count(thread_id, db_path)
            transfer_bindable = bool(_source_unit(thread_id, db_path)[0])
            question_id = transfer_question_id_for(str(response_id))
            body, model_ref = comment(
                prompt_body=submission["promptBody"],
                answer_text=submission["answerText"],
                hint_used=submission.get("hintState") or submission.get("hintUsed"),
                conversation_id=_thread_conversation_id(thread_id, db_path),
                correction={
                    "consecutiveWrong": consecutive_wrong,
                    "transferBindable": transfer_bindable,
                    "itemId": f"{question_id}-item",
                    "questionId": question_id,
                },
            )
            payload = _correction_payload(
                body, transfer_required=transfer_bindable
            )
            transfer = payload.get("transfer")
            if isinstance(transfer, Mapping):
                _persist_transfer_question(thread_id, transfer, db_path=db_path)
            from app.services import study_thread_coaching as coaching

            body = coaching.render_correction_body(payload)
        else:
            body, model_ref = comment(
                prompt_body=submission["promptBody"],
                answer_text=submission["answerText"],
                hint_used=submission.get("hintState") or submission.get("hintUsed"),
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
        return _applied_result(
            recorded["status"],
            recorded["feedback"],
            response_id=str(response_id),
            db_path=db_path,
        )
    finally:
        claim.release()
