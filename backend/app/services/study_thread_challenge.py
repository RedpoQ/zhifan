"""Start and submit one study-thread challenge.

Starting and submitting each own one write transaction for the Review records,
thread revision, checkpoint and command receipt they change. A bound question is
judged by Answer; model commentary on a saved answer is
``study_thread_challenge_feedback``'s separate command.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from app.models.choice_criterion import instrument_from_metadata
from app.services import note_service, review_session_service
from app.services.review_session_service import SELF_ASSESSMENTS, ReviewSessionError
from app.services.study_thread_bundle import build_thread_bundle
from app.services.study_thread_challenge_answer import (
    freeze_practice_instrument_json,
    judge_bound_answer,
    normalize_selected_keys,
    selection_answer_text,
)
from app.services.study_thread_challenge_projection import (
    STRUCTURED_CHALLENGE_ORIGIN_REF,
    challenge_dict,
    challenge_is_answerable,
    row_field,
    saved_submission,
)
from app.services.study_thread_checkpoints import (
    append_checkpoint_in_tx,
    checkpoint_dict,
)
from app.services.study_thread_common import (
    APPLIED,
    DEFAULT_CHECKPOINT_LIMIT,
    MAX_ANSWER_LENGTH,
    MAX_ID_LENGTH,
    MAX_PROMPT_LENGTH,
    MAX_SUMMARY_LENGTH,
    REUSED,
    StudyThreadError,
    load_json,
    now_iso,
    optional_text,
    readable_thread_connection,
    require_id,
    require_revision,
    require_text,
    require_thread,
    revision_conflict,
    thread_dict,
    writable_thread_connection,
)
from app.services.study_thread_receipts import (
    COACH_RECOMMENDATION_COMMAND,
    fingerprint_payload,
    replay_receipt,
    require_key,
    store_receipt,
)
from app.services.study_thread_scope import require_source, source_json, source_status
from app.storage.repositories import get_question
from app.storage.study_thread_repository import (
    UNSET,
    UnsetType,
    find_active_challenge,
    find_challenge_by_prompt,
    get_challenge,
    insert_challenge,
    next_challenge_sequence,
    update_challenge_state,
)
from app.storage.study_thread_repository import (
    update_thread as _update_thread_row,
)

SERVICE_MODES: tuple[str, ...] = ("manual", "model", "new_condition")


def _review_scope(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> tuple[str, dict[str, Any]]:
    if thread["note_id"] is not None:
        note = note_service.get_note_in_tx(conn, str(thread["note_id"]))
        if note is not None and note["deletedAt"] is None:
            return "note", {
                "noteId": note["id"],
                "noteRevision": note["revision"],
                "title": note["title"],
            }
    source = load_json(thread["source_json"], None)
    if source is not None and source_status(conn, source)[0] == "ready":
        scope: dict[str, Any] = {
            "documentId": source["documentId"],
            "unitId": source["learningUnitId"],
            "title": thread["title"] or thread["problem_statement"][:80],
        }
        if source.get("contentRevisionId") is not None:
            scope["contentRevisionId"] = source["contentRevisionId"]
        return "resource_section", scope
    label = (thread["title"] or thread["problem_statement"]).strip()[:120]
    return "concept", {"conceptId": f"thread-{thread['id']}", "label": label}


def _ensure_review_session(
    conn: sqlite3.Connection,
    thread: sqlite3.Row,
    *,
    timestamp: str,
) -> dict[str, Any]:
    session_id = thread["review_session_id"]
    if session_id is not None:
        try:
            session = review_session_service.get_session_in_tx(
                conn, str(session_id), include_records=False
            )
        except ReviewSessionError:
            session = None
        if session is not None and session["state"] == "active":
            return session
        if session is not None and session["state"] == "prepared":
            return review_session_service.activate_session_in_tx(
                conn, str(session_id), expected_revision=int(session["revision"]), timestamp=timestamp
            )
    scope_kind, scope = _review_scope(conn, thread)
    session = review_session_service.create_session_in_tx(
        conn,
        scope_kind=scope_kind,
        scope=scope,
        title=(thread["title"] or thread["problem_statement"])[:120],
        timestamp=timestamp,
    )
    # Starting a challenge *is* starting the review activity; a prepared session
    # would refuse the answer the user is about to write.
    return review_session_service.activate_session_in_tx(
        conn,
        str(session["id"]),
        expected_revision=int(session["revision"]),
        timestamp=timestamp,
    )


def _bound_session_state(
    conn: sqlite3.Connection, challenge: sqlite3.Row
) -> str | None:
    """State of the review session this challenge is bound to, or ``None``."""
    try:
        session = review_session_service.get_session_in_tx(
            conn, str(challenge["review_session_id"]), include_records=False
        )
    except ReviewSessionError:
        return None
    return str(session["state"])


def _retire_ended_challenge(
    conn: sqlite3.Connection, challenge: sqlite3.Row, *, timestamp: str
) -> bool:
    """Move a challenge that can no longer accept an answer to ``abandoned``.

    Two ways a stored challenge is dead before anyone answers: its review session
    ended (the workspace's "end activity" never tells this thread), or it is a
    pre-#782 model challenge whose prompt is whatever string the model returned,
    a refusal sentence included. Both used to hold the single formal slot forever.
    Retiring belongs to write paths; reads project a dead challenge as no
    challenge.
    """
    live_session = _bound_session_state(conn, challenge) == "active"
    if live_session and challenge_is_answerable(conn, challenge):
        return False
    moved = update_challenge_state(
        conn,
        challenge_id=str(challenge["id"]),
        from_state=str(challenge["state"]),
        to_state="abandoned",
        updated_at=timestamp,
    )
    return moved == 1


def _model_prompt(
    bundle: Mapping[str, Any], *, focus_hint: str | None
) -> str:
    try:
        from app.services import study_thread_coaching as coaching

        generated = coaching.generate_challenge_prompt(bundle, focus_hint=focus_hint)
    except ImportError as exc:  # pragma: no cover - module is owned by another slice
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型出题暂不可用，可用手动题面继续。", 503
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
        from app.services.study_thread_coaching import ChallengeInsufficientBasis

        if isinstance(exc, ChallengeInsufficientBasis):
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED",
                "模型判断这份记录还不足以出题，请先补充讲解或笔记后再试。",
                503,
                details={"reason": "insufficient_basis", "detail": str(exc)},
            ) from exc
        if isinstance(exc, LLMClientError):
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED",
                "模型出题失败，可用手动题面继续。",
                503,
                details={"reason": type(exc).__name__},
            ) from exc
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型出题失败，可用手动题面继续。", 503
        ) from exc
    return require_text(
        generated,
        code="MODEL_GENERATION_FAILED",
        message="模型没有返回可用题面。",
        max_length=MAX_PROMPT_LENGTH,
    )


def start_challenge(
    thread_id: str,
    *,
    db_path: Path | str,
    clock: Callable[[], str] = now_iso,
    idempotency_key: str,
    expected_thread_revision: int,
    mode: str = "manual",
    prompt_body: str | None = None,
    target_source: Mapping[str, Any] | None | UnsetType = UNSET,
    focus_hint: str | None = None,
    practice_question_id: str | None = None,
    allow_active_reuse: bool = True,
    internal_receipt_key: bool = False,
) -> dict[str, Any]:
    """Start one challenge in the thread's single formal slot.

    ``allow_active_reuse`` says what an already-open challenge means here: the
    default (``True``) keeps the historical answer ("the challenge I already
    have"), while a caller starting a *specific* one (the accepted coach
    recommendation) passes ``False`` and gets a conflict instead of an adoption.
    The decision happens inside the write transaction **after** the receipt
    replay, so a retried command always gets its own challenge back.

    ``internal_receipt_key`` is for ``study_thread_coach_recommendation`` only: the
    acceptance owns ``coach-recommendation:<id>``, and the API wrapper never
    forwards it, so a client key cannot reach that namespace.
    """

    identifier = require_id(thread_id, what="学习线程标识")
    key = require_key(idempotency_key, internal=internal_receipt_key)
    expected = require_revision(
        expected_thread_revision, field="expectedThreadRevision"
    )
    if mode not in SERVICE_MODES:
        raise StudyThreadError("INVALID_CHALLENGE", f"不支持的演练模式：{mode}。")
    stored_mode = "manual" if mode == "manual" else "model"
    bound_question_id = optional_text(
        practice_question_id,
        code="INVALID_CHALLENGE",
        message="标准题目标识不能为空。",
        max_length=MAX_ID_LENGTH,
    )
    if bound_question_id is not None:
        # A formal standard is an existing Question row. A model-generated prompt
        # has no frozen criterion, so it can never be the source of a verdict.
        if stored_mode != "manual":
            raise StudyThreadError(
                "INVALID_CHALLENGE",
                "正式判定只能绑定已有题目；模型出题不产生标准答案。",
                422,
                details={"detail": "model_prompt_has_no_formal_standard"},
            )
        if optional_text(
            prompt_body,
            code="INVALID_CHALLENGE",
            message="题面不能为空。",
            max_length=MAX_PROMPT_LENGTH,
        ) is not None:
            raise StudyThreadError(
                "INVALID_CHALLENGE",
                "绑定标准题时题面由题目决定，请不要再传题面。",
                422,
                details={"detail": "bound_challenge_prompt_is_the_question_stem"},
            )
    if bound_question_id is None and mode == "manual":
        body = require_text(
            prompt_body,
            code="INVALID_CHALLENGE",
            message="手动模式必须提供题面。",
            max_length=MAX_PROMPT_LENGTH,
        )
    else:
        body = None
    normalized_target = (
        UNSET
        if isinstance(target_source, UnsetType)
        else require_source(target_source)
    )
    focus = optional_text(
        focus_hint,
        code="INVALID_CHALLENGE",
        message="出题提示不能为空。",
        max_length=MAX_SUMMARY_LENGTH,
    )
    command = "start_challenge" if allow_active_reuse else COACH_RECOMMENDATION_COMMAND
    fingerprint = fingerprint_payload(
        {
            "op": command,
            "threadId": identifier,
            "expectedThreadRevision": expected,
            "mode": stored_mode,
            "promptBody": body,
            "practiceQuestionId": bound_question_id,
            "targetSource": None
            if isinstance(normalized_target, UnsetType)
            else normalized_target,
            "focusHint": focus,
        }
    )
    timestamp = clock()

    # A retry must replay the committed receipt before any model call. This read
    # is only a fast path; the write transaction re-checks under BEGIN IMMEDIATE.
    with readable_thread_connection(db_path) as conn:
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            raise revision_conflict(thread)
        active = find_active_challenge(conn, identifier)
        if active is not None and allow_active_reuse:
            live_session = _bound_session_state(conn, active) == "active"
            if live_session and challenge_is_answerable(conn, active):
                return {
                    "status": REUSED,
                    "challenge": challenge_dict(conn, active),
                    "thread": thread_dict(thread),
                }
        if bound_question_id is not None:
            body = str(
                _require_bound_question(conn, thread, bound_question_id)["stem"]
            ).strip()
        bundle = build_thread_bundle(conn, thread, checkpoint_limit=DEFAULT_CHECKPOINT_LIMIT)

    if body is None:
        body = _model_prompt(bundle, focus_hint=focus)

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            raise revision_conflict(thread)
        active = find_active_challenge(conn, identifier)
        if active is not None and _retire_ended_challenge(
            conn, active, timestamp=timestamp
        ):
            active = None
        if active is not None:
            if not allow_active_reuse:
                raise StudyThreadError(
                    "REVISION_CONFLICT",
                    "当前线程还有一道未完成的正式练习，请先处理当前题。",
                    409,
                    details={
                        "reason": "active_challenge_conflict",
                        "threadId": identifier,
                        "promptId": active["prompt_id"],
                    },
                )
            result = {
                "status": REUSED,
                "challenge": challenge_dict(conn, active),
                "thread": thread_dict(thread),
            }
            store_receipt(
                conn,
                key=key,
                thread_id=identifier,
                command="start_challenge",
                fingerprint=fingerprint,
                result=result,
                timestamp=timestamp,
            )
            conn.commit()
            return result
        practice_instrument_json = None
        if bound_question_id is not None:
            # Re-check under the write lock; the frozen instrument is derived from
            # the stored question, never from the request body.
            _require_bound_question(conn, thread, bound_question_id)
            practice_instrument_json = freeze_practice_instrument_json(
                conn, bound_question_id
            )
        session = _ensure_review_session(conn, thread, timestamp=timestamp)
        prompt = review_session_service.record_prompt_in_tx(
            conn,
            str(session["id"]),
            interaction="text",
            body=body,
            origin="model" if stored_mode == "model" else "user",
            origin_ref=(
                STRUCTURED_CHALLENGE_ORIGIN_REF if stored_mode == "model" else None
            ),
            timestamp=timestamp,
        )
        target = (
            load_json(thread["source_json"], None)
            if isinstance(normalized_target, UnsetType)
            else normalized_target
        )
        challenge_id = f"thread-challenge-{uuid.uuid4().hex}"
        insert_challenge(
            conn,
            id=challenge_id,
            thread_id=identifier,
            review_session_id=str(session["id"]),
            prompt_id=prompt["id"],
            sequence=next_challenge_sequence(conn, identifier),
            mode=stored_mode,
            target_source_json=source_json(target),
            state="active",
            created_at=timestamp,
            updated_at=timestamp,
            practice_question_id=bound_question_id,
            practice_instrument_json=practice_instrument_json,
        )
        updated = _update_thread_row(
            conn,
            thread_id=identifier,
            expected_revision=expected,
            updated_at=timestamp,
            review_session_id=str(session["id"]),
        )
        if updated != 1:
            raise revision_conflict(require_thread(conn, identifier))
        updated_thread = require_thread(conn, identifier)
        challenge = require_challenge(conn, challenge_id)
        result = {
            "status": APPLIED,
            "challenge": challenge_dict(conn, challenge),
            "thread": thread_dict(updated_thread),
        }
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=command,
            fingerprint=fingerprint,
            result=result,
            timestamp=timestamp,
        )
        conn.commit()
    return result


def require_challenge(conn: sqlite3.Connection, challenge_id: str) -> sqlite3.Row:
    row = get_challenge(conn, challenge_id)
    if row is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "演练题不存在。", 404)
    return row


def _require_bound_question(
    conn: sqlite3.Connection, thread: sqlite3.Row, question_id: str
) -> sqlite3.Row:
    """The stored question this thread may bind, or a stated refusal.

    The binding is a *within-thread* fact: another unit's question is not this
    thread's standard, and a thread with no source has none. Both are refused
    before anything is written, so no client attaches a foreign verdict.
    """

    source = load_json(thread["source_json"], None)
    unit_id = None if source is None else source.get("learningUnitId")
    if unit_id is None:
        raise StudyThreadError(
            "INVALID_CHALLENGE",
            "线程还没有绑定资料单元，不能绑定已有标准题。",
            422,
            details={"detail": "thread_has_no_source_unit"},
        )
    status, detail = source_status(conn, source)
    if status != "ready":
        raise StudyThreadError(
            "INVALID_CHALLENGE",
            "线程的资料定位已失效，请重新绑定原文后再出标准题。",
            422,
            details={"detail": f"source_{status}", "sourceDetail": detail},
        )
    question = get_question(conn, question_id)
    if question is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "标准题目不存在。", 404)
    if str(question["learning_unit_id"]) != str(unit_id):
        raise StudyThreadError(
            "INVALID_CHALLENGE",
            "这道题不属于本线程绑定的学习单元。",
            422,
            details={"detail": "question_not_in_thread_unit"},
        )
    if not str(question["stem"] or "").strip():
        raise StudyThreadError("INVALID_CHALLENGE", "这道题没有可用的题面。", 422)
    return question


def submit_challenge(
    thread_id: str,
    prompt_id: str,
    *,
    db_path: Path | str,
    clock: Callable[[], str] = now_iso,
    idempotency_key: str,
    answer_text: str | None = None,
    note_revision: int | None = None,
    selected_option_keys: object = None, self_assessment: str | None = None,
) -> dict[str, Any]:
    identifier = require_id(thread_id, what="学习线程标识")
    prompt = require_id(prompt_id, what="题目标识")
    key = require_key(idempotency_key)
    answer = optional_text(
        answer_text, code="INVALID_RESPONSE", message="回答内容不能为空。",
        max_length=MAX_ANSWER_LENGTH)
    selected_keys = normalize_selected_keys(selected_option_keys)
    assessment = optional_text(
        self_assessment, code="INVALID_SELF_ASSESSMENT",
        message="自评档位无效。", max_length=40)
    if assessment is not None and assessment not in SELF_ASSESSMENTS:
        raise StudyThreadError("INVALID_SELF_ASSESSMENT", "自评档位无效。", 422)
    frozen_note_revision = (
        None
        if note_revision is None
        else require_revision(note_revision, field="noteRevision")
    )
    fingerprint = fingerprint_payload(
        {
            "op": "submit_challenge",
            "threadId": identifier,
            "promptId": prompt,
            "answerText": answer,
            "selectedOptionKeys": None
            if selected_keys is None
            else sorted(selected_keys),
            "selfAssessment": assessment, "noteRevision": frozen_note_revision,
        }
    )
    timestamp = clock()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        challenge = find_challenge_by_prompt(conn, identifier, prompt)
        if challenge is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "该线程没有这道演练题。", 404)
        if challenge["state"] == "submitted":
            raise StudyThreadError(
                "CHALLENGE_ALREADY_SUBMITTED",
                "这道演练题已提交过正式回答，请开始一次新的演练。",
                409,
                details={"threadId": identifier, "promptId": prompt},
            )
        if challenge["state"] == "abandoned":
            # The formal attempt is over (its session ended before the answer was
            # saved). This is the message the learner sees when they retry the
            # card after the slot was retired, so it names the next step instead
            # of leaking a state name.
            raise StudyThreadError(
                "INVALID_CHALLENGE_TRANSITION",
                "这次正式练习已结束，请开始一次新的正式练习。",
                409,
                details={"threadId": identifier, "promptId": prompt},
            )
        if challenge["state"] != "active":
            raise StudyThreadError(
                "INVALID_CHALLENGE_TRANSITION",
                f"不能从 {challenge['state']} 状态提交回答。",
                409,
            )
        if not challenge_is_answerable(conn, challenge):
            if _retire_ended_challenge(conn, challenge, timestamp=timestamp):
                conn.commit()
            raise StudyThreadError(
                "INVALID_CHALLENGE_TRANSITION",
                "这次练习没有可作答的题目，请开始一次新的练习。",
                409,
            )
        session = review_session_service.get_session_in_tx(
            conn, str(challenge["review_session_id"]), include_records=False
        )
        if session["state"] != "active":
            # The activity ended while this card was open. Refusing the answer is
            # right - nothing can judge it now - but the refusal alone is what
            # left the thread's single formal slot occupied forever: every later
            # load offered this same dead card and every retry failed the same
            # way. Retire it to the terminal state the state machine declares,
            # commit that, and only then refuse, so the next command that looks at
            # the slot (a reload, an accepted coach recommendation) finds it free.
            if _retire_ended_challenge(conn, challenge, timestamp=timestamp):
                conn.commit()
            raise StudyThreadError(
                "INVALID_SESSION_TRANSITION",
                "这次正式练习所属的复习会话已结束，请开始一次新的正式练习。",
                409,
            )

        note = (
            None
            if thread["note_id"] is None
            else note_service.get_note_in_tx(conn, str(thread["note_id"]))
        )
        if frozen_note_revision is not None:
            if note is None or note["deletedAt"] is not None:
                raise StudyThreadError("RESOURCE_NOT_FOUND", "作品笔记不存在或已删除。", 404)
            if int(note["revision"]) != frozen_note_revision:
                raise StudyThreadError(
                    "STALE_CONTEXT",
                    "作品已在别处更新，请重新预览后再提交。",
                    409,
                    details={
                        "noteId": note["id"],
                        "currentRevision": note["revision"],
                    },
                )

        hints = review_session_service.hints_for_prompt_in_tx(
            conn, str(challenge["review_session_id"]), prompt
        )
        hint_used = bool(hints)

        # The binding and the frozen option set come from the stored challenge
        # row, never from the request. A selection can only be a submission to a
        # question *this* thread bound before the learner answered.
        bound_question_id = row_field(challenge, "practice_question_id")
        instrument = instrument_from_metadata(
            load_json(row_field(challenge, "practice_instrument_json"), None)
        )
        if selected_keys is not None and (
            bound_question_id is None or instrument is None
        ):
            raise StudyThreadError(
                "INVALID_RESPONSE",
                "这道题没有冻结的选项绑定，不能按选项提交。",
                422,
                details={"detail": "challenge_has_no_frozen_option_binding"},
            )
        if bound_question_id is not None and instrument is not None:
            if selected_keys is None:
                raise StudyThreadError(
                    "INVALID_RESPONSE",
                    "这道选择题需要提交所选选项。",
                    422,
                    details={"detail": "choice_answer_requires_selected_option_keys"},
                )
            if not set(selected_keys) <= instrument.keys:
                raise StudyThreadError(
                    "INVALID_RESPONSE",
                    "所选选项不属于这道题声明的选项。",
                    422,
                )
            if not instrument.allows_multiple and len(selected_keys) != 1:
                raise StudyThreadError(
                    "INVALID_RESPONSE",
                    "单选、判断与依据题只能选择一个选项。",
                    422,
                )
            answer_body = selection_answer_text(instrument, selected_keys)
        else:
            if answer is None:
                raise StudyThreadError("INVALID_RESPONSE", "回答内容不能为空。", 422)
            answer_body = answer

        # One Attempt in this transaction, through the answer owner. A refusal or
        # a moved question is recorded as not_judged below (the submission itself
        # is still the fact that must survive); any unexpected failure rolls the
        # whole command back, including the Attempt and the hint record.
        judgement: dict[str, Any] | None = None
        if bound_question_id is not None:
            judgement = judge_bound_answer(
                conn,
                challenge=challenge,
                question_id=str(bound_question_id),
                answer_text=answer,
                instrument=instrument,
                selected_keys=selected_keys if instrument is not None else None,
                hint_used=hint_used,
                timestamp=timestamp,
            )
        response = review_session_service.record_response_in_tx(
            conn,
            str(challenge["review_session_id"]),
            body=answer_body,
            prompt_id=prompt,
            source_type="user_report", self_assessment=assessment,
            hint_used=hint_used,
            occurred_at=timestamp,
            timestamp=timestamp,
        )
        moved = update_challenge_state(
            conn,
            challenge_id=str(challenge["id"]),
            from_state="active",
            to_state="submitted",
            updated_at=timestamp,
            **(
                {}
                if judgement is None
                else {
                    "judgement_json": json.dumps(
                        judgement, ensure_ascii=False, sort_keys=True
                    )
                }
            ),
        )
        if moved != 1:
            raise StudyThreadError(
                "INVALID_CHALLENGE_TRANSITION",
                "这道演练题已被其他窗口提交，请重新读取。",
                409,
            )
        source_snapshot = load_json(challenge["target_source_json"], None)
        checkpoint = append_checkpoint_in_tx(
            conn,
            thread=thread,
            entry_kind="challenge_result",
            learner_quote=answer_body,
            source=source_snapshot,
            evidence_quote=None,
            checkpoint_summary=None,
            next_action=None,
            note_id=None if note is None else note["id"],
            note_revision=(
                None
                if note is None
                else frozen_note_revision or note["revision"]
            ),
            review_session_id=str(challenge["review_session_id"]),
            prompt_id=prompt,
            response_id=response["id"],
            timestamp=timestamp,
        )
        updated = _update_thread_row(
            conn,
            thread_id=identifier,
            expected_revision=int(thread["revision"]),
            updated_at=timestamp,
        )
        if updated != 1:
            raise revision_conflict(require_thread(conn, identifier))
        updated_thread = require_thread(conn, identifier)
        # The receipt returns the *persisted snapshot*, not a second shape built
        # here: what the learner sees now is what a reload/export reads later.
        submitted_challenge = find_challenge_by_prompt(conn, identifier, prompt)
        submission = (
            None
            if submitted_challenge is None
            else saved_submission(conn, updated_thread, submitted_challenge)
        )
        if submission is None:  # pragma: no cover - the row was just written
            raise StudyThreadError(
                "RESOURCE_NOT_FOUND", "作答已保存但读不回来，请重新读取线程。", 404
            )
        result = {
            "status": APPLIED,
            "submission": submission,
            "checkpoint": checkpoint_dict(checkpoint),
            "thread": thread_dict(updated_thread),
        }
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command="submit_challenge",
            fingerprint=fingerprint,
            result=result,
            timestamp=timestamp,
        )
        conn.commit()
    return result
