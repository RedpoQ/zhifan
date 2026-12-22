"""Learning Workspace candidate reads and explicit entry confirmation.

Candidate reads use the study-thread read-only connection and the pure
deterministic matcher. They write nothing. Confirmation delegates creation to
the existing study-thread command owner and entering an existing space to the
existing bundle read, so identity, notes, conversations and command receipts
keep one owner and no second fact store is introduced.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from app.services import (
    learning_workspace_matching as matching,
    study_thread_service as thread_service,
)
from app.services.study_thread_common import (
    REUSED,
    StudyThreadError,
    optional_text,
    readable_thread_connection,
    require_id,
    require_text,
    thread_dict,
)
from app.services.study_thread_scope import require_source
from app.storage.study_thread_repository import list_live_threads

MAX_CANDIDATE_LIMIT = 50
DEFAULT_CANDIDATE_LIMIT = 20
DECISION_CREATE = "create"
DECISION_ENTER = "enter"


def find_workspace_candidates(
    *,
    problem_statement: str,
    db_path: Path | str,
    title: str | None = None,
    source: Mapping[str, Any] | None = None,
    limit: int = DEFAULT_CANDIDATE_LIMIT,
) -> dict[str, Any]:
    """Read live threads and return deterministic candidates for this intent."""
    statement = require_text(
        problem_statement,
        code="INVALID_STUDY_THREAD_INPUT",
        message="课题不能为空。",
        max_length=thread_service.MAX_PROBLEM_LENGTH,
    )
    clean_title = optional_text(
        title,
        code="INVALID_STUDY_THREAD_INPUT",
        message="标题不能为空。",
        max_length=thread_service.MAX_TITLE_LENGTH,
    )
    normalized_source = require_source(source)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise StudyThreadError("INVALID_STUDY_THREAD_INPUT", "候选数量必须是正整数。")
    bounded = min(limit, MAX_CANDIDATE_LIMIT)
    with readable_thread_connection(db_path) as conn:
        candidates = [thread_dict(row) for row in list_live_threads(conn)]
    result = matching.match_workspace_candidates(
        title=clean_title,
        problem_statement=statement,
        source=normalized_source,
        candidates=candidates,
        limit=bounded,
    )
    result["intent"] = {
        "title": clean_title,
        "problemStatement": statement,
        "sourceRef": normalized_source,
    }
    return result


def confirm_workspace_entry(
    *,
    db_path: Path | str,
    confirmed: bool,
    decision: Literal["create", "enter"],
    idempotency_key: str | None = None,
    thread_id: str | None = None,
    problem_statement: str | None = None,
    title: str | None = None,
    source: Mapping[str, Any] | None = None,
    note_id: str | None = None,
) -> dict[str, Any]:
    """Apply an explicit choice: create through the owner or enter an existing id."""
    if confirmed is not True:
        raise StudyThreadError(
            "CONFIRMATION_REQUIRED", "进入或创建学习空间需要用户显式确认。", 422
        )
    if decision == DECISION_CREATE:
        if thread_id is not None:
            raise StudyThreadError(
                "INVALID_STUDY_THREAD_INPUT", "创建新空间时不能指定既有空间标识。"
            )
        if idempotency_key is None:
            raise StudyThreadError("INVALID_IDEMPOTENCY_KEY", "幂等标识不能为空。")
        result = thread_service.create_thread(
            problem_statement="" if problem_statement is None else problem_statement,
            db_path=db_path,
            idempotency_key=idempotency_key,
            title=title,
            source=source,
            note_id=note_id,
        )
        return {
            "decision": DECISION_CREATE,
            "status": result["status"],
            "bundle": result["bundle"],
        }
    if decision == DECISION_ENTER:
        if any(
            value is not None
            for value in (problem_statement, title, source, note_id)
        ):
            raise StudyThreadError(
                "INVALID_STUDY_THREAD_INPUT", "进入既有空间时只接受空间标识。"
            )
        if thread_id is None:
            raise StudyThreadError(
                "INVALID_STUDY_THREAD_INPUT", "进入既有空间需要空间标识。"
            )
        identifier = require_id(thread_id, what="学习空间标识")
        return {
            "decision": DECISION_ENTER,
            "status": REUSED,
            "bundle": thread_service.get_thread_bundle(identifier, db_path=db_path),
        }
    raise StudyThreadError(
        "INVALID_STUDY_THREAD_INPUT", "确认动作必须是创建或进入既有空间。"
    )
