"""Study threads: one piece of work the learner carries across sessions.

Boundary (``docs/architecture/STUDY_THREAD_V1_HANDOFF.md``):

* a thread owns **pointers and confirmations**, never a second copy of content:
  the artifact body stays in ``note_service``, the source stays in the document
  tables, the challenge prompt and answer stay in ``review_session_service`` and
  the conversation stays in the agent store;
* every command owns **one** SQLite transaction. Cross-owner writes reuse the
  composable entry points (``create_note_in_tx``, ``update_note_in_tx``,
  ``create_session_in_tx``, ``record_prompt_in_tx``, ``record_hint_in_tx``,
  ``record_response_in_tx``, ``create_conversation_in_tx``) and never open a
  nested transaction;
* retries are answered by a **command receipt** written in the same transaction:
  same key + same normalized payload replays the committed answer, same key +
  different payload is ``IDEMPOTENCY_CONFLICT``. Versioned commands also carry
  ``expectedThreadRevision`` / ``expectedNoteRevision`` and report
  ``REVISION_CONFLICT`` with the current revision;
* **one open challenge per thread.** A challenge is a real Review session +
  prompt; a free-text answer has no frozen rubric, so its formal judgement is
  ``unknown`` / ``not_judged`` / ``no_frozen_rubric``. A challenge may instead
  bind a stored ``Question`` from the thread's own source unit: the option set is
  frozen (options only) at creation, the answer owner judges the submission in
  the same transaction as the single Attempt and the hint fact, and the verdict
  is persisted with the answer. A model prompt never produces a formal standard.
  Hint usage is read from the Review hints recorded *before* the answer, in the
  same transaction as the answer. A model comment is optional, separate and
  retriable by response id;
* reads are pure: no migration, no write, no model call. They stay usable when
  the artifact note or the source has moved on, and the bundle says so through
  nested ``artifactNoteState`` / ``sourceState``.

All SQL lives in ``app/storage/study_thread_repository.py`` (G10: the API layer
never imports this module's storage details).
"""
from __future__ import annotations

import base64
import binascii
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from app.models.choice_criterion import (
    choice_criterion,
    choice_instrument,
    instrument_from_metadata,
    instrument_metadata,
)
from app.models.question_delivery import (
    LearnerTextContractError,
    is_independent_text_stem,
    learner_text_contract,
)
from app.models.question_types import normalize_question_type
from app.services import activity_service
from app.services import answer_service
from app.services import fsrs_card_service
from app.services import note_service
from app.services import question_service
from app.services import review_session_service
from app.services.agent_store_sqlite import create_conversation_in_tx
from app.services.note_service import NoteError
from app.services.review_session_service import ReviewSessionError
from app.storage import database as storage_database
from app.storage.database import (
    connection,
    get_readonly_connection,
)
from app.storage.repositories import (
    get_answer_attempt,
    get_learning_unit,
    get_question,
    list_questions,
)
from app.storage.review_session_repository import (
    get_prompt,
    list_hints,
    list_schedules,
)
from app.storage.study_thread_repository import (
    UNSET,
    find_active_challenge,
    find_active_pack_receipt,
    find_challenge_by_prompt,
    find_receipt,
    get_challenge,
    get_thread as _get_thread_row,
    insert_challenge,
    insert_checkpoint,
    insert_receipt,
    insert_thread,
    list_challenges,
    list_checkpoints,
    list_practice_pack_submission_receipts,
    list_threads as _list_thread_rows,
    next_challenge_sequence,
    next_checkpoint_sequence,
    update_challenge_state,
    update_thread as _update_thread_row,
)

APPLIED = "applied"
ALREADY_APPLIED = "already_applied"
REUSED = "reused"

#: What one confirmed step in the thread's history can be. Mirrors migration 0020.
ENTRY_KINDS: tuple[str, ...] = (
    "learning_record",
    "open_question",
    "correction",
    "next_action",
    "challenge_result",
)

#: ``new_condition`` is the handoff's "生成新情境" alias for a model challenge.
SERVICE_MODES: tuple[str, ...] = ("manual", "model", "new_condition")

MAX_ID_LENGTH = 200
MAX_TITLE_LENGTH = 200
MAX_PROBLEM_LENGTH = 4000
MAX_QUOTE_LENGTH = 8000
MAX_EVIDENCE_LENGTH = 4000
MAX_SUMMARY_LENGTH = 2000
MAX_PROMPT_LENGTH = 8000
MAX_ANSWER_LENGTH = 20000
MAX_NOTE_APPEND_LENGTH = 20000

DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200
DEFAULT_CHECKPOINT_LIMIT = 20
MAX_CHECKPOINT_LIMIT = 100

#: Structured practice pack (BA-3). One pack per thread + chapter identity +
#: document revision; a cache hit is permanent and is not invalidated by an
#: ordinary note edit (the coordinator's cache contract).
PACK_COMMAND = "generate_structured_practice_pack"
PACK_KIND_TRUE_FALSE = "true_false"
PACK_KIND_SINGLE_CHOICE = "single_choice"
PACK_KINDS: tuple[str, ...] = (PACK_KIND_TRUE_FALSE, PACK_KIND_SINGLE_CHOICE)
PACK_TRUE_LABEL = "正确"
PACK_FALSE_LABEL = "错误"
MAX_PACK_HINT_CHARS = 800
MAX_PACK_PROMPT_CHARS = 800
MAX_PACK_OPTION_LABEL_CHARS = 400
MAX_PACK_EXPLANATION_CHARS = 1200
MAX_PACK_TAKEAWAY_CHARS = 800
MAX_PACK_SOURCE_CHARS = 6000
MAX_PACK_NOTE_CHARS = 2200

#: Source identity: the exact document location a thread was opened against.
SOURCE_FIELDS: tuple[str, ...] = (
    "documentId",
    "learningUnitId",
    "chunkId",
    "contentRevisionId",
)

#: A free-text answer has no frozen criterion set. The server says so instead of
#: inventing a score; ``capabilityStatus`` is the client-facing sibling key.
NO_RUBRIC_JUDGEMENT: dict[str, Any] = {
    "result": "unknown",
    "source": "not_judged",
    "reason": "no_frozen_rubric",
    "capabilityStatus": "unverified",
}

#: The results a criterion actually produced (as opposed to "nothing measured").
JUDGED_RESULTS: tuple[str, ...] = ("correct", "partial", "wrong")

#: The stable parts of a stored verdict. ``attemptId`` is the one Attempt the
#: answer owner wrote in the same transaction; ``reason`` states why a submission
#: could not be judged instead of inventing a score.
JUDGEMENT_FIELDS: tuple[str, ...] = (
    "result",
    "source",
    "reason",
    "capabilityStatus",
    "attemptId",
    "weaknessItemId",
    "weaknessEvidence",
    "missingPoints",
    "errorReason",
)


class StudyThreadError(ValueError):
    """Domain error carrying a frozen contract code and an HTTP status."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 422,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.status = status
        self.details = dict(details or {})
        super().__init__(message)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def default_db_path() -> Path:
    return storage_database.get_default_database_path()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _fingerprint(payload: Mapping[str, Any]) -> str:
    import hashlib

    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _is_migration_gap(exc: sqlite3.Error) -> bool:
    text = str(exc).lower()
    return "no such table" in text or "unable to open database file" in text


@contextmanager
def _writable(db_path: Path | str):
    try:
        with connection(Path(db_path)) as conn:
            yield conn
    except StudyThreadError:
        raise
    except NoteError as exc:
        raise StudyThreadError(
            exc.code, str(exc), exc.status, details=exc.details
        ) from exc
    except ReviewSessionError as exc:
        raise StudyThreadError(exc.code, str(exc), exc.status) from exc
    except sqlite3.Error as exc:
        if _is_migration_gap(exc):
            raise StudyThreadError(
                "MIGRATION_REQUIRED",
                "数据库尚未初始化或需要迁移，学习线程暂不可用。",
                503,
            ) from exc
        raise


@contextmanager
def _readable(db_path: Path | str):
    conn = get_readonly_connection(Path(db_path))
    try:
        conn.execute("BEGIN;")
        yield conn
    except StudyThreadError:
        raise
    except sqlite3.Error as exc:
        if _is_migration_gap(exc):
            raise StudyThreadError(
                "MIGRATION_REQUIRED",
                "数据库尚未初始化或需要迁移，学习线程暂不可用。",
                503,
            ) from exc
        raise
    finally:
        conn.close()


def _require_text(
    value: object,
    *,
    code: str,
    message: str,
    max_length: int | None = None,
) -> str:
    if not isinstance(value, str):
        raise StudyThreadError(code, message)
    text = value.strip()
    if not text:
        raise StudyThreadError(code, message)
    if max_length is not None and len(text) > max_length:
        raise StudyThreadError(code, f"{message}（最多 {max_length} 字）。")
    return text


def _optional_text(value: object, *, code: str, message: str, max_length: int) -> str | None:
    if value is None:
        return None
    return _require_text(value, code=code, message=message, max_length=max_length)


def _require_id(value: object, *, what: str = "标识") -> str:
    text = _require_text(value, code="INVALID_STUDY_THREAD_INPUT", message=f"{what}不能为空。")
    if len(text) > MAX_ID_LENGTH:
        raise StudyThreadError("INVALID_STUDY_THREAD_INPUT", f"{what}过长。")
    return text


def _require_key(value: object) -> str:
    return _require_text(
        value,
        code="INVALID_IDEMPOTENCY_KEY",
        message="幂等标识不能为空。",
        max_length=MAX_ID_LENGTH,
    )


def _require_revision(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise StudyThreadError("INVALID_STUDY_THREAD_INPUT", f"{field} 必须是正整数。")
    return value


def _require_source(value: object) -> dict[str, Any] | None:
    """Validate a source identity; ``None`` is the explicit "no source"."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise StudyThreadError("INVALID_SOURCE_REF", "资料定位必须是一个对象。")
    unknown = sorted(set(value) - set(SOURCE_FIELDS))
    if unknown:
        raise StudyThreadError(
            "INVALID_SOURCE_REF", f"资料定位包含未知字段：{', '.join(unknown)}。"
        )
    normalized: dict[str, Any] = {}
    for key in ("documentId", "learningUnitId"):
        normalized[key] = _require_text(
            value.get(key),
            code="INVALID_SOURCE_REF",
            message=f"资料定位缺少必填字段：{key}。",
            max_length=MAX_ID_LENGTH,
        )
    for key in ("chunkId", "contentRevisionId"):
        if key in value and value[key] is not None:
            normalized[key] = _require_text(
                value[key],
                code="INVALID_SOURCE_REF",
                message=f"资料定位字段 {key} 不能为空。",
                max_length=MAX_ID_LENGTH,
            )
    return normalized


def _source_json(source: Mapping[str, Any] | None) -> str | None:
    if source is None:
        return None
    return json.dumps(dict(source), ensure_ascii=False, sort_keys=True)


def _load_json(text: str | None, fallback: Any) -> Any:
    if text is None:
        return fallback
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return fallback


def _unit_chunk_ids(unit: sqlite3.Row) -> set[str]:
    refs = _load_json(unit["source_refs_json"], [])
    if not isinstance(refs, list):
        return set()
    return {
        str(item["chunkId"])
        for item in refs
        if isinstance(item, Mapping) and item.get("chunkId") is not None
    }


