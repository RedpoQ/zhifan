"""Shelve a question, return to the mainline, and wrap up a study thread.

All three commands reuse the thread's existing checkpoints, revision guard,
single write transaction and receipt table. A shelved question never creates a
Goal and never moves the thread's ``checkpoint_summary`` or ``next_action``:
the mainline position stays where the learner left it, and the checkpoint
snapshots that position at the moment the question was set aside. Returning and
wrapping up append an existing ``next_action`` checkpoint, require an explicit
next step, and leave the thread live so it can always be reopened and continued.
A shelved question stays active until a return to the mainline commits, so other
checkpoints recorded meanwhile, a wrap-up included, never hide it or make the
return path unreachable. A wrap-up summary is optional: omitting it or sending an
empty string records that the summary was skipped without clearing the learner's
previous breakpoint.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.services import evidence_recovery_flag
from app.services.study_thread_checkpoints import (
    append_checkpoint_in_tx,
    checkpoint_dict,
)
from app.services.study_thread_common import (
    APPLIED,
    MAX_QUOTE_LENGTH,
    MAX_SUMMARY_LENGTH,
    StudyThreadError,
    load_json,
    now_iso,
    optional_text,
    require_id,
    require_revision,
    require_text,
    require_thread,
    revision_conflict,
    thread_dict,
    writable_thread_connection,
)
from app.services.study_thread_receipts import (
    fingerprint_payload,
    replay_receipt,
    require_key,
    store_receipt,
)
from app.services.study_thread_scope import require_source
from app.storage.study_thread_repository import (
    UNSET,
    active_open_question,
    update_thread as _update_thread_row,
)

COMMAND_SHELVE_QUESTION = "shelve_question"
COMMAND_RETURN_TO_MAINLINE = "return_to_mainline"
COMMAND_WRAP_UP_THREAD = "wrap_up_thread"


def _clean_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def derive_read_only_recovery_projection(
    thread: Mapping[str, Any] | sqlite3.Row,
    *,
    unfinished_practice_item_id: str | None = None,
    unanswered_challenge_prompt: str | None = None,
    latest_user_message: str | None = None,
    enabled: bool | None = None,
) -> dict[str, Any]:
    """Derive a read-only recovery checkpoint when manual wrap-up fields are empty."""
    flag = enabled if enabled is not None else evidence_recovery_flag.is_enabled()
    manual_checkpoint = _clean_text(thread["checkpoint_summary"])
    manual_next = _clean_text(thread["next_action"])
    if not flag or manual_next is not None:
        return {
            "checkpointSummary": manual_checkpoint,
            "nextAction": manual_next,
            "targetTab": "challenge" if unfinished_practice_item_id else "explainer",
            "derived": False,
        }
    if unfinished_practice_item_id:
        return {
            "checkpointSummary": manual_checkpoint
            or f"练习包未完成：{unfinished_practice_item_id}",
            "nextAction": f"继续完成巩固测验题 {unfinished_practice_item_id}",
            "targetTab": "challenge",
            "derived": True,
        }
    if unanswered_challenge_prompt and unanswered_challenge_prompt.strip():
        snippet = unanswered_challenge_prompt.strip()[:40]
        return {
            "checkpointSummary": manual_checkpoint or "存在未作答检验题",
            "nextAction": f"作答检验题：{snippet}",
            "targetTab": "challenge",
            "derived": True,
        }
    if latest_user_message and latest_user_message.strip():
        snippet = latest_user_message.strip()[:40]
        return {
            "checkpointSummary": manual_checkpoint or "上次停留在教练讨论",
            "nextAction": f"继续讨论：{snippet}",
            "targetTab": "explainer",
            "derived": True,
        }
    fallback_title = (
        _clean_text(thread["title"])
        or _clean_text(thread["problem_statement"])
        or "当前学习线程"
    )
    return {
        "checkpointSummary": manual_checkpoint or f"待开始：{fallback_title[:40]}",
        "nextAction": f"进入「{fallback_title[:30]}」继续下一步",
        "targetTab": "explainer",
        "derived": True,
    }


def recovery_projection(
    summary: dict[str, Any], thread: Mapping[str, Any] | sqlite3.Row
) -> dict[str, Any]:
    """Merge a derived recovery checkpoint into a thread summary."""
    derived = derive_read_only_recovery_projection(thread)
    if derived["derived"]:
        if summary.get("checkpointSummary") is None:
            summary["checkpointSummary"] = derived["checkpointSummary"]
        if summary.get("nextAction") is None:
            summary["nextAction"] = derived["nextAction"]
    return summary


def continuity_projection(
    thread: sqlite3.Row, active_question: sqlite3.Row | None
) -> dict[str, Any]:
    """Project the preserved mainline position and the shelved question."""
    active = None
    if active_question is not None:
        active = {
            "checkpointId": active_question["id"],
            "question": active_question["learner_quote"],
            "mainlineCheckpointSummary": active_question["checkpoint_summary"],
            "mainlineNextAction": active_question["next_action"],
            "sequence": int(active_question["sequence"]),
            "createdAt": active_question["created_at"],
        }
    return {
        "mainline": {
            "checkpointSummary": thread["checkpoint_summary"],
            "nextAction": thread["next_action"],
        },
        "activeQuestion": active,
    }


def _source_snapshot(thread: sqlite3.Row) -> Mapping[str, Any] | None:
    return require_source(load_json(thread["source_json"], None))


def shelve_question(
    thread_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    expected_thread_revision: int,
    question: str,
) -> dict[str, Any]:
    """Record one shelved question while leaving the mainline untouched."""
    identifier = require_id(thread_id, what="学习线程标识")
    key = require_key(idempotency_key)
    expected = require_revision(
        expected_thread_revision, field="expectedThreadRevision"
    )
    quote = require_text(
        question,
        code="INVALID_STUDY_THREAD_INPUT",
        message="疑问不能为空。",
        max_length=MAX_QUOTE_LENGTH,
    )
    fingerprint = fingerprint_payload(
        {
            "op": COMMAND_SHELVE_QUESTION,
            "threadId": identifier,
            "expectedThreadRevision": expected,
            "question": quote,
        }
    )
    timestamp = now_iso()
    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            raise revision_conflict(thread)
        if (
            active_open_question(
                conn, identifier, closing_command=COMMAND_RETURN_TO_MAINLINE
            )
            is not None
        ):
            raise StudyThreadError(
                "ACTIVE_QUESTION_EXISTS",
                "当前已有一条搁置的疑问，请先回到主线再记录新的疑问。",
                409,
            )
        checkpoint = append_checkpoint_in_tx(
            conn,
            thread=thread,
            entry_kind="open_question",
            learner_quote=quote,
            source=_source_snapshot(thread),
            evidence_quote=None,
            checkpoint_summary=thread["checkpoint_summary"],
            next_action=thread["next_action"],
            note_id=None,
            note_revision=None,
            review_session_id=None,
            prompt_id=None,
            response_id=None,
            timestamp=timestamp,
        )
        updated = _update_thread_row(
            conn,
            thread_id=identifier,
            expected_revision=expected,
            updated_at=timestamp,
        )
        if updated != 1:
            raise revision_conflict(require_thread(conn, identifier))
        updated_thread = require_thread(conn, identifier)
        result = {
            "status": APPLIED,
            "checkpoint": checkpoint_dict(checkpoint),
            "thread": thread_dict(updated_thread),
            "continuityState": continuity_projection(updated_thread, checkpoint),
        }
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=COMMAND_SHELVE_QUESTION,
            fingerprint=fingerprint,
            result=result,
            timestamp=timestamp,
        )
        conn.commit()
    return result


def return_to_mainline(
    thread_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    expected_thread_revision: int,
    next_action: str | None = None,
) -> dict[str, Any]:
    """Leave the active shelved question and state the mainline next step."""
    identifier = require_id(thread_id, what="学习线程标识")
    key = require_key(idempotency_key)
    expected = require_revision(
        expected_thread_revision, field="expectedThreadRevision"
    )
    requested = optional_text(
        next_action,
        code="INVALID_STUDY_THREAD_INPUT",
        message="下一步不能为空。",
        max_length=MAX_SUMMARY_LENGTH,
    )
    fingerprint = fingerprint_payload(
        {
            "op": COMMAND_RETURN_TO_MAINLINE,
            "threadId": identifier,
            "expectedThreadRevision": expected,
            "nextAction": requested,
        }
    )
    timestamp = now_iso()
    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            raise revision_conflict(thread)
        active = active_open_question(
            conn, identifier, closing_command=COMMAND_RETURN_TO_MAINLINE
        )
        if active is None:
            raise StudyThreadError(
                "NO_ACTIVE_QUESTION",
                "当前没有搁置的疑问可以返回主线。",
                409,
            )
        action = requested if requested is not None else thread["next_action"]
        if action is None:
            raise StudyThreadError(
                "NEXT_ACTION_REQUIRED",
                "回到主线需要明确的下一步。",
                422,
            )
        checkpoint = append_checkpoint_in_tx(
            conn,
            thread=thread,
            entry_kind="next_action",
            learner_quote=None,
            source=_source_snapshot(thread),
            evidence_quote=None,
            checkpoint_summary=thread["checkpoint_summary"],
            next_action=action,
            note_id=None,
            note_revision=None,
            review_session_id=None,
            prompt_id=None,
            response_id=None,
            timestamp=timestamp,
        )
        action_change = (
            UNSET
            if requested is None or requested == thread["next_action"]
            else requested
        )
        updated = _update_thread_row(
            conn,
            thread_id=identifier,
            expected_revision=expected,
            updated_at=timestamp,
            next_action=action_change,
        )
        if updated != 1:
            raise revision_conflict(require_thread(conn, identifier))
        updated_thread = require_thread(conn, identifier)
        result = {
            "status": APPLIED,
            "checkpoint": checkpoint_dict(checkpoint),
            "thread": thread_dict(updated_thread),
            "continuityState": continuity_projection(updated_thread, None),
        }
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=COMMAND_RETURN_TO_MAINLINE,
            fingerprint=fingerprint,
            result=result,
            timestamp=timestamp,
        )
        conn.commit()
    return result


def wrap_up_thread(
    thread_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    expected_thread_revision: int,
    next_action: str,
    checkpoint_summary: str | None = None,
) -> dict[str, Any]:
    """Record a closing next step; the summary may be skipped and never gates."""
    identifier = require_id(thread_id, what="学习线程标识")
    key = require_key(idempotency_key)
    expected = require_revision(
        expected_thread_revision, field="expectedThreadRevision"
    )
    action = require_text(
        next_action,
        code="INVALID_STUDY_THREAD_INPUT",
        message="下一步不能为空。",
        max_length=MAX_SUMMARY_LENGTH,
    )
    summary = (
        None
        if isinstance(checkpoint_summary, str) and not checkpoint_summary.strip()
        else optional_text(
            checkpoint_summary,
            code="INVALID_STUDY_THREAD_INPUT",
            message="断点不能为空。",
            max_length=MAX_SUMMARY_LENGTH,
        )
    )
    fingerprint = fingerprint_payload(
        {
            "op": COMMAND_WRAP_UP_THREAD,
            "threadId": identifier,
            "expectedThreadRevision": expected,
            "nextAction": action,
            "checkpointSummary": summary,
        }
    )
    timestamp = now_iso()
    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            raise revision_conflict(thread)
        checkpoint = append_checkpoint_in_tx(
            conn,
            thread=thread,
            entry_kind="next_action",
            learner_quote=None,
            source=_source_snapshot(thread),
            evidence_quote=None,
            checkpoint_summary=summary,
            next_action=action,
            note_id=None,
            note_revision=None,
            review_session_id=None,
            prompt_id=None,
            response_id=None,
            timestamp=timestamp,
        )
        updated = _update_thread_row(
            conn,
            thread_id=identifier,
            expected_revision=expected,
            updated_at=timestamp,
            checkpoint_summary=UNSET if summary is None else summary,
            next_action=action,
        )
        if updated != 1:
            raise revision_conflict(require_thread(conn, identifier))
        updated_thread = require_thread(conn, identifier)
        result = {
            "status": APPLIED,
            "checkpoint": checkpoint_dict(checkpoint),
            "thread": thread_dict(updated_thread),
            "summarySkipped": summary is None,
            "continuityState": continuity_projection(
                updated_thread,
                active_open_question(
                    conn, identifier, closing_command=COMMAND_RETURN_TO_MAINLINE
                ),
            ),
        }
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=COMMAND_WRAP_UP_THREAD,
            fingerprint=fingerprint,
            result=result,
            timestamp=timestamp,
        )
        conn.commit()
    return result
