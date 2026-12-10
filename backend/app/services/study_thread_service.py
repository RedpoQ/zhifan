"""Thread identity, versioned edits, and learning history.

A thread stores pointers and confirmed steps. Notes, source content, review
responses, and conversations stay with their respective owners. Thread writes
use those owners' in-transaction operations and commit the command receipt
with the change. Bundle reads use a read-only snapshot.
"""
from __future__ import annotations

import base64
import binascii
import json
import sqlite3
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.services import (
    note_service,
)
from app.services import (
    study_thread_challenge as challenge_service,
)
from app.services import (
    study_thread_challenge_feedback as challenge_feedback_service,
)
from app.services import (
    study_thread_practice_pack as practice_pack,
)
from app.services.agent_store_sqlite import create_conversation_in_tx
from app.services.study_thread_bundle import build_thread_bundle, schedule_projection
from app.services.study_thread_challenge_feedback import model_comment as _model_comment
from app.services.study_thread_challenge_projection import (
    get_challenge_submission as get_challenge_submission,  # noqa: PLC0414
)
from app.services.study_thread_challenge_projection import (
    list_practice_questions as list_practice_questions,  # noqa: PLC0414
)
from app.services.study_thread_checkpoints import (
    append_checkpoint_in_tx,
    checkpoint_dict,
)
from app.services.study_thread_common import (
    ALREADY_APPLIED as ALREADY_APPLIED,  # noqa: PLC0414
)
from app.services.study_thread_common import (
    APPLIED as APPLIED,  # noqa: PLC0414
)
from app.services.study_thread_common import (
    DEFAULT_CHECKPOINT_LIMIT as DEFAULT_CHECKPOINT_LIMIT,  # noqa: PLC0414
)
from app.services.study_thread_common import (
    MAX_ANSWER_LENGTH as MAX_ANSWER_LENGTH,  # noqa: PLC0414
)
from app.services.study_thread_common import (
    MAX_ID_LENGTH as MAX_ID_LENGTH,  # noqa: PLC0414
)
from app.services.study_thread_common import (
    MAX_PROMPT_LENGTH as MAX_PROMPT_LENGTH,  # noqa: PLC0414
)
from app.services.study_thread_common import (
    MAX_QUOTE_LENGTH as MAX_QUOTE_LENGTH,  # noqa: PLC0414
)
from app.services.study_thread_common import (
    MAX_SUMMARY_LENGTH as MAX_SUMMARY_LENGTH,  # noqa: PLC0414
)
from app.services.study_thread_common import (
    REUSED as REUSED,  # noqa: PLC0414
)
from app.services.study_thread_common import (
    StudyThreadError as StudyThreadError,  # noqa: PLC0414
)
from app.services.study_thread_common import (
    load_json,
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
from app.services.study_thread_common import (
    now_iso as _now,
)
from app.services.study_thread_due_review import (
    due_review_batch as due_review_batch,  # noqa: PLC0414
)
from app.services.study_thread_due_review import (
    due_review_for_thread,
)
from app.services.study_thread_due_review import (
    list_due_reviews_for_document as list_due_reviews_for_document,  # noqa: PLC0414
)
from app.services.study_thread_practice_pack import (
    PACK_COMMAND as PACK_COMMAND,  # noqa: PLC0414
)
from app.services.study_thread_practice_pack import (
    generate_pack_from_model as _pack_model_generation,
)
from app.services.study_thread_practice_pack import (
    get_practice_pack as get_practice_pack,  # noqa: PLC0414
)
from app.services.study_thread_practice_pack import (
    pack_content_fingerprint as _pack_content_fingerprint,  # noqa: F401
)
from app.services.study_thread_practice_pack import (
    pack_receipt_key as _pack_receipt_key,  # noqa: F401
)
from app.services.study_thread_practice_pack import (
    read_pack_inputs as _pack_inputs,
)
from app.services.study_thread_practice_pack import (
    submit_practice_pack_item as submit_practice_pack_item,  # noqa: PLC0414
)
from app.services.study_thread_receipts import (
    fingerprint_payload,
    replay_receipt,
    require_key,
    store_receipt,
)
from app.services.study_thread_receipts import (
    fingerprint_payload as _fingerprint,  # noqa: F401
)
from app.services.study_thread_scope import (
    SOURCE_KIND_CONVERSATION,
    SOURCE_KIND_DOCUMENT,
    freeze_source,
    require_source,
    source_json,
    source_kind,
)
from app.storage import database as storage_database
from app.storage.study_thread_repository import (
    UNSET,
    get_current_unit_thread,
    insert_thread,
)
from app.storage.study_thread_repository import (
    get_thread as _get_thread_row,
)
from app.storage.study_thread_repository import (
    list_threads as _list_thread_rows,
)
from app.storage.study_thread_repository import (
    update_thread as _update_thread_row,
)

ENTRY_KINDS: tuple[str, ...] = (
    "learning_record",
    "open_question",
    "correction",
    "next_action",
    "challenge_result",
)

MAX_TITLE_LENGTH = 200
MAX_PROBLEM_LENGTH = 4000
MAX_EVIDENCE_LENGTH = 4000
MAX_NOTE_APPEND_LENGTH = 20000

DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200
MAX_CHECKPOINT_LIMIT = 100


def default_db_path() -> Path:
    return storage_database.get_default_database_path()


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
    with readable_thread_connection(db_path) as conn:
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
            summary = thread_dict(row)
            summary["schedule"] = schedule_projection(conn, row)
            due = due_review_for_thread(conn, row, now=now)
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
    identifier = require_id(thread_id, what="学习线程标识")
    if (
        isinstance(checkpoint_limit, bool)
        or not isinstance(checkpoint_limit, int)
        or checkpoint_limit < 1
    ):
        raise StudyThreadError("INVALID_STUDY_THREAD_INPUT", "经过条数必须是正整数。")
    bounded = min(checkpoint_limit, MAX_CHECKPOINT_LIMIT)
    with readable_thread_connection(db_path) as conn:
        row = _get_thread_row(conn, identifier)
        if row is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "学习线程不存在。", 404)
        return build_thread_bundle(conn, row, checkpoint_limit=bounded)