def _source_status(
    conn: sqlite3.Connection, source: Mapping[str, Any] | None
) -> tuple[str, str | None]:
    """``(status, detail)`` for a stored source pointer.

    ``none``      no source was ever bound;
    ``missing``   the document itself is gone;
    ``unlocatable`` the document exists but the unit/chunk/revision no longer
                    matches, so the historical location cannot be opened;
    ``ready``     the pointer still resolves.
    """
    if source is None:
        return "none", None
    document_id = str(source.get("documentId") or "")
    unit_id = str(source.get("learningUnitId") or "")
    current_revision = conn.execute(
        "SELECT current_content_revision_id FROM documents WHERE id = ?",
        (document_id,),
    ).fetchone()
    if current_revision is None:
        return "missing", "document_not_found"
    unit = get_learning_unit(conn, unit_id)
    if unit is None or unit["document_id"] != document_id:
        return "unlocatable", "learning_unit_not_in_document"
    chunk_id = source.get("chunkId")
    if chunk_id is not None:
        chunk = conn.execute(
            "SELECT 1 FROM chunks WHERE id = ? AND document_id = ?;",
            (str(chunk_id), document_id),
        ).fetchone()
        if chunk is None:
            return "unlocatable", "chunk_not_in_document"
        if str(chunk_id) not in _unit_chunk_ids(unit):
            return "unlocatable", "chunk_not_in_learning_unit"
    frozen_revision = source.get("contentRevisionId")
    if frozen_revision is not None:
        if str(frozen_revision) != str(current_revision[0]):
            return "unlocatable", "document_revision_changed"
        if unit["content_revision_id"] is not None and str(
            frozen_revision
        ) != str(unit["content_revision_id"]):
            return "unlocatable", "learning_unit_revision_changed"
    elif unit["content_revision_id"] is not None and str(
        unit["content_revision_id"]
    ) != str(current_revision[0]):
        # A legacy pointer without a frozen revision cannot prove which version
        # it meant once the document has been reprocessed.
        return "unlocatable", "document_revision_changed"
    return "ready", None


def _freeze_source(
    conn: sqlite3.Connection, source: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """Validate a *new* binding and freeze its content revision.

    A chunk must be named by the selected learning unit's own ``source_refs``;
    "same document" is not enough, because a chunk from another section would
    silently point the thread at the wrong place. When the caller omits the
    revision, the server records the one it actually resolved instead of leaving
    an unversioned pointer that a later reprocess could reinterpret.
    """
    if source is None:
        return None
    normalized = dict(source)
    document_id = str(normalized["documentId"])
    unit_id = str(normalized["learningUnitId"])
    document = conn.execute(
        "SELECT current_content_revision_id FROM documents WHERE id = ?",
        (document_id,),
    ).fetchone()
    if document is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "资料不存在。", 404)
    unit = get_learning_unit(conn, unit_id)
    if unit is None or unit["document_id"] != document_id:
        raise StudyThreadError(
            "RESOURCE_NOT_FOUND", "学习单元不属于该资料。", 404
        )
    chunk_id = normalized.get("chunkId")
    if chunk_id is not None and str(chunk_id) not in _unit_chunk_ids(unit):
        raise StudyThreadError(
            "INVALID_SOURCE_REF",
            "所选段落不属于该学习单元，请重新选择原文位置。",
            422,
            details={"detail": "chunk_not_in_learning_unit"},
        )
    if normalized.get("contentRevisionId") is None:
        inferred = unit["content_revision_id"] or document["current_content_revision_id"]
        if inferred is None:
            raise StudyThreadError(
                "INVALID_SOURCE_REF", "该资料还没有可冻结的内容版本。", 422
            )
        normalized["contentRevisionId"] = str(inferred)
    status, detail = _source_status(conn, normalized)
    if status == "missing":
        raise StudyThreadError("RESOURCE_NOT_FOUND", "资料不存在。", 404)
    if status == "unlocatable":
        raise StudyThreadError(
            "INVALID_SOURCE_REF",
            "资料定位已失效，请重新选择原文位置。",
            422,
            details={"status": status, "detail": detail},
        )
    return normalized


# ---------------------------------------------------------------------------
# Row -> payload
# ---------------------------------------------------------------------------


def _thread_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "problemStatement": row["problem_statement"],
        "checkpointSummary": row["checkpoint_summary"],
        "nextAction": row["next_action"],
        "revision": int(row["revision"]),
        "sourceRef": _load_json(row["source_json"], None),
        "noteId": row["note_id"],
        "conversationId": row["conversation_id"],
        "reviewSessionId": row["review_session_id"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _checkpoint_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "threadId": row["thread_id"],
        "sequence": int(row["sequence"]),
        "entryKind": row["entry_kind"],
        "learnerQuote": row["learner_quote"],
        "source": _load_json(row["source_json"], None),
        "evidenceQuote": row["evidence_quote"],
        "checkpointSummary": row["checkpoint_summary"],
        "nextAction": row["next_action"],
        "noteId": row["note_id"],
        "noteRevision": row["note_revision"],
        "reviewSessionId": row["review_session_id"],
        "promptId": row["prompt_id"],
        "responseId": row["response_id"],
        "createdAt": row["created_at"],
    }


def _row_field(row: sqlite3.Row, name: str) -> Any:
    """One column value, or ``None`` for a row read before a later migration."""

    return row[name] if name in row.keys() else None


def _challenge_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    prompt = get_prompt(conn, str(row["prompt_id"]))
    instrument = instrument_from_metadata(
        _load_json(_row_field(row, "practice_instrument_json"), None)
    )
    return {
        "id": row["id"],
        "threadId": row["thread_id"],
        "reviewSessionId": row["review_session_id"],
        "promptId": row["prompt_id"],
        "promptBody": None if prompt is None else prompt["body"],
        "interaction": None if prompt is None else prompt["interaction"],
        "origin": None if prompt is None else prompt["origin"],
        "mode": row["mode"],
        "state": row["state"],
        "targetSource": _load_json(row["target_source_json"], None),
        # The frozen pre-answer binding: which stored question this challenge
        # exercises and the option set the learner was shown. Options only - the
        # correct keys never leave the server before the answer is saved.
        "practiceQuestionId": _row_field(row, "practice_question_id"),
        "practiceChoice": (
            None if instrument is None else instrument_metadata(instrument)
        ),
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _judgement_for(challenge: sqlite3.Row) -> dict[str, Any]:
    """The formal judgement this saved challenge can honestly carry.

    One function for the submit receipt, ``GET …/challenges/{id}``, the bundle's
    ``latestSubmission`` and the HTML/OpenUI export: they all read the verdict
    that was written *with* the answer instead of re-judging it. A challenge with
    no bound question (or a row saved before the binding existed) keeps the
    honest ``not_judged`` / ``no_frozen_rubric`` answer - the model never writes a
    formal standard.
    """

    stored = _load_json(_row_field(challenge, "judgement_json"), None)
    if not isinstance(stored, dict):
        return dict(NO_RUBRIC_JUDGEMENT)
    judgement = {field: stored.get(field) for field in JUDGEMENT_FIELDS}
    if judgement["result"] not in JUDGED_RESULTS and judgement["result"] != "unknown":
        return dict(NO_RUBRIC_JUDGEMENT)
    if judgement["source"] not in ("app_judged", "not_judged"):
        return dict(NO_RUBRIC_JUDGEMENT)
    if judgement["source"] == "not_judged" and judgement["result"] != "unknown":
        return dict(NO_RUBRIC_JUDGEMENT)
    if not isinstance(judgement["missingPoints"], list):
        judgement["missingPoints"] = []
    if judgement["source"] == "not_judged":
        judgement["capabilityStatus"] = "unverified"
    elif not judgement["capabilityStatus"]:
        judgement["capabilityStatus"] = (
            "verified" if judgement["result"] in JUDGED_RESULTS else "unverified"
        )
    return judgement


def _saved_submission(
    conn: sqlite3.Connection, thread: sqlite3.Row, challenge: sqlite3.Row
) -> dict[str, Any] | None:
    """One saved answer with the facts recorded *with* it (the shared snapshot).

    This is the single projection the submit receipt, ``GET …/challenges/{id}``,
    the bundle's ``latestSubmission`` and the optional model commentary all read.
    ``hintUsed`` is the fact stored on the answer row (hints seen *before* it was
    saved), not "hints that exist now"; the current hint list travels separately.
    """

    prompt_id = str(challenge["prompt_id"])
    prompt = get_prompt(conn, prompt_id)
    session = review_session_service.get_session_in_tx(
        conn, str(challenge["review_session_id"]), include_records=True
    )
    responses = [
        row
        for row in session.get("records", {}).get("responses", [])
        if row["promptId"] == prompt_id
    ]
    if not responses:
        return None
    # Concurrency accepts only the first formal submission; that is the answer.
    response = responses[0]
    hints = [
        {
            "id": row["id"],
            "body": row["body"],
            "level": row["level"],
            "revealedAt": row["revealed_at"],
        }
        for row in list_hints(conn, str(challenge["review_session_id"]))
        if row["prompt_id"] == prompt_id
    ]
    interaction = None if prompt is None else prompt["interaction"]
    judgement = _judgement_for(challenge)
    # 选项集与所选 key 都取自「冻结绑定 + 同一条作答」：页面事实、OpenUI 卡片和
    # 单页 HTML 导出读同一份投影，不在任何一侧重新推导选项。
    frozen_choice = instrument_from_metadata(
        _load_json(_row_field(challenge, "practice_instrument_json"), None)
    )
    return {
        "threadId": thread["id"],
        "challengeId": challenge["id"],
        "reviewSessionId": challenge["review_session_id"],
        "promptId": prompt_id,
        "promptBody": None if prompt is None else prompt["body"],
        "interaction": interaction,
        "challengeState": challenge["state"],
        "submittedAt": response["occurredAt"],
        "response": response,
        "answerText": response["body"],
        "responseId": response["id"],
        "hintUsed": bool(response["hintUsed"]),
        "hints": hints,
        "formalJudgement": judgement,
        "practiceChoice": (
            None if frozen_choice is None else instrument_metadata(frozen_choice)
        ),
        "selectedOptionKeys": _recorded_option_keys(conn, judgement),
        # Only commentary attached to *this* saved answer; a stale feedback on an
        # earlier answer of the same prompt can never be shown as this one's.
        "feedbacks": list(response.get("feedbacks") or ()),
    }


def _recorded_option_keys(
    conn: sqlite3.Connection, judgement: Mapping[str, Any]
) -> list[str] | None:
    """The option keys recorded *with* this answer, or ``None`` for free text.

    The keys live in the Attempt payload written by the Answer owner; the
    judgement only carries its id. A row saved before the binding existed has no
    attempt (or no keys) and stays ``None`` rather than guessing from the text.
    """

    attempt_id = judgement.get("attemptId")
    if not isinstance(attempt_id, str) or not attempt_id.strip():
        return None
    attempt = get_answer_attempt(conn, attempt_id.strip())
    if attempt is None:
        return None
    payload = _load_json(_row_field(attempt, "answer_payload_json"), None)
    if not isinstance(payload, Mapping):
        return None
    raw = payload.get("selectedOptionKeys")
    if not isinstance(raw, list):
        return None
    keys = [item.strip() for item in raw if isinstance(item, str) and item.strip()]
    return keys or None


def _latest_submission(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> dict[str, Any] | None:
    """The thread's most recent saved answer, so a reload restores the snapshot."""

    for challenge in list_challenges(conn, str(thread["id"])):
        snapshot = _saved_submission(conn, thread, challenge)
        if snapshot is not None:
            return snapshot
    return None


def _schedule_projection(conn: sqlite3.Connection, thread: sqlite3.Row) -> dict[str, Any] | None:
    session_id = thread["review_session_id"]
    if session_id is None:
        return None
    rows = list_schedules(conn, session_id=str(session_id), limit=1)
    if not rows:
        return None
    row = rows[0]
    return {"scheduleId": row["id"], "dueAt": row["due_at"], "state": row["state"]}


def _bundle(
    conn: sqlite3.Connection, thread: sqlite3.Row, *, checkpoint_limit: int
) -> dict[str, Any]:
    note = (
        None
        if thread["note_id"] is None
        else note_service.get_note_in_tx(conn, str(thread["note_id"]))
    )
    if thread["note_id"] is None or note is None:
        artifact_state = {"status": "missing", "note": None}
    elif note["deletedAt"] is not None:
        artifact_state = {"status": "deleted", "note": note}
    else:
        artifact_state = {"status": "ready", "note": note}

    source = _load_json(thread["source_json"], None)
    source_state_name, source_detail = _source_status(conn, source)
    source_state = {
        "status": source_state_name,
        "source": source,
        "detail": source_detail,
    }

    return {
        "thread": _thread_dict(thread),
        "artifactNoteState": artifact_state,
        "sourceState": source_state,
        "checkpoints": [
            _checkpoint_dict(row)
            for row in list_checkpoints(conn, str(thread["id"]), limit=checkpoint_limit)
        ],
        "activeChallenge": (
            None
            if (active := find_active_challenge(conn, str(thread["id"]))) is None
            else _challenge_dict(conn, active)
        ),
        # Kept separate from ``activeChallenge``: after submission the prompt is no
        # longer open, but the answer/facts must still restore (and export).
        "latestSubmission": _latest_submission(conn, thread),
        "schedule": _schedule_projection(conn, thread),
        **(_due_review_for_thread(conn, thread, now=_now())),
    }


def _encode_cursor(thread: sqlite3.Row) -> str:
    raw = json.dumps(
        {"updatedAt": thread["updated_at"], "id": thread["id"]},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_cursor(cursor: str | None) -> tuple[str | None, str | None]:
    if cursor is None:
        return None, None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        payload = json.loads(raw.decode("utf-8"))
        updated_at = payload["updatedAt"]
        identifier = payload["id"]
    except (KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise StudyThreadError("INVALID_CURSOR", "分页游标无效，请重新加载列表。") from exc
    if not isinstance(updated_at, str) or not isinstance(identifier, str):
        raise StudyThreadError("INVALID_CURSOR", "分页游标无效，请重新加载列表。")
    return updated_at, identifier


# ---------------------------------------------------------------------------
# Receipts
# ---------------------------------------------------------------------------


def _replay(
    conn: sqlite3.Connection, key: str, fingerprint: str
) -> dict[str, Any] | None:
    row = find_receipt(conn, key)
    if row is None:
        return None
    if row["request_fingerprint"] != fingerprint:
        raise StudyThreadError(
            "IDEMPOTENCY_CONFLICT",
            "同一幂等键已被用于不同内容，请改用新的请求标识。",
            409,
            details={"threadId": row["thread_id"]},
        )
    result = json.loads(row["result_json"])
    result["status"] = ALREADY_APPLIED
    return result


def _store_receipt(
    conn: sqlite3.Connection,
    *,
    key: str,
    thread_id: str,
    command: str,
    fingerprint: str,
    result: Mapping[str, Any],
    timestamp: str,
) -> None:
    insert_receipt(
        conn,
        idempotency_key=key,
        thread_id=thread_id,
        command=command,
        request_fingerprint=fingerprint,
        result_json=json.dumps(dict(result), ensure_ascii=False, sort_keys=True),
        created_at=timestamp,
    )


def _require_thread(conn: sqlite3.Connection, thread_id: str) -> sqlite3.Row:
    row = _get_thread_row(conn, thread_id)
    if row is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "学习线程不存在。", 404)
    return row


def _conflict(row: sqlite3.Row) -> StudyThreadError:
    return StudyThreadError(
        "REVISION_CONFLICT",
        "学习线程已在别处更新，请重新读取后再试。",
        409,
        details={
            "threadId": row["id"],
            "currentRevision": int(row["revision"]),
            "thread": _thread_dict(row),
        },
    )


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def list_threads(
    *,
    db_path: Path | str,
    limit: int = DEFAULT_LIST_LIMIT,
    cursor: str | None = None,
) -> dict[str, Any]:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise StudyThreadError("INVALID_STUDY_THREAD_INPUT", "分页数量必须是正整数。")
    bounded = min(limit, MAX_LIST_LIMIT)
    before_updated_at, before_id = _decode_cursor(cursor)
    with _readable(db_path) as conn:
        rows = _list_thread_rows(
            conn,
            limit=bounded + 1,
            before_updated_at=before_updated_at,
            before_id=before_id,
        )
        has_more = len(rows) > bounded
        visible = rows[:bounded]
        threads = []
        now = _now()
        for row in visible:
            summary = _thread_dict(row)
            summary["schedule"] = _schedule_projection(conn, row)
            due = _due_review_for_thread(conn, row, now=now)
            summary["dueReviewCount"] = due["dueReviewCount"]
            summary["dueItems"] = due["dueItems"]
            summary["nextDueAt"] = due["nextDueAt"]
            threads.append(summary)
    return {
        "threads": threads,
        "nextCursor": _encode_cursor(visible[-1]) if has_more and visible else None,
    }


def get_thread_bundle(
    thread_id: str,
    *,
    db_path: Path | str,
    checkpoint_limit: int = DEFAULT_CHECKPOINT_LIMIT,
) -> dict[str, Any]:
    identifier = _require_id(thread_id, what="学习线程标识")
    if (
        isinstance(checkpoint_limit, bool)
        or not isinstance(checkpoint_limit, int)
        or checkpoint_limit < 1
    ):
        raise StudyThreadError("INVALID_STUDY_THREAD_INPUT", "经过条数必须是正整数。")
    bounded = min(checkpoint_limit, MAX_CHECKPOINT_LIMIT)
    with _readable(db_path) as conn:
        row = _get_thread_row(conn, identifier)
        if row is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "学习线程不存在。", 404)
        return _bundle(conn, row, checkpoint_limit=bounded)


def get_challenge_submission(
    thread_id: str, prompt_id: str, *, db_path: Path | str
) -> dict[str, Any]:
    """Read-only copy of one saved challenge answer: the shared answer snapshot.

    ``submit`` returns the same shape, ``GET …/challenges/{prompt_id}`` serves it
    again, the bundle carries the newest one as ``latestSubmission`` and the model
    commentary is written against its ``responseId``. That is what lets the
    workspace UI, the OpenUI card and the exported HTML read one snapshot instead
    of three re-derivations. It never writes and never calls a model.
    """
    identifier = _require_id(thread_id, what="学习线程标识")
    prompt = _require_id(prompt_id, what="题目标识")
    with _readable(db_path) as conn:
        thread = _get_thread_row(conn, identifier)
        if thread is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "学习线程不存在。", 404)
        challenge = find_challenge_by_prompt(conn, identifier, prompt)
        if challenge is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "该线程没有这道演练题。", 404)
        snapshot = _saved_submission(conn, thread, challenge)
        if snapshot is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "这道题还没有已保存的作答。", 404)
        note = (
            None
            if thread["note_id"] is None
            else note_service.get_note_in_tx(conn, str(thread["note_id"]))
        )
        snapshot["workspaceContext"] = {
            "threadRevision": int(thread["revision"]),
            "noteId": None if note is None else note["id"],
            "noteRevision": None if note is None else note["revision"],
            "sourceRef": _load_json(thread["source_json"], None),
        }
        return snapshot


def list_practice_questions(thread_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """The stored standards this thread may bind, read-only.

    A thread can only bind a question from the learning unit it was opened
    against, so the list is scoped by the thread's own source pointer. Each row
    ships pre-answer facts only - the stem, the interaction mode and the declared
    options - never a correct key. ``judgeable`` says honestly whether a formal
    verdict exists at all; a question without a usable criterion is still listed
    (the learner may want the prompt) but can only be recorded, not scored.
    """

    identifier = _require_id(thread_id, what="学习线程标识")
    with _readable(db_path) as conn:
        thread = _require_thread(conn, identifier)
        source = _load_json(thread["source_json"], None)
        unit_id = None if source is None else source.get("learningUnitId")
        if unit_id is None:
            return {
                "threadId": identifier,
                "learningUnitId": None,
                "sourceStatus": "none",
                "reason": "thread_has_no_source_unit",
                "questions": [],
            }
        status, detail = _source_status(conn, source)
        if status != "ready":
            return {
                "threadId": identifier,
                "learningUnitId": str(unit_id),
                "sourceStatus": status,
                "reason": status,
                "detail": detail,
                "questions": [],
            }
        rows = list_questions(conn, str(unit_id))

    questions: list[dict[str, Any]] = []
    for row in rows:
        criterion = choice_criterion(row)
        instrument = None if criterion is None else criterion.instrument
        contract = learner_text_contract(row)
        judgeable = instrument is not None or contract is not None
        questions.append(
            {
                "questionId": row["id"],
                "stem": str(row["stem"] or ""),
                "questionType": normalize_question_type(row["type"]),
                "interactionMode": (
                    instrument.interaction_mode if instrument is not None else "text"
                ),
                "options": (
                    []
                    if instrument is None
                    else instrument_metadata(instrument)["options"]
                ),
                "judgeable": judgeable,
                "reason": None if judgeable else "no_frozen_rubric",
            }
        )
    return {
        "threadId": identifier,
        "learningUnitId": str(unit_id),
        "sourceStatus": status,
        "reason": None,
        "questions": questions,
    }


# ---------------------------------------------------------------------------
# Create / update
# ---------------------------------------------------------------------------


def _note_title(title: str | None, problem_statement: str) -> str:
    if title is not None:
        return title
    preview = problem_statement.strip().splitlines()[0]
    return preview[:40] or "学习线程"


def create_thread(
    *,
    problem_statement: str,
    db_path: Path | str,
    idempotency_key: str,
    title: str | None = None,
    source: Mapping[str, Any] | None = None,
    note_id: str | None = None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    statement = _require_text(
        problem_statement,
        code="INVALID_STUDY_THREAD_INPUT",
        message="课题不能为空。",
        max_length=MAX_PROBLEM_LENGTH,
    )
    clean_title = _optional_text(
        title,
        code="INVALID_STUDY_THREAD_INPUT",
        message="标题不能为空。",
        max_length=MAX_TITLE_LENGTH,
    )
    key = _require_key(idempotency_key)
    normalized_source = _require_source(source)
    requested_note = None if note_id is None else _require_id(note_id, what="笔记标识")
    requested_thread = None if thread_id is None else _require_id(thread_id, what="学习线程标识")
    fingerprint = _fingerprint(
        {
            "op": "create_thread",
            "threadId": requested_thread,
            "problemStatement": statement,
            "title": clean_title,
            "sourceRef": normalized_source,
            "noteId": requested_note,
        }
    )
    identifier = requested_thread or f"thread-{uuid.uuid4().hex}"
    conversation_id = f"conversation-{uuid.uuid4().hex}"
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = _replay(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        if _get_thread_row(conn, identifier) is not None:
            raise StudyThreadError(
                "IDEMPOTENCY_CONFLICT",
                "学习线程标识已存在，请改用新的标识。",
                409,
                details={"threadId": identifier},
            )
        frozen_source = _freeze_source(conn, normalized_source)
        if requested_note is not None:
            existing = note_service.get_note_in_tx(conn, requested_note)
            if existing is None or existing["deletedAt"] is not None:
                raise StudyThreadError("RESOURCE_NOT_FOUND", "笔记不存在或已删除。", 404)
            artifact_note_id = existing["id"]
        else:
            created_note = note_service.create_note_in_tx(
                conn,
                title=_note_title(clean_title, statement),
                body_markdown="",
                timestamp=timestamp,
            )
            artifact_note_id = created_note["note"]["id"]
        create_conversation_in_tx(
            conn,
            conversation_id=conversation_id,
            title=_note_title(clean_title, statement),
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_thread(
            conn,
            id=identifier,
            title=clean_title,
            problem_statement=statement,
            revision=1,
            source_json=_source_json(frozen_source),
            note_id=artifact_note_id,
            conversation_id=conversation_id,
            checkpoint_summary=None,
            next_action=None,
            created_at=timestamp,
            updated_at=timestamp,
        )
        thread = _require_thread(conn, identifier)
        result = {
            "status": APPLIED,
            "bundle": _bundle(conn, thread, checkpoint_limit=DEFAULT_CHECKPOINT_LIMIT),
        }
        _store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command="create_thread",
            fingerprint=fingerprint,
            result=result,
            timestamp=timestamp,
        )
        conn.commit()
    return result


def update_thread(
    thread_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    expected_thread_revision: int,
    title: object = UNSET,
    problem_statement: object = UNSET,
    source: object = UNSET,
    note_id: object = UNSET,
    checkpoint_summary: object = UNSET,
    next_action: object = UNSET,
) -> dict[str, Any]:
    identifier = _require_id(thread_id, what="学习线程标识")
    key = _require_key(idempotency_key)
    expected = _require_revision(
        expected_thread_revision, field="expectedThreadRevision"
    )
    if all(
        value is UNSET
        for value in (
            title,
            problem_statement,
            source,
            note_id,
            checkpoint_summary,
            next_action,
        )
    ):
        raise StudyThreadError(
            "INVALID_STUDY_THREAD_INPUT", "更新必须包含至少一个修改字段。"
        )

    changes: dict[str, Any] = {}
    if title is not UNSET:
        changes["title"] = _optional_text(
            title,
            code="INVALID_STUDY_THREAD_INPUT",
            message="标题不能为空。",
            max_length=MAX_TITLE_LENGTH,
        )
    if problem_statement is not UNSET:
        changes["problem_statement"] = _require_text(
            problem_statement,
            code="INVALID_STUDY_THREAD_INPUT",
            message="课题不能为空。",
            max_length=MAX_PROBLEM_LENGTH,
        )
    if source is not UNSET:
        changes["source"] = _require_source(source)
    if note_id is not UNSET:
        changes["note_id"] = (
            None if note_id is None else _require_id(note_id, what="笔记标识")
        )
    if checkpoint_summary is not UNSET:
        changes["checkpoint_summary"] = _optional_text(
            checkpoint_summary,
            code="INVALID_STUDY_THREAD_INPUT",
            message="断点不能为空。",
            max_length=MAX_SUMMARY_LENGTH,
        )
    if next_action is not UNSET:
        changes["next_action"] = _optional_text(
            next_action,
            code="INVALID_STUDY_THREAD_INPUT",
            message="下一步不能为空。",
            max_length=MAX_SUMMARY_LENGTH,
        )

    fingerprint = _fingerprint(
        {
            "op": "update_thread",
            "threadId": identifier,
            "expectedThreadRevision": expected,
            **changes,
        }
    )
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = _replay(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = _require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            raise _conflict(thread)
        frozen_source = (
            _freeze_source(conn, changes["source"]) if "source" in changes else UNSET
        )
        if changes.get("note_id") is not None:
            note = note_service.get_note_in_tx(conn, changes["note_id"])
            if note is None or note["deletedAt"] is not None:
                raise StudyThreadError("RESOURCE_NOT_FOUND", "笔记不存在或已删除。", 404)
        updated = _update_thread_row(
            conn,
            thread_id=identifier,
            expected_revision=expected,
            updated_at=timestamp,
            **{
                field: changes.get(field, UNSET)
                for field in (
                    "title",
                    "problem_statement",
                    "checkpoint_summary",
                    "next_action",
                )
            },
            source_json=(
                UNSET if frozen_source is UNSET else _source_json(frozen_source)
            ),
            note_id=changes.get("note_id", UNSET),
        )
        if updated != 1:
            raise _conflict(_require_thread(conn, identifier))
        updated_thread = _require_thread(conn, identifier)
        result = {"status": APPLIED, "thread": _thread_dict(updated_thread)}
        _store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command="update_thread",
            fingerprint=fingerprint,
            result=result,
            timestamp=timestamp,
        )
        conn.commit()
    return result


# ---------------------------------------------------------------------------
# Checkpoints
# ---------------------------------------------------------------------------


def _append_checkpoint_row(
    conn: sqlite3.Connection,
    *,
    thread: sqlite3.Row,
    entry_kind: str,
    learner_quote: str | None,
    source: Mapping[str, Any] | None,
    evidence_quote: str | None,
    checkpoint_summary: str | None,
    next_action: str | None,
    note_id: str | None,
    note_revision: int | None,
    review_session_id: str | None,
    prompt_id: str | None,
    response_id: str | None,
    timestamp: str,
) -> sqlite3.Row:
    checkpoint_id = f"thread-checkpoint-{uuid.uuid4().hex}"
    insert_checkpoint(
        conn,
        id=checkpoint_id,
        thread_id=str(thread["id"]),
        sequence=next_checkpoint_sequence(conn, str(thread["id"])),
        entry_kind=entry_kind,
        learner_quote=learner_quote,
        source_json=_source_json(source),
        evidence_quote=evidence_quote,
        checkpoint_summary=checkpoint_summary,
        next_action=next_action,
        note_id=note_id,
        note_revision=note_revision,
        review_session_id=review_session_id,
        prompt_id=prompt_id,
        response_id=response_id,
        created_at=timestamp,
    )
    return conn.execute(
        "SELECT * FROM study_thread_checkpoints WHERE id = ?;", (checkpoint_id,)
    ).fetchone()


def append_checkpoint(
    thread_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    expected_thread_revision: int,
    entry_kind: str,
    learner_quote: str | None = None,
    source: object = UNSET,
    evidence_quote: str | None = None,
    checkpoint_summary: object = UNSET,
    next_action: object = UNSET,
    note: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Append one confirmed step, optionally appending to the artifact note.

    When the command also writes the note, both rows commit together or neither
    does. ``note.confirmed`` must be literally ``True``: an explicit confirmation
    is the only thing that lets the server extend the learner's own text.
    """
    identifier = _require_id(thread_id, what="学习线程标识")
    key = _require_key(idempotency_key)
    expected = _require_revision(
        expected_thread_revision, field="expectedThreadRevision"
    )
    if entry_kind not in ENTRY_KINDS:
        raise StudyThreadError(
            "INVALID_CHECKPOINT",
            f"不支持的经过类型：{entry_kind}。",
        )
    quote = _optional_text(
        learner_quote,
        code="INVALID_CHECKPOINT",
        message="学习者原话不能为空。",
        max_length=MAX_QUOTE_LENGTH,
    )
    if entry_kind != "challenge_result" and quote is None:
        raise StudyThreadError("INVALID_CHECKPOINT", "这条经过需要一段学习者原话。")
    evidence = _optional_text(
        evidence_quote,
        code="INVALID_CHECKPOINT",
        message="证据引文不能为空。",
        max_length=MAX_EVIDENCE_LENGTH,
    )
    summary = (
        UNSET
        if checkpoint_summary is UNSET
        else _optional_text(
            checkpoint_summary,
            code="INVALID_CHECKPOINT",
            message="断点不能为空。",
            max_length=MAX_SUMMARY_LENGTH,
        )
    )
    action = (
        UNSET
        if next_action is UNSET
        else _optional_text(
            next_action,
            code="INVALID_CHECKPOINT",
            message="下一步不能为空。",
            max_length=MAX_SUMMARY_LENGTH,
        )
    )
    normalized_source = UNSET if source is UNSET else _require_source(source)

    note_change: dict[str, Any] | None = None
    if note is not None:
        if note.get("confirmed") is not True:
            raise StudyThreadError(
                "CONFIRMATION_REQUIRED",
                "追加笔记需要用户显式确认。",
                422,
            )
        if note.get("expectedRevision") is None:
            raise StudyThreadError(
                "INVALID_STUDY_THREAD_INPUT", "追加笔记需要 expectedRevision。"
            )
        note_change = {
            "expectedRevision": _require_revision(
                note["expectedRevision"], field="expectedNoteRevision"
            ),
            "appendMarkdown": _require_text(
                note.get("appendMarkdown"),
                code="INVALID_NOTE_APPEND",
                message="追加内容不能为空。",
                max_length=MAX_NOTE_APPEND_LENGTH,
            ),
        }

    fingerprint = _fingerprint(
        {
            "op": "append_checkpoint",
            "threadId": identifier,
            "expectedThreadRevision": expected,
            "entryKind": entry_kind,
            "learnerQuote": quote,
            "source": None if normalized_source is UNSET else normalized_source,
            "evidenceQuote": evidence,
            "checkpointSummary": None if summary is UNSET else summary,
            "nextAction": None if action is UNSET else action,
            "note": note_change,
        }
    )
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = _replay(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = _require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            raise _conflict(thread)

        updated_note = None
        note_id = None
        note_revision = None
        if note_change is not None:
            if thread["note_id"] is None:
                raise StudyThreadError("RESOURCE_NOT_FOUND", "该线程没有作品笔记。", 404)
            current_note = note_service.get_note_in_tx(conn, str(thread["note_id"]))
            if current_note is None or current_note["deletedAt"] is not None:
                raise StudyThreadError("RESOURCE_NOT_FOUND", "作品笔记不存在或已删除。", 404)
            body = current_note["bodyMarkdown"]
            appended = (
                note_change["appendMarkdown"]
                if not body.strip()
                else f"{body.rstrip()}\n\n{note_change['appendMarkdown']}"
            )
            updated = note_service.update_note_in_tx(
                conn,
                str(thread["note_id"]),
                expected_revision=note_change["expectedRevision"],
                body_markdown=appended,
                timestamp=timestamp,
            )
            updated_note = updated["note"]
            note_id = updated_note["id"]
            note_revision = updated_note["revision"]

        source_snapshot = (
            _load_json(thread["source_json"], None)
            if normalized_source is UNSET
            else normalized_source
        )
        checkpoint = _append_checkpoint_row(
            conn,
            thread=thread,
            entry_kind=entry_kind,
            learner_quote=quote,
            source=source_snapshot,
            evidence_quote=evidence,
            checkpoint_summary=None if summary is UNSET else summary,
            next_action=None if action is UNSET else action,
            note_id=note_id,
            note_revision=note_revision,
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
            checkpoint_summary=summary,
            next_action=action,
        )
        if updated != 1:
            raise _conflict(_require_thread(conn, identifier))
        updated_thread = _require_thread(conn, identifier)
        result = {
            "status": APPLIED,
            "checkpoint": _checkpoint_dict(checkpoint),
            "thread": _thread_dict(updated_thread),
            "note": updated_note,
        }
        _store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command="append_checkpoint",
            fingerprint=fingerprint,
            result=result,
            timestamp=timestamp,
        )
        conn.commit()
    return result


# ---------------------------------------------------------------------------
# Challenges
# ---------------------------------------------------------------------------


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
    source = _load_json(thread["source_json"], None)
    if source is not None and _source_status(conn, source)[0] == "ready":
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
    if not isinstance(generated, str) or not generated.strip():
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型没有返回可用题面，可用手动题面继续。", 503
        )
    return _require_text(
        generated,
        code="MODEL_GENERATION_FAILED",
        message="模型没有返回可用题面。",
        max_length=MAX_PROMPT_LENGTH,
    )


def start_challenge(
    thread_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    expected_thread_revision: int,
    mode: str = "manual",
    prompt_body: str | None = None,
    target_source: object = UNSET,
    focus_hint: str | None = None,
    practice_question_id: str | None = None,
) -> dict[str, Any]:
    identifier = _require_id(thread_id, what="学习线程标识")
    key = _require_key(idempotency_key)
    expected = _require_revision(
        expected_thread_revision, field="expectedThreadRevision"
    )
    if mode not in SERVICE_MODES:
        raise StudyThreadError("INVALID_CHALLENGE", f"不支持的演练模式：{mode}。")
    stored_mode = "manual" if mode == "manual" else "model"
    bound_question_id = _optional_text(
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
        if _optional_text(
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
        body = _require_text(
            prompt_body,
            code="INVALID_CHALLENGE",
            message="手动模式必须提供题面。",
            max_length=MAX_PROMPT_LENGTH,
        )
    else:
        body = None
    normalized_target = UNSET if target_source is UNSET else _require_source(target_source)
    focus = _optional_text(
        focus_hint,
        code="INVALID_CHALLENGE",
        message="出题提示不能为空。",
        max_length=MAX_SUMMARY_LENGTH,
    )
    fingerprint = _fingerprint(
        {
            "op": "start_challenge",
            "threadId": identifier,
            "expectedThreadRevision": expected,
            "mode": stored_mode,
            "promptBody": body,
            "practiceQuestionId": bound_question_id,
            "targetSource": None
            if normalized_target is UNSET
            else normalized_target,
            "focusHint": focus,
        }
    )
    timestamp = _now()

    # A retry must replay the committed receipt before any model call. This read
    # is only a fast path; the write transaction re-checks under BEGIN IMMEDIATE.
    with _readable(db_path) as conn:
        replayed = _replay(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = _require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            raise _conflict(thread)
        active = find_active_challenge(conn, identifier)
        if active is not None:
            return {
                "status": REUSED,
                "challenge": _challenge_dict(conn, active),
                "thread": _thread_dict(thread),
            }
        if bound_question_id is not None:
            body = str(
                _require_bound_question(conn, thread, bound_question_id)["stem"]
            ).strip()
        bundle = _bundle(conn, thread, checkpoint_limit=DEFAULT_CHECKPOINT_LIMIT)

    if body is None:
        body = _model_prompt(bundle, focus_hint=focus)

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = _replay(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = _require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            raise _conflict(thread)
        active = find_active_challenge(conn, identifier)
        if active is not None:
            result = {
                "status": REUSED,
                "challenge": _challenge_dict(conn, active),
                "thread": _thread_dict(thread),
            }
            _store_receipt(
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
            practice_instrument_json = _practice_instrument_json(
                conn, bound_question_id
            )
        session = _ensure_review_session(conn, thread, timestamp=timestamp)
        prompt = review_session_service.record_prompt_in_tx(
            conn,
            str(session["id"]),
            interaction="text",
            body=body,
            origin="model" if stored_mode == "model" else "user",
            timestamp=timestamp,
        )
        target = (
            _load_json(thread["source_json"], None)
            if normalized_target is UNSET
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
            target_source_json=_source_json(target),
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
            raise _conflict(_require_thread(conn, identifier))
        updated_thread = _require_thread(conn, identifier)
        challenge = _require_challenge(conn, challenge_id)
        result = {
            "status": APPLIED,
            "challenge": _challenge_dict(conn, challenge),
            "thread": _thread_dict(updated_thread),
        }
        _store_receipt(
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


def _require_challenge(conn: sqlite3.Connection, challenge_id: str) -> sqlite3.Row:
    row = get_challenge(conn, challenge_id)
    if row is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "演练题不存在。", 404)
    return row


def _require_bound_question(
    conn: sqlite3.Connection, thread: sqlite3.Row, question_id: str
) -> sqlite3.Row:
    """The stored question this thread may bind, or a stated refusal.

    The binding is a *within-thread* fact: a question from another document or
    another unit is not this thread's standard, and a thread with no source has
    no unit to bind against. Both are refused before anything is written, so a
    client cannot attach a foreign verdict by naming a question id.
    """

    source = _load_json(thread["source_json"], None)
    unit_id = None if source is None else source.get("learningUnitId")
    if unit_id is None:
        raise StudyThreadError(
            "INVALID_CHALLENGE",
            "线程还没有绑定资料单元，不能绑定已有标准题。",
            422,
            details={"detail": "thread_has_no_source_unit"},
        )
    status, detail = _source_status(conn, source)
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


def _practice_instrument_json(
    conn: sqlite3.Connection, question_id: str
) -> str | None:
    """The pre-answer binding frozen at challenge creation (options only).

    Derived from the stored question through the same ``choice_criterion`` owner
    the artifact cards use, never from the request. A text question stores
    ``None``: it is judged by its own text contract at submit time.
    """

    question = get_question(conn, question_id)
    if question is None:
        return None
    instrument = choice_instrument(question)
    if instrument is None:
        return None
    return json.dumps(instrument_metadata(instrument), ensure_ascii=False)


def _normalize_selected_keys(value: object) -> tuple[str, ...] | None:
    """Client option keys, as a stable tuple with no blanks or duplicates."""

    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise StudyThreadError(
            "INVALID_RESPONSE", "选项作答必须提供选项 key 列表。", 422
        )
    keys: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise StudyThreadError("INVALID_RESPONSE", "选项 key 不能为空。", 422)
        keys.append(item.strip())
    if not keys:
        raise StudyThreadError("INVALID_RESPONSE", "至少需要选择一个选项。", 422)
    if len(set(keys)) != len(keys):
        raise StudyThreadError("INVALID_RESPONSE", "选项 key 不能重复。", 422)
    return tuple(keys)


def _selection_answer_text(instrument: Any, keys: tuple[str, ...]) -> str:
    """The stored answer text for a selection, in the question's option order."""

    texts = instrument.option_texts()
    return "\n".join(
        texts[option.key] for option in instrument.options if option.key in set(keys)
    )


def _judged_judgement(
    result: answer_service.AnswerResult, *, hint_used: bool
) -> dict[str, Any]:
    """Project the one Attempt the answer owner wrote into the stored verdict."""

    judged = result.result in JUDGED_RESULTS
    return {
        "result": result.result,
        "source": "app_judged",
        "reason": None if judged else "criterion_could_not_evaluate_submission",
        "capabilityStatus": "verified" if judged else "unverified",
        "attemptId": result.attempt_id,
        "weaknessItemId": result.weakness_item_id,
        "weaknessEvidence": result.weakness_evidence,
        "missingPoints": list(result.missing_points),
        "errorReason": result.error_reason,
        "hintUsed": bool(hint_used),
    }


def _not_judged_judgement(reason: str) -> dict[str, Any]:
    """A recorded submission that no frozen standard could judge."""

    return {
        "result": "unknown",
        "source": "not_judged",
        "reason": reason,
        "capabilityStatus": "unverified",
        "attemptId": None,
        "weaknessItemId": None,
        "weaknessEvidence": None,
        "missingPoints": [],
        "errorReason": "",
    }


def _judge_bound_answer(
    conn: sqlite3.Connection,
    *,
    challenge: sqlite3.Row,
    question_id: str,
    answer_text: str | None,
    instrument: Any,
    selected_keys: tuple[str, ...] | None,
    hint_used: bool,
    timestamp: str,
) -> dict[str, Any]:
    """Judge one bound submission through the existing Answer owner.

    This runs inside the submit transaction: the single Attempt, the weakness
    evidence and the hint-dependency record either all commit with the answer or
    all roll back. A question that moved, a stale frozen option set or a question
    without a usable criterion is reported as ``not_judged`` with the owner's own
    reason instead of inventing a score.
    """

    payload: dict[str, Any] = {
        "source": "study_thread",
        "challengeId": str(challenge["id"]),
        "promptId": str(challenge["prompt_id"]),
        "questionId": question_id,
    }
    # The frozen binding is authoritative: if the stored question now describes a
    # different instrument (options edited, type changed, question replaced), the
    # shown instrument cannot be judged against it.
    stored_question = get_question(conn, question_id)
    if stored_question is None:
        return _not_judged_judgement("question_not_found")
    if choice_instrument(stored_question) != instrument:
        return _not_judged_judgement("practice_binding_does_not_match_question")
    try:
        if instrument is not None and selected_keys is not None:
            payload["selectedOptionKeys"] = list(selected_keys)
            result = answer_service.submit_answer_in_connection(
                conn,
                question_id,
                "",
                answer_payload=payload,
                timestamp=timestamp,
                idempotency_key=f"study-thread:{challenge['id']}",
                hint_used=hint_used,
                choice_selection=answer_service.ChoiceSelection(
                    selected_keys=selected_keys,
                    binding=instrument,
                    artifact_id=str(challenge["id"]),
                    revision=1,
                    component_id=str(challenge["prompt_id"]),
                ),
            )
        else:
            result = answer_service.submit_answer_in_connection(
                conn,
                question_id,
                answer_text or "",
                answer_payload=payload,
                timestamp=timestamp,
                idempotency_key=f"study-thread:{challenge['id']}",
                hint_used=hint_used,
            )
    except answer_service.ChoiceEvidenceRefused as exc:
        # The stored option set no longer describes the question (edited/replaced)
        # or the question lost its closed criterion. Refusing keeps yesterday's
        # display from being judged against today's answer set.
        return _not_judged_judgement(exc.code)
    except LearnerTextContractError:
        return _not_judged_judgement("question_has_no_text_contract")
    except answer_service.AnswerIdempotencyConflict:
        return _not_judged_judgement("idempotency_conflict")
    except answer_service.InvalidObservationSubmission:
        return _not_judged_judgement("invalid_submission")
    except ValueError:
        # ``require_answerable_question`` refuses a superseded unit/question.
        return _not_judged_judgement("question_not_answerable")

    if result is None:
        return _not_judged_judgement("question_not_found")
    return _judged_judgement(result, hint_used=hint_used)


def submit_challenge(
    thread_id: str,
    prompt_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    answer_text: str | None = None,
    note_revision: int | None = None,
    selected_option_keys: object = None,
) -> dict[str, Any]:
    identifier = _require_id(thread_id, what="学习线程标识")
    prompt = _require_id(prompt_id, what="题目标识")
    key = _require_key(idempotency_key)
    answer = _optional_text(
        answer_text,
        code="INVALID_RESPONSE",
        message="回答内容不能为空。",
        max_length=MAX_ANSWER_LENGTH,
    )
    selected_keys = _normalize_selected_keys(selected_option_keys)
    frozen_note_revision = (
        None
        if note_revision is None
        else _require_revision(note_revision, field="noteRevision")
    )
    fingerprint = _fingerprint(
        {
            "op": "submit_challenge",
            "threadId": identifier,
            "promptId": prompt,
            "answerText": answer,
            "selectedOptionKeys": None
            if selected_keys is None
            else sorted(selected_keys),
            "noteRevision": frozen_note_revision,
        }
    )
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = _replay(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = _require_thread(conn, identifier)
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
        if challenge["state"] != "active":
            raise StudyThreadError(
                "INVALID_CHALLENGE_TRANSITION",
                f"不能从 {challenge['state']} 状态提交回答。",
                409,
            )
        session = review_session_service.get_session_in_tx(
            conn, str(challenge["review_session_id"]), include_records=False
        )
        if session["state"] != "active":
            raise StudyThreadError(
                "INVALID_SESSION_TRANSITION",
                "复习会话不在进行中，不能提交回答。",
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
        bound_question_id = _row_field(challenge, "practice_question_id")
        instrument = instrument_from_metadata(
            _load_json(_row_field(challenge, "practice_instrument_json"), None)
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
            answer_body = _selection_answer_text(instrument, selected_keys)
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
            judgement = _judge_bound_answer(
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
            source_type="user_report",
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
        source_snapshot = _load_json(challenge["target_source_json"], None)
        checkpoint = _append_checkpoint_row(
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
            raise _conflict(_require_thread(conn, identifier))
        updated_thread = _require_thread(conn, identifier)
        # The receipt returns the *persisted snapshot*, not a second shape built
        # here: what the learner sees now is what a reload/export reads later.
        submitted_challenge = find_challenge_by_prompt(conn, identifier, prompt)
        submission = (
            None
            if submitted_challenge is None
            else _saved_submission(conn, updated_thread, submitted_challenge)
        )
        if submission is None:  # pragma: no cover - the row was just written
            raise StudyThreadError(
                "RESOURCE_NOT_FOUND", "作答已保存但读不回来，请重新读取线程。", 404
            )
        result = {
            "status": APPLIED,
            "submission": submission,
            "checkpoint": _checkpoint_dict(checkpoint),
            "thread": _thread_dict(updated_thread),
        }
        _store_receipt(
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


# ---------------------------------------------------------------------------
# Optional model commentary
# ---------------------------------------------------------------------------


def _model_comment(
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
) -> dict[str, Any]:
    """Optional model commentary on one saved answer.

    Deduped by response id *before* the model call: a retry after a failed save,
    or a second click, returns the already recorded feedback instead of paying
    for another generation. The answer itself is never rewritten.
    """
    submission = get_challenge_submission(thread_id, prompt_id, db_path=db_path)
    response_id = submission["responseId"]
    if response_id is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "这道题还没有已保存的作答。", 404)

    # The snapshot already holds only *this* answer's commentary, so a stale
    # feedback on another answer can never be returned as this one's.
    for feedback in submission.get("feedbacks") or ():
        if feedback.get("sourceType") == "model_inference":
            return {"status": ALREADY_APPLIED, "feedback": feedback}

    body, model_ref = _model_comment(
        prompt_body=submission["promptBody"],
        answer_text=submission["answerText"],
        hint_used=bool(submission["hintUsed"]),
    )
    recorded = review_session_service.record_feedback(
        response_id,
        db_path=db_path,
        session_id=submission["reviewSessionId"],
        body=body,
        source_type="model_inference",
        verdict=None,
        model_ref=model_ref,
        dedupe_key=f"study-thread-feedback-{response_id}",
    )
    return {"status": recorded["status"], "feedback": recorded["feedback"]}


# ---------------------------------------------------------------------------
# Structured practice packs (BA-3)
# ---------------------------------------------------------------------------


def _pack_receipt_key(thread_id: str, fingerprint: str) -> str:
    return f"practice-pack:{thread_id}:{fingerprint[:24]}"


def _pack_content_fingerprint(
    *, thread_id: str, unit_id: str, content_revision_id: str
) -> str:
    """Cache identity: chapter identity + document revision, never the note.

    An ordinary note edit must not invalidate a committed pack (coordinator's
    cache contract); only a document reprocess (new ``contentRevisionId``) or a
    different chapter changes this key.
    """
    return _fingerprint(
        {
            "op": "structured_practice_pack",
            "threadId": thread_id,
            "unitId": unit_id,
            "contentRevisionId": content_revision_id,
        }
    )


def _pack_regenerate_fingerprint(
    *,
    thread_id: str,
    unit_id: str,
    content_revision_id: str,
    focus_hint: str | None,
) -> str:
    """Retry identity for an explicit ``regenerate=true`` request.

    Unlike the content cache this covers the client's ``idempotencyKey`` binding:
    the same key + same request replays the committed pack (no second model call,
    no second set of questions); the same key with a different hint/chapter is
    ``IDEMPOTENCY_CONFLICT``.
    """
    return _fingerprint(
        {
            "op": "regenerate_structured_practice_pack",
            "threadId": thread_id,
            "unitId": unit_id,
            "contentRevisionId": content_revision_id,
            "focusHint": focus_hint or "",
        }
    )


def _pack_version_id(*, key: str, request_fingerprint: str) -> str:
    """Identity of one appended pack version: command key **and** payload.

    A ``regenerate=true`` version is a client command, not a content cache: two
    requests for the same chapter with the same ``focusHint`` but different
    ``idempotencyKey`` are two versions and must get two disjoint id sets. Had
    the id come from the bare ``request_fingerprint`` (which deliberately excludes
    the key), the second version would re-use the first one's item/question/card
    ids and its Question insert would hit the primary key of the live pack.

    Derived values are stable per ``(key, payload)``, so a retry cannot invent a
    third identity, and the legacy ``regenerate=false`` id (``fingerprint``) is
    untouched, keeping already-persisted packs and receipts valid.
    """
    return "practice-pack-" + _fingerprint(
        {
            "op": "structured_practice_pack_version",
            "key": key,
            "requestFingerprint": request_fingerprint,
        }
    )[:16]


def _pack_response(
    status: str, *, thread_id: str, unit_id: str, pack: Mapping[str, Any]
) -> dict[str, Any]:
    """POST answer shape: ``status`` + the identity the client declares."""
    return {
        "status": status,
        "threadId": thread_id,
        "unitId": unit_id,
        "pack": dict(pack),
    }


def _store_pack_receipt(
    conn: sqlite3.Connection,
    *,
    key: str,
    thread_id: str,
    fingerprint: str,
    result: Mapping[str, Any],
    timestamp: str,
) -> None:
    insert_receipt(
        conn,
        idempotency_key=key,
        thread_id=thread_id,
        command=PACK_COMMAND,
        request_fingerprint=fingerprint,
        result_json=json.dumps(dict(result), ensure_ascii=False, sort_keys=True),
        created_at=timestamp,
    )


def _thread_unit_text(conn: sqlite3.Connection, unit: sqlite3.Row) -> str:
    """The unit's own chunk text, bounded for a model prompt (read-only)."""
    refs = _load_json(unit["source_refs_json"], [])
    ids: list[str] = []
    if isinstance(refs, list):
        for ref in refs:
            if isinstance(ref, Mapping) and ref.get("chunkId") is not None:
                chunk_id = str(ref["chunkId"])
                if chunk_id and chunk_id not in ids:
                    ids.append(chunk_id)
    if not ids:
        return ""
    placeholders = ", ".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT id, content FROM chunks WHERE document_id = ? AND id IN ({placeholders});",
        (str(unit["document_id"]), *ids),
    ).fetchall()
    by_id = {str(row["id"]): str(row["content"] or "") for row in rows}
    return "\n".join(by_id.get(chunk_id, "") for chunk_id in ids)[
        :MAX_PACK_SOURCE_CHARS
    ]


def _pack_identity(conn: sqlite3.Connection, thread: sqlite3.Row) -> tuple[str, str]:
    """``(unit_id, content_revision_id)`` for a thread that may own a pack."""
    source = _load_json(thread["source_json"], None)
    unit_id = None if source is None else source.get("learningUnitId")
    if unit_id is None:
        raise StudyThreadError(
            "INVALID_STUDY_THREAD_INPUT",
            "线程还没有绑定资料单元，不能使用结构化题包。",
            422,
            details={"detail": "thread_has_no_source_unit"},
        )
    status, detail = _source_status(conn, source)
    if status != "ready":
        raise StudyThreadError(
            "INVALID_STUDY_THREAD_INPUT",
            "线程的资料定位已失效，请重新绑定原文后再使用题包。",
            422,
            details={"status": status, "detail": detail},
        )
    return str(unit_id), str(source.get("contentRevisionId") or "")


def _pack_inputs(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> tuple[str, str, dict[str, Any] | None, str]:
    """``(unit_id, source_text, note, content_revision_id)`` for generation."""
    unit_id, revision = _pack_identity(conn, thread)
    unit = get_learning_unit(conn, unit_id)
    if unit is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "学习单元不存在。", 404)
    source_text = _thread_unit_text(conn, unit)
    note = (
        None
        if thread["note_id"] is None
        else note_service.get_note_in_tx(conn, str(thread["note_id"]))
    )
    note_ready = (
        note is not None
        and note.get("deletedAt") is None
        and bool(str(note.get("bodyMarkdown") or "").strip())
    )
    if not source_text.strip() and not note_ready:
        raise StudyThreadError(
            "INVALID_STUDY_THREAD_INPUT",
            "该线程没有可用的原文或笔记，无法生成题包。",
            422,
        )
    return unit_id, source_text, note, revision


def _find_active_pack(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> dict[str, Any] | None:
    """The single active pack version for the current chapter, or ``None``.

    The scope filter and the "latest" choice happen in storage, before any row
    limit: a thread with many receipts from other chapters/revisions cannot hide
    the active pack, and the order is the append-only ``rowid`` (not wall-clock
    ``created_at``). Both ``GET`` and pack submission resolve through this
    function, so they read the same version. Regeneration appends a new receipt;
    a failed generation writes nothing, so the previous pack stays active.
    Append-only receipts mean the old pack's questions and Attempt/FSRS history
    are never rewritten.
    """
    thread_id = str(thread["id"])
    unit_id, revision = _pack_identity(conn, thread)
    fingerprint = _pack_content_fingerprint(
        thread_id=thread_id, unit_id=unit_id, content_revision_id=revision
    )
    row = find_active_pack_receipt(
        conn,
        thread_id=thread_id,
        command=PACK_COMMAND,
        unit_id=unit_id,
        content_revision_id=revision,
        legacy_key=_pack_receipt_key(thread_id, fingerprint),
        legacy_fingerprint=fingerprint,
    )
    if row is None:
        return None
    result = _load_json(row["result_json"], None)
    if not isinstance(result, dict) or not isinstance(result.get("pack"), dict):
        return None
    return result["pack"]


def _load_current_pack(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> dict[str, Any]:
    """The committed pack for this thread's current chapter/document revision."""
    pack = _find_active_pack(conn, thread)
    if pack is None:
        raise StudyThreadError(
            "RESOURCE_NOT_FOUND", "该线程还没有可用题包，请先生成。", 404
        )
    return pack


def _normalize_pack(
    *, pack_id: str, thread_id: str, unit_id: str, raw: Mapping[str, Any]
) -> dict[str, Any]:
    """Freeze a model pack into the persisted shape with stable ids.

    Enforces the composition contract here (one ``true_false`` plus one or two
    ``single_choice``) and assigns the item/question/card ids deterministically
    from the cache fingerprint so a cache hit returns the same pack.
    """
    hint = raw.get("hint") or ""
    if not isinstance(hint, str):
        hint = ""
    hint = hint.strip()[:MAX_PACK_HINT_CHARS]

    raw_items = raw.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型没有返回题包题目，请重新生成。", 503
        )
    true_false = [item for item in raw_items if item.get("kind") == PACK_KIND_TRUE_FALSE]
    single_choice = [
        item for item in raw_items if item.get("kind") == PACK_KIND_SINGLE_CHOICE
    ]
    if len(true_false) != 1 or not 1 <= len(single_choice) <= 2:
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED",
            "题包必须恰好包含 1 道判断题和 1～2 道单选题，请重新生成。",
            503,
        )
    if len(true_false) + len(single_choice) != len(raw_items):
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "题包包含不受支持的题型，请重新生成。", 503
        )

    ordered = true_false + single_choice
    items: list[dict[str, Any]] = []
    for index, raw_item in enumerate(ordered, start=1):
        kind = raw_item["kind"]
        prompt = str(raw_item["prompt"] or "").strip()[:MAX_PACK_PROMPT_CHARS]
        if not is_independent_text_stem(question_type="single_choice", stem=prompt):
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED",
                "题面必须自包含，不能包含“请选择/下列/选项/哪一项”等选择措辞。",
                503,
            )
        options: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        correct_keys: list[str] = []
        for raw_option in raw_item.get("options") or []:
            key = str(raw_option.get("key") or "").strip()
            label = str(raw_option.get("label") or "").strip()[
                :MAX_PACK_OPTION_LABEL_CHARS
            ]
            explanation = str(raw_option.get("explanation") or "").strip()[
                :MAX_PACK_EXPLANATION_CHARS
            ]
            is_correct = bool(raw_option.get("isCorrect"))
            if not key or not label or not explanation:
                raise StudyThreadError(
                    "MODEL_GENERATION_FAILED", "题包选项缺少 key/label/explanation。", 503
                )
            if key in seen_keys:
                raise StudyThreadError(
                    "MODEL_GENERATION_FAILED", "题包选项 key 不能重复。", 503
                )
            seen_keys.add(key)
            if is_correct:
                correct_keys.append(key)
            if kind == PACK_KIND_TRUE_FALSE:
                label = PACK_TRUE_LABEL if key == "true" else PACK_FALSE_LABEL
            options.append(
                {
                    "key": key,
                    "label": label,
                    "isCorrect": is_correct,
                    "explanation": explanation,
                }
            )
        if len(options) < 2:
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED", "题包题目至少需要两个选项。", 503
            )
        if len(correct_keys) != 1:
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED", "题包题目必须恰好有一个正确答案。", 503
            )
        if kind == PACK_KIND_TRUE_FALSE and set(seen_keys) != {"true", "false"}:
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED", "判断题的选项 key 必须是 true/false。", 503
            )
        takeaway = (raw_item.get("noteTakeaway") or "").strip()
        items.append(
            {
                "itemId": f"{pack_id}-item-{index}",
                "questionId": f"{pack_id}-q-{index}",
                "cardId": f"pack-card-{pack_id}-q-{index}",
                "kind": kind,
                "prompt": prompt,
                "options": options,
                "noteTakeaway": takeaway[:MAX_PACK_TAKEAWAY_CHARS] or None,
            }
        )
    return {
        "packId": pack_id,
        "threadId": thread_id,
        "unitId": unit_id,
        "hint": hint,
        "items": items,
    }


def _pack_item_instrument(item: Mapping[str, Any]) -> Any:
    return instrument_from_metadata(
        {
            "interactionMode": "single_choice",
            "options": [
                {"key": str(option["key"]), "text": str(option["label"])}
                for option in item["options"]
            ],
        }
    )


def _pack_to_questions(
    pack: Mapping[str, Any], *, unit_id: str, content_revision_id: str
) -> list[Any]:
    """Map each pack item to a persisted single-choice Question row.

    Both ``true_false`` and ``single_choice`` are stored as ``single_choice``
    questions (with ``true``/``false`` or ``A``/``B`` keys): the learner sees the
    pack's own ``kind`` and labels, and the Question row is the closed-option
    standard the answer owner judges against without a model call.
    """
    questions: list[Any] = []
    for item in pack["items"]:
        options = [{"key": str(o["key"]), "text": str(o["label"])} for o in item["options"]]
        correct = next(o for o in item["options"] if o["isCorrect"])
        questions.append(
            question_service.GeneratedQuestion(
                id=str(item["questionId"]),
                learning_unit_id=unit_id,
                type="single_choice",
                stem=str(item["prompt"]),
                answer=str(correct["label"]),
                explanation=str(correct["explanation"]),
                source_refs=[],
                interaction_mode="single_choice",
                options=options,
                correct_answers=[str(correct["key"])],
                distractors=[
                    str(o["key"]) for o in item["options"] if not o["isCorrect"]
                ],
                evaluation={"rubric": "按冻结选项集判题，零模型调用。"},
                difficulty="L2",
                content_revision_id=content_revision_id,
                generation_path="structured_practice_pack",
                objective_version_id=None,
            )
        )
    return questions


def _pack_model_generation(
    snapshot: Mapping[str, Any], *, focus_hint: str | None
) -> dict[str, Any]:
    try:
        from app.services import study_thread_coaching as coaching

        raw = coaching.generate_structured_pack(snapshot, focus_hint=focus_hint)
    except ImportError as exc:  # pragma: no cover - module is owned by this slice
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型出题暂不可用，请稍后再试。", 503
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
                "MODEL_GENERATION_FAILED",
                "模型出题失败，请稍后再试。",
                503,
                details={"reason": type(exc).__name__},
            ) from exc
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型出题失败，请稍后再试。", 503
        ) from exc
    if not isinstance(raw, dict):
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型没有返回可用题包。", 503
        )
    return raw