def _note_title(title: str | None, problem_statement: str) -> str:
    if title is not None:
        return title
    preview = problem_statement.strip().splitlines()[0]
    return preview[:40] or "学习线程"


def _write_thread_in_tx(
    conn: sqlite3.Connection,
    *,
    identifier: str,
    title: str | None,
    statement: str,
    frozen_source: Mapping[str, Any] | None,
    conversation_id: str,
    start_conversation: str | None,
    requested_note: str | None,
    timestamp: str,
    explicit_start: bool,
) -> sqlite3.Row:
    """Write the thread and the note and conversation it starts with.

    One unit of work: the artifact note, the coach conversation and the thread
    row exist together when the caller commits, and a rollback removes all
    three. Only called from inside a transaction the caller opened.
    """
    if requested_note is not None:
        existing = note_service.get_note_in_tx(conn, requested_note)
        if existing is None or existing["deletedAt"] is not None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "笔记不存在或已删除。", 404)
        artifact_note_id = existing["id"]
    else:
        created_note = note_service.create_note_in_tx(
            conn,
            title=_note_title(title, statement),
            body_markdown="",
            timestamp=timestamp,
        )
        artifact_note_id = created_note["note"]["id"]
    if start_conversation is None:
        create_conversation_in_tx(
            conn,
            conversation_id=conversation_id,
            title=_note_title(title, statement),
            created_at=timestamp,
            updated_at=timestamp,
        )
    insert_thread(
        conn,
        id=identifier,
        title=title,
        problem_statement=statement,
        revision=1,
        source_json=source_json(frozen_source),
        note_id=artifact_note_id,
        conversation_id=conversation_id,
        checkpoint_summary=None,
        next_action=None,
        created_at=timestamp,
        updated_at=timestamp,
        explicit_start=explicit_start,
    )
    return require_thread(conn, identifier)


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
    statement = require_text(
        problem_statement,
        code="INVALID_STUDY_THREAD_INPUT",
        message="课题不能为空。",
        max_length=MAX_PROBLEM_LENGTH,
    )
    clean_title = optional_text(
        title,
        code="INVALID_STUDY_THREAD_INPUT",
        message="标题不能为空。",
        max_length=MAX_TITLE_LENGTH,
    )
    key = require_key(idempotency_key)
    normalized_source = require_source(source)
    requested_note = None if note_id is None else require_id(note_id, what="笔记标识")
    requested_thread = None if thread_id is None else require_id(thread_id, what="学习线程标识")
    fingerprint = fingerprint_payload(
        {
            "op": "create_thread",
            "threadId": requested_thread,
            "problemStatement": statement,
            "title": clean_title,
            "sourceRef": normalized_source,
            "noteId": requested_note,
        }
    )
    # A conversation context *is* the thread's coach conversation, not a copy of
    # it: the frozen sourceRef points at the Agent owner's row and the messages
    # stay there. Every other start creates the thread's conversation below.
    start_conversation = (
        str(normalized_source["conversationId"])
        if source_kind(normalized_source) == SOURCE_KIND_CONVERSATION
        else None
    )
    identifier = requested_thread or f"thread-{uuid.uuid4().hex}"
    conversation_id = start_conversation or f"conversation-{uuid.uuid4().hex}"
    timestamp = _now()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        if _get_thread_row(conn, identifier) is not None:
            raise StudyThreadError(
                "IDEMPOTENCY_CONFLICT",
                "学习线程标识已存在，请改用新的标识。",
                409,
                details={"threadId": identifier},
            )
        frozen_source = freeze_source(conn, normalized_source)
        thread = _write_thread_in_tx(
            conn,
            identifier=identifier,
            title=clean_title,
            statement=statement,
            frozen_source=frozen_source,
            conversation_id=conversation_id,
            start_conversation=start_conversation,
            requested_note=requested_note,
            timestamp=timestamp,
            explicit_start=True,
        )
        result = {
            "status": APPLIED,
            "bundle": build_thread_bundle(conn, thread, checkpoint_limit=DEFAULT_CHECKPOINT_LIMIT),
        }
        store_receipt(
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


OPEN_UNIT_COMMAND = "open_unit_thread"


def _require_unit_source(source: Mapping[str, Any] | None) -> dict[str, Any]:
    """The ordinary open is defined for one learning unit of one document.

    A conversation context and a bare goal are their own starting points with
    their own rules; folding them into "the unit's thread" would invent a reuse
    rule that has no unit to reuse.
    """
    normalized = require_source(source)
    if source_kind(normalized) != SOURCE_KIND_DOCUMENT:
        raise StudyThreadError(
            "INVALID_SOURCE_REF",
            "按资料单元打开需要 documentId 和 learningUnitId。",
        )
    return normalized


def open_unit_thread(
    *,
    problem_statement: str,
    db_path: Path | str,
    idempotency_key: str,
    source: Mapping[str, Any] | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Open the thread a material unit already has, otherwise start it.

    The reuse decision belongs here, inside the same write transaction that
    would create the thread: two clients opening one unit at the same moment
    serialize on ``BEGIN IMMEDIATE``, and the second one sees the first one's
    row instead of creating a second thread, artifact note and conversation.
    The caller's key stays a retry key; it is never the correctness source.
    """
    statement = require_text(
        problem_statement,
        code="INVALID_STUDY_THREAD_INPUT",
        message="课题不能为空。",
        max_length=MAX_PROBLEM_LENGTH,
    )
    clean_title = optional_text(
        title,
        code="INVALID_STUDY_THREAD_INPUT",
        message="标题不能为空。",
        max_length=MAX_TITLE_LENGTH,
    )
    key = require_key(idempotency_key)
    normalized_source = _require_unit_source(source)
    # Fingerprinted before the revision is resolved: a retry of the same open
    # must replay even after the material was reprocessed underneath it.
    fingerprint = fingerprint_payload(
        {
            "op": OPEN_UNIT_COMMAND,
            "sourceRef": {
                key: normalized_source[key]
                for key in ("documentId", "learningUnitId", "chunkId")
                if key in normalized_source
            },
            "problemStatement": statement,
            "title": clean_title,
        }
    )
    timestamp = _now()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        frozen_source = freeze_source(conn, normalized_source)
        existing = get_current_unit_thread(
            conn,
            document_id=frozen_source["documentId"],
            learning_unit_id=frozen_source["learningUnitId"],
        )
        if existing is not None:
            result = {
                "status": REUSED,
                "bundle": build_thread_bundle(
                    conn, existing, checkpoint_limit=DEFAULT_CHECKPOINT_LIMIT
                ),
            }
            conn.commit()
            return result
        identifier = f"thread-{uuid.uuid4().hex}"
        thread = _write_thread_in_tx(
            conn,
            identifier=identifier,
            title=clean_title,
            statement=statement,
            frozen_source=frozen_source,
            conversation_id=f"conversation-{uuid.uuid4().hex}",
            start_conversation=None,
            requested_note=None,
            timestamp=timestamp,
            explicit_start=False,
        )
        result = {
            "status": APPLIED,
            "bundle": build_thread_bundle(conn, thread, checkpoint_limit=DEFAULT_CHECKPOINT_LIMIT),
        }
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=OPEN_UNIT_COMMAND,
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
    identifier = require_id(thread_id, what="学习线程标识")
    key = require_key(idempotency_key)
    expected = require_revision(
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
        changes["title"] = optional_text(
            title,
            code="INVALID_STUDY_THREAD_INPUT",
            message="标题不能为空。",
            max_length=MAX_TITLE_LENGTH,
        )
    if problem_statement is not UNSET:
        changes["problem_statement"] = require_text(
            problem_statement,
            code="INVALID_STUDY_THREAD_INPUT",
            message="课题不能为空。",
            max_length=MAX_PROBLEM_LENGTH,
        )
    if source is not UNSET:
        changes["source"] = require_source(source)
    if note_id is not UNSET:
        changes["note_id"] = (
            None if note_id is None else require_id(note_id, what="笔记标识")
        )
    if checkpoint_summary is not UNSET:
        changes["checkpoint_summary"] = optional_text(
            checkpoint_summary,
            code="INVALID_STUDY_THREAD_INPUT",
            message="断点不能为空。",
            max_length=MAX_SUMMARY_LENGTH,
        )
    if next_action is not UNSET:
        changes["next_action"] = optional_text(
            next_action,
            code="INVALID_STUDY_THREAD_INPUT",
            message="下一步不能为空。",
            max_length=MAX_SUMMARY_LENGTH,
        )

    fingerprint = fingerprint_payload(
        {
            "op": "update_thread",
            "threadId": identifier,
            "expectedThreadRevision": expected,
            **changes,
        }
    )
    timestamp = _now()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            raise revision_conflict(thread)
        frozen_source = (
            freeze_source(conn, changes["source"]) if "source" in changes else UNSET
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
                UNSET if frozen_source is UNSET else source_json(frozen_source)
            ),
            note_id=changes.get("note_id", UNSET),
        )
        if updated != 1:
            raise revision_conflict(require_thread(conn, identifier))
        updated_thread = require_thread(conn, identifier)
        result = {"status": APPLIED, "thread": thread_dict(updated_thread)}
        store_receipt(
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
    identifier = require_id(thread_id, what="学习线程标识")
    key = require_key(idempotency_key)
    expected = require_revision(
        expected_thread_revision, field="expectedThreadRevision"
    )
    if entry_kind not in ENTRY_KINDS:
        raise StudyThreadError(
            "INVALID_CHECKPOINT",
            f"不支持的经过类型：{entry_kind}。",
        )
    quote = optional_text(
        learner_quote,
        code="INVALID_CHECKPOINT",
        message="学习者原话不能为空。",
        max_length=MAX_QUOTE_LENGTH,
    )
    if entry_kind != "challenge_result" and quote is None:
        raise StudyThreadError("INVALID_CHECKPOINT", "这条经过需要一段学习者原话。")
    evidence = optional_text(
        evidence_quote,
        code="INVALID_CHECKPOINT",
        message="证据引文不能为空。",
        max_length=MAX_EVIDENCE_LENGTH,
    )
    summary = (
        UNSET
        if checkpoint_summary is UNSET
        else optional_text(
            checkpoint_summary,
            code="INVALID_CHECKPOINT",
            message="断点不能为空。",
            max_length=MAX_SUMMARY_LENGTH,
        )
    )
    action = (
        UNSET
        if next_action is UNSET
        else optional_text(
            next_action,
            code="INVALID_CHECKPOINT",
            message="下一步不能为空。",
            max_length=MAX_SUMMARY_LENGTH,
        )
    )
    normalized_source = UNSET if source is UNSET else require_source(source)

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
            "expectedRevision": require_revision(
                note["expectedRevision"], field="expectedNoteRevision"
            ),
            "appendMarkdown": require_text(
                note.get("appendMarkdown"),
                code="INVALID_NOTE_APPEND",
                message="追加内容不能为空。",
                max_length=MAX_NOTE_APPEND_LENGTH,
            ),
        }

    fingerprint = fingerprint_payload(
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

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            raise revision_conflict(thread)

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
            load_json(thread["source_json"], None)
            if normalized_source is UNSET
            else normalized_source
        )
        checkpoint = append_checkpoint_in_tx(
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
            raise revision_conflict(require_thread(conn, identifier))
        updated_thread = require_thread(conn, identifier)
        result = {
            "status": APPLIED,
            "checkpoint": checkpoint_dict(checkpoint),
            "thread": thread_dict(updated_thread),
            "note": updated_note,
        }
        store_receipt(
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


# Compatibility entry points for existing Python callers. The feature modules
# own the commands and accept the original clock and model hooks here.
def generate_structured_practice_pack(
    thread_id: str,
    *,
    db_path: Path | str,
    focus_hint: str | None = None,
    regenerate: bool = False,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Preserve the original Python entry point and its generation hooks."""
    return practice_pack.generate_structured_practice_pack(
        thread_id,
        db_path=db_path,
        focus_hint=focus_hint,
        regenerate=regenerate,
        idempotency_key=idempotency_key,
        read_inputs=_pack_inputs,
        generate=_pack_model_generation,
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
    allow_active_reuse: bool = True,
) -> dict[str, Any]:
    return challenge_service.start_challenge(
        thread_id,
        db_path=db_path,
        idempotency_key=idempotency_key,
        expected_thread_revision=expected_thread_revision,
        mode=mode,
        prompt_body=prompt_body,
        target_source=target_source,
        focus_hint=focus_hint,
        practice_question_id=practice_question_id,
        allow_active_reuse=allow_active_reuse,
        clock=_now,
    )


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
    return challenge_service.submit_challenge(
        thread_id,
        prompt_id,
        db_path=db_path,
        idempotency_key=idempotency_key,
        answer_text=answer_text,
        note_revision=note_revision,
        selected_option_keys=selected_option_keys,
        clock=_now,
    )


def record_challenge_feedback(
    thread_id: str,
    prompt_id: str,
    *,
    db_path: Path | str,
) -> dict[str, Any]:
    return challenge_feedback_service.record_challenge_feedback(
        thread_id,
        prompt_id,
        db_path=db_path,
        comment=_model_comment,
    )