def generate_structured_practice_pack(
    thread_id: str,
    *,
    db_path: Path | str,
    focus_hint: str | None = None,
    regenerate: bool = False,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Generate or read the thread's active structured practice pack.

    Two modes share one append-only receipt log and one active-version rule:

    * legacy ``regenerate=false`` (an empty ``{}`` POST included) is
      content-addressed by ``(thread, unit, document revision)``: the active pack
      replays without a model call, and an ordinary note edit never invalidates
      it. Only when no pack is active does it generate the first one.
    * ``regenerate=true`` requires a client ``idempotencyKey`` and appends a new
      pack version, keeping the previous pack's questions and Attempt/FSRS rows
      untouched. A retry with the same key replays the committed pack (no second
      model call, no duplicate questions); a different payload under the same key
      is ``IDEMPOTENCY_CONFLICT``. A failed generation writes nothing, so the
      previous pack stays active. The new version's pack/item/question/card ids
      are derived from ``(key, request fingerprint)`` — see
      :func:`_pack_version_id` — so two distinct keys never collide with the
      live pack's Question primary keys.

    ``GET`` (``get_practice_pack``) and pack submission resolve the same active
    version through :func:`_find_active_pack`; GET never generates or writes.
    """
    identifier = _require_id(thread_id, what="学习线程标识")
    focus = _optional_text(
        focus_hint,
        code="INVALID_STUDY_THREAD_INPUT",
        message="出题提示不能为空。",
        max_length=MAX_SUMMARY_LENGTH,
    )
    regenerating = bool(regenerate)
    key = _require_key(idempotency_key) if regenerating else None

    with _readable(db_path) as conn:
        thread = _require_thread(conn, identifier)
        # Locate and de-duplicate *before* touching the model inputs: ``_pack_identity``
        # only reads the thread's own source pointer, so a cache hit / retry replay
        # costs one row read and never opens the chapter text or the note body.
        unit_id, revision = _pack_identity(conn, thread)
        fingerprint = _pack_content_fingerprint(
            thread_id=identifier, unit_id=unit_id, content_revision_id=revision
        )
        if regenerating:
            assert key is not None
            request_fingerprint = _pack_regenerate_fingerprint(
                thread_id=identifier,
                unit_id=unit_id,
                content_revision_id=revision,
                focus_hint=focus,
            )
            replayed = _replay(conn, key, request_fingerprint)
            if replayed is not None:
                return _pack_response(
                    ALREADY_APPLIED,
                    thread_id=identifier,
                    unit_id=unit_id,
                    pack=replayed["pack"],
                )
            pack_id = _pack_version_id(
                key=key, request_fingerprint=request_fingerprint
            )
        else:
            active = _find_active_pack(conn, thread)
            if active is not None:
                return _pack_response(
                    ALREADY_APPLIED,
                    thread_id=identifier,
                    unit_id=unit_id,
                    pack=active,
                )
            pack_id = f"practice-pack-{fingerprint[:16]}"

        # Only a real miss reads the model inputs (unit text + note body) and
        # enforces that at least one of them is usable.
        _, source_text, note, _ = _pack_inputs(conn, thread)
        note_markdown = (
            ""
            if note is None or note.get("deletedAt") is not None
            else str(note.get("bodyMarkdown") or "")
        )
        snapshot = {
            "task": str(thread["problem_statement"] or "")[:1000],
            "sourceText": source_text[:MAX_PACK_SOURCE_CHARS],
            "noteDraft": note_markdown[:MAX_PACK_NOTE_CHARS],
        }

    raw = _pack_model_generation(snapshot, focus_hint=focus)
    normalized = _normalize_pack(
        pack_id=pack_id, thread_id=identifier, unit_id=unit_id, raw=raw
    )
    questions = _pack_to_questions(
        normalized, unit_id=unit_id, content_revision_id=revision
    )
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        thread = _require_thread(conn, identifier)
        # Scope recheck under the write lock: ``_pack_identity`` still rejects a
        # revision/chapter drift (409) without re-reading the model inputs, which
        # were already snapshotted for this generation.
        unit_id_now, revision_now = _pack_identity(conn, thread)
        fingerprint_now = _pack_content_fingerprint(
            thread_id=identifier, unit_id=unit_id_now, content_revision_id=revision_now
        )
        if regenerating:
            assert key is not None
            request_fingerprint_now = _pack_regenerate_fingerprint(
                thread_id=identifier,
                unit_id=unit_id_now,
                content_revision_id=revision_now,
                focus_hint=focus,
            )
            if request_fingerprint_now != request_fingerprint:
                raise StudyThreadError(
                    "RESOURCE_CHANGED",
                    "资料版本或章节已变化，请重新生成题包。",
                    409,
                )
            replayed = _replay(conn, key, request_fingerprint_now)
            if replayed is not None:
                return _pack_response(
                    ALREADY_APPLIED,
                    thread_id=identifier,
                    unit_id=unit_id_now,
                    pack=replayed["pack"],
                )
        else:
            active = _find_active_pack(conn, thread)
            if active is not None:
                return _pack_response(
                    ALREADY_APPLIED,
                    thread_id=identifier,
                    unit_id=unit_id_now,
                    pack=active,
                )
            if fingerprint_now != fingerprint:
                raise StudyThreadError(
                    "RESOURCE_CHANGED",
                    "资料版本或章节已变化，请重新生成题包。",
                    409,
                )
        try:
            question_service.save_questions_in_connection(conn, questions)
        except (LearnerTextContractError, ValueError) as exc:
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED",
                "模型返回的题面无法形成可判题的契约，请重新生成。",
                503,
            ) from exc
        result = {
            "pack": normalized,
            "threadId": identifier,
            "unitId": unit_id_now,
            "contentRevisionId": revision_now,
        }
        if regenerating:
            assert key is not None
            _store_receipt(
                conn,
                key=key,
                thread_id=identifier,
                command=PACK_COMMAND,
                fingerprint=request_fingerprint_now,
                result=result,
                timestamp=timestamp,
            )
        else:
            key_now = _pack_receipt_key(identifier, fingerprint_now)
            _store_pack_receipt(
                conn,
                key=key_now,
                thread_id=identifier,
                fingerprint=fingerprint_now,
                result=result,
                timestamp=timestamp,
            )
        conn.commit()
    return _pack_response(
        APPLIED,
        thread_id=identifier,
        unit_id=unit_id_now,
        pack=normalized,
    )


def get_practice_pack(thread_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """Pure read of the committed pack. Never generates, writes or calls a model."""
    identifier = _require_id(thread_id, what="学习线程标识")
    with _readable(db_path) as conn:
        thread = _require_thread(conn, identifier)
        source = _load_json(thread["source_json"], None)
        unit_id = None if source is None else source.get("learningUnitId")
        if unit_id is None:
            return {
                "threadId": identifier,
                "unitId": None,
                "status": "missing",
                "pack": None,
                "reason": "thread_has_no_source_unit",
                "submissions": {},
            }
        status, detail = _source_status(conn, source)
        if status != "ready":
            return {
                "threadId": identifier,
                "unitId": str(unit_id),
                "status": "missing",
                "pack": None,
                "reason": f"source_{status}",
                "detail": detail,
                "submissions": {},
            }
        pack = _find_active_pack(conn, thread)
        if pack is None:
            return {
                "threadId": identifier,
                "unitId": str(unit_id),
                "status": "missing",
                "pack": None,
                "reason": "not_generated",
                "submissions": {},
            }
        return {
            "threadId": identifier,
            "unitId": str(unit_id),
            "status": "ready",
            "pack": pack,
            "submissions": _pack_submissions(conn, identifier, pack),
        }


def _pack_submissions(
    conn: sqlite3.Connection, thread_id: str, pack: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    item_ids = [str(item["itemId"]) for item in pack.get("items") or []]
    submissions: dict[str, dict[str, Any]] = {}
    for row in list_practice_pack_submission_receipts(
        conn, thread_id=thread_id, item_ids=item_ids
    ):
        result = _load_json(row["result_json"], None)
        if isinstance(result, dict) and result.get("itemId") in item_ids:
            submissions[str(result["itemId"])] = result
    return submissions


def _find_pack_item(pack: Mapping[str, Any], item_id: str) -> dict[str, Any]:
    for item in pack.get("items") or []:
        if item.get("itemId") == item_id:
            return item
    raise StudyThreadError("RESOURCE_NOT_FOUND", "题包中没有这道题。", 404)


def _correct_pack_option(item: Mapping[str, Any]) -> dict[str, Any]:
    for option in item["options"]:
        if option["isCorrect"]:
            return option
    raise StudyThreadError("RESOURCE_NOT_FOUND", "题包题目缺少正确答案。", 404)


def _record_pack_observation_in_tx(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    item: Mapping[str, Any],
    selected_label: str,
    hint_used: bool,
    idempotency_key: str,
    timestamp: str,
) -> str | None:
    """Write one learning observation in the caller's transaction.

    Reuses the activity owner's in-connection entries so the observation, the
    Attempt/weakness and the FSRS schedule commit atomically with the receipt.
    """
    activity_id = f"activity-pack-{thread_id}"
    resource = {"kind": "practice", "id": str(item["questionId"])}
    if activity_service.get_activity_in_tx(conn, activity_id) is None:
        activity_service.start_activity_in_connection(
            conn,
            activity_kind="practice",
            title="随堂题包练习",
            resources=[resource],
            activity_id=activity_id,
            timestamp=timestamp,
        )
    write = activity_service.record_observation_in_connection(
        conn,
        activity_id=activity_id,
        resource=resource,
        source_type="app_observed",
        method="practice_pack_submission",
        dedupe_key=f"pack:{idempotency_key}",
        occurred_at=timestamp,
        hint_used=bool(hint_used),
        body=selected_label,
        details={
            "itemId": str(item["itemId"]),
            "questionId": str(item["questionId"]),
            "kind": str(item["kind"]),
            "prompt": str(item["prompt"])[:400],
        },
        timestamp=timestamp,
    )
    return str(write.observation.get("id") or "")


def _schedule_fsrs_review_in_tx(
    conn: sqlite3.Connection,
    *,
    unit_id: str,
    card_id: str,
) -> dict[str, Any]:
    """Ensure one FSRS card exists and record an ``again`` rating in-tx."""
    card = fsrs_card_service.get_card_in_connection(conn, card_id)
    if card is None:
        card = fsrs_card_service.create_card_in_connection(
            conn, unit_id, card_id=card_id
        )
    rated = fsrs_card_service.record_rating_in_connection(conn, card_id, 1)
    return {
        "cardId": str(rated["id"]),
        "dueAt": rated.get("due_at"),
        "state": rated.get("state"),
        "scheduled": True,
    }


def _submit_pack_answer_in_tx(
    conn: sqlite3.Connection,
    *,
    item: Mapping[str, Any],
    selected_key: str,
    hint_used: bool,
    idempotency_key: str,
    timestamp: str,
) -> Any:
    """Judge one pack item through the answer owner, in the caller's transaction.

    The Attempt and (on wrong/hint) the weakness row commit with the receipt, or
    all roll back. Zero model call: the standard is the frozen option set.
    """
    instrument = _pack_item_instrument(item)
    if instrument is None:
        raise StudyThreadError(
            "INVALID_RESPONSE", "题包选项无法形成判题标准。", 422
        )
    try:
        return answer_service.submit_answer_in_connection(
            conn,
            str(item["questionId"]),
            "",
            answer_payload={
                "source": "study_thread_practice_pack",
                "itemId": str(item["itemId"]),
                "questionId": str(item["questionId"]),
                "selectedOptionKeys": [selected_key],
            },
            timestamp=timestamp,
            # One attempt per client submission: the submit receipt is the retry
            # boundary, and the service rejects a fresh key for an answered item.
            idempotency_key=f"pack:{idempotency_key}",
            hint_used=hint_used,
            choice_selection=answer_service.ChoiceSelection(
                selected_keys=(selected_key,),
                binding=instrument,
                artifact_id=str(item["itemId"]),
                revision=1,
                component_id=str(item["itemId"]),
            ),
        )
    except answer_service.ChoiceEvidenceRefused as exc:
        raise StudyThreadError(
            "INVALID_RESPONSE",
            "题包选项已失效，请重新生成题包。",
            409,
            details={"detail": exc.code},
        ) from exc
    except (
        answer_service.InvalidObservationSubmission,
        answer_service.AnswerIdempotencyConflict,
        LearnerTextContractError,
        ValueError,
    ) as exc:
        raise StudyThreadError(
            "INVALID_RESPONSE", "这道题无法按题包判题。", 422
        ) from exc


def submit_practice_pack_item(
    thread_id: str,
    item_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    selected_key: str | None = None,
    hint_used: bool = False,
) -> dict[str, Any]:
    """Submit one pack item and judge it from the persisted options.

    One ``BEGIN IMMEDIATE`` transaction commits the Attempt + (on wrong/hint)
    weakness, the learning observation, the FSRS ``again`` schedule and the
    command receipt together - a failure in any owner rolls everything back and
    a retry replays the committed receipt exactly once. A new key for an item
    that already has a committed receipt is rejected before any Attempt write.
    """
    identifier = _require_id(thread_id, what="学习线程标识")
    item_identifier = _require_id(item_id, what="题包题目标识")
    key = _require_key(idempotency_key)
    selected = _optional_text(
        selected_key,
        code="INVALID_RESPONSE",
        message="所选选项不能为空。",
        max_length=MAX_ID_LENGTH,
    )
    if selected is None:
        raise StudyThreadError(
            "INVALID_RESPONSE", "题包题目必须提交所选选项。", 422
        )
    hint = bool(hint_used)
    fingerprint = _fingerprint(
        {
            "op": "submit_practice_pack_item",
            "threadId": identifier,
            "itemId": item_identifier,
            "selectedKey": selected,
            "hintUsed": hint,
        }
    )
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = _replay(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = _require_thread(conn, identifier)
        pack = _load_current_pack(conn, thread)
        item = _find_pack_item(pack, item_identifier)
        if list_practice_pack_submission_receipts(
            conn, thread_id=identifier, item_ids=[item_identifier]
        ):
            raise StudyThreadError(
                "PRACTICE_PACK_ITEM_ALREADY_SUBMITTED",
                "这道题已经提交过，请重新读取题包。",
                409,
                details={"threadId": identifier, "itemId": item_identifier},
            )
        option_map = {str(option["key"]): option for option in item["options"]}
        if selected not in option_map:
            raise StudyThreadError(
                "INVALID_RESPONSE", "所选选项不属于这道题声明的选项。", 422
            )
        correct = _correct_pack_option(item)
        result = "correct" if selected == str(correct["key"]) else "wrong"
        wrong_or_hint = result == "wrong" or hint

        answer_result = _submit_pack_answer_in_tx(
            conn,
            item=item,
            selected_key=selected,
            hint_used=hint,
            idempotency_key=key,
            timestamp=timestamp,
        )
        if answer_result is None:
            raise StudyThreadError(
                "RESOURCE_NOT_FOUND", "题包关联的题目不存在。", 404
            )

        observation_id = None
        review = None
        if wrong_or_hint:
            observation_id = _record_pack_observation_in_tx(
                conn,
                thread_id=identifier,
                item=item,
                selected_label=str(option_map[selected]["label"]),
                hint_used=hint,
                idempotency_key=key,
                timestamp=timestamp,
            )
            review = _schedule_fsrs_review_in_tx(
                conn, unit_id=str(pack["unitId"]), card_id=str(item["cardId"])
            )

        result_payload = {
            "status": APPLIED,
            "itemId": str(item["itemId"]),
            "questionId": str(item["questionId"]),
            "unitId": str(pack["unitId"]),
            "cardId": str(item["cardId"]),
            "result": result,
            "selectedKey": selected,
            "selectedLabel": str(option_map[selected]["label"]),
            "correctKey": str(correct["key"]),
            "correctLabel": str(correct["label"]),
            "correctExplanation": str(correct["explanation"]),
            "hintUsed": hint,
            "weaknessItemId": answer_result.weakness_item_id,
            "weaknessEvidence": answer_result.weakness_evidence,
            "observationId": observation_id,
            "noteTakeaway": item.get("noteTakeaway"),
            "wrongOrHint": wrong_or_hint,
            "review": review,
        }
        _store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command="submit_practice_pack_item",
            fingerprint=fingerprint,
            result=result_payload,
            timestamp=timestamp,
        )
        conn.commit()
    return result_payload


# ---------------------------------------------------------------------------
# Read-only batch review projection (reused by the learning-unit list)
# ---------------------------------------------------------------------------


def _pack_question_id_from_card(card_id: object) -> str | None:
    prefix = "pack-card-"
    if isinstance(card_id, str) and card_id.startswith(prefix):
        return card_id[len(prefix):]
    return None


def due_review_batch(
    conn: sqlite3.Connection,
    unit_ids: Iterable[str],
    *,
    now: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Read-only batch of due FSRS cards, keyed by learning unit id.

    Accepts the caller's already-open readonly connection (one query, no N+1).
    Every requested unit id is present in the result; units without due cards
    are ``{"dueReviewCount": 0, "dueItems": []}``.
    """
    requested = [str(unit_id) for unit_id in unit_ids if unit_id]
    base = {
        unit_id: {"dueReviewCount": 0, "dueItems": [], "nextDueAt": None}
        for unit_id in requested
    }
    if not requested:
        return base
    resolved_now = now or _now()
    placeholders = ", ".join("?" for _ in requested)
    try:
        rows = conn.execute(
            f"SELECT id, learning_unit_id, state, due_at FROM fsrs_cards"
            f" WHERE learning_unit_id IN ({placeholders})"
            " AND (state = 'new' OR due_at <= ?)"
            " ORDER BY learning_unit_id ASC, (due_at IS NULL) ASC, due_at ASC, id ASC;",
            (*requested, resolved_now),
        ).fetchall()
        future_rows = conn.execute(
            f"SELECT learning_unit_id, MIN(due_at) AS next_due FROM fsrs_cards"
            f" WHERE learning_unit_id IN ({placeholders})"
            " AND state = 'review' AND due_at > ?"
            " GROUP BY learning_unit_id;",
            (*requested, resolved_now),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        if _is_migration_gap(exc):
            return base
        raise
    for row in rows:
        unit_id = str(row["learning_unit_id"])
        base.setdefault(
            unit_id, {"dueReviewCount": 0, "dueItems": [], "nextDueAt": None}
        )["dueItems"].append(
            {
                "cardId": str(row["id"]),
                "questionId": _pack_question_id_from_card(row["id"]),
                "learningUnitId": unit_id,
                "state": str(row["state"]),
                "dueAt": row["due_at"],
            }
        )
    for row in future_rows:
        base.setdefault(
            str(row["learning_unit_id"]),
            {"dueReviewCount": 0, "dueItems": [], "nextDueAt": None},
        )["nextDueAt"] = row["next_due"]
    for payload in base.values():
        payload["dueReviewCount"] = len(payload["dueItems"])
    return base


def list_due_reviews_for_document(
    document_id: str, *, db_path: Path | str, now: str | None = None
) -> dict[str, dict[str, Any]]:
    """Read-only due-review projection for every unit of one document.

    Public entry for the learning-unit list (BA-4): resolves the document's unit
    ids, then delegates to :func:`due_review_batch` for the single batched query.
    """
    identifier = _require_id(document_id, what="资料标识")
    with _readable(db_path) as conn:
        document = conn.execute(
            "SELECT 1 FROM documents WHERE id = ?;", (identifier,)
        ).fetchone()
        if document is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "资料不存在。", 404)
        unit_rows = conn.execute(
            "SELECT id FROM learning_units WHERE document_id = ? ORDER BY id ASC;",
            (identifier,),
        ).fetchall()
        return due_review_batch(
            conn, (str(row["id"]) for row in unit_rows), now=now
        )


def _due_review_for_thread(
    conn: sqlite3.Connection, thread: sqlite3.Row, *, now: str | None = None
) -> dict[str, Any]:
    source = _load_json(thread["source_json"], None)
    unit_id = None if source is None else source.get("learningUnitId")
    if unit_id is None:
        return {"dueReviewCount": 0, "dueItems": [], "nextDueAt": None}
    return due_review_batch(conn, [str(unit_id)], now=now)[str(unit_id)]
