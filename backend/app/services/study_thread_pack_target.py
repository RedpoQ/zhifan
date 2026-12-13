"""What a pack practises, and the text its model prompt may read.

Split out of ``study_thread_practice_pack`` because it is a different job from
running a pack command: this module answers two questions for the command that
does — *which target does this thread's pack belong to* (a chapter of a document,
or a sealed Objective version that names no material, #718), and *what source
text may the model see* for that target. It writes nothing: both readers open no
transaction of their own and every statement here is a read.

The target names a review scope too; the card identity of that scope stays
``release_projection_service.practice_card_id``'s and no module spells one of its
own (#577).
"""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.services import note_service
from app.services.study_thread_common import (
    StudyThreadError,
    load_json,
)
from app.services.study_thread_scope import (
    SOURCE_KIND_DOCUMENT,
    source_kind,
    source_status,
)
from app.storage.goal_objective_repository import get_objective_version
from app.storage.repositories import get_learning_unit

MAX_PACK_SOURCE_CHARS = 6000


@dataclass(frozen=True)
class PackTarget:
    """What one pack practises: a LearningUnit chapter, or an Objective version.

    Two sources, one pack (#718). The unit branch is the material journey and
    keeps its cache identity ``(unit, document revision)``. The objective branch
    practises a *sealed* version that names no material, so the version id is the
    whole identity and ``content_revision_id`` stays empty — a new seal changes
    the pointer, hence the identity, exactly like a document reprocess does for a
    chapter.

    Exactly one of the two ids is set; :func:`pack_target` is the only
    constructor, so the two nullable fields carry the same wire shape the pack
    receipt and the submission receipt use instead of a second vocabulary. The
    target names a review scope too, and that scope's card identity stays
    ``release_projection_service.practice_card_id``'s (#577).
    """

    unit_id: str | None
    objective_version_id: str | None
    content_revision_id: str


def _thread_unit_text(conn: sqlite3.Connection, unit: sqlite3.Row) -> str:
    """The unit's own chunk text, bounded for a model prompt (read-only)."""
    refs = load_json(unit["source_refs_json"], [])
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
        "SELECT id, content FROM chunks "
        f"WHERE document_id = ? AND id IN ({placeholders});",
        (str(unit["document_id"]), *ids),
    ).fetchall()
    by_id = {str(row["id"]): str(row["content"] or "") for row in rows}
    return "\n".join(by_id.get(chunk_id, "") for chunk_id in ids)[
        :MAX_PACK_SOURCE_CHARS
    ]


def pack_target(thread: sqlite3.Row) -> PackTarget | None:
    """The target this thread's pack belongs to, or ``None`` when it names none.

    A document range is the material journey and wins, so an existing unit-bound
    thread keeps its exact behaviour even after it seals a version. Every other
    thread (no source, or a conversation context) may practise the Objective
    version it last sealed in this thread (#718).
    """
    source = load_json(thread["source_json"], None)
    if source_kind(source) == SOURCE_KIND_DOCUMENT:
        material = dict(source)
        return PackTarget(
            unit_id=str(material["learningUnitId"]),
            objective_version_id=None,
            content_revision_id=str(material.get("contentRevisionId") or ""),
        )
    version_id = thread["objective_version_id"]
    if version_id is None:
        return None
    return PackTarget(
        unit_id=None, objective_version_id=str(version_id), content_revision_id=""
    )


def objective_version_is_sealed(
    conn: sqlite3.Connection, objective_version_id: str
) -> bool:
    """Whether the version a target names is still one sealed row.

    Sealed versions are immutable and never deleted, so this is a read of the
    pointer's integrity, not a liveness check.
    """
    return get_objective_version(conn, objective_version_id) is not None


def require_pack_target(conn: sqlite3.Connection, thread: sqlite3.Row) -> PackTarget:
    """The pack target, refused when the thread has none or it is unusable.

    The Objective pointer is the thread's own (#153), so the refusal here is the
    pointer's integrity: the version it names must still be one sealed row, or the
    pack would practise nothing.
    """
    target = pack_target(thread)
    if target is None:
        raise StudyThreadError(
            "INVALID_STUDY_THREAD_INPUT",
            "线程还没有绑定资料单元或能力目标，不能使用结构化题包。",
            422,
            details={"detail": "thread_has_no_source_unit"},
        )
    if target.objective_version_id is not None:
        if not objective_version_is_sealed(conn, target.objective_version_id):
            raise StudyThreadError(
                "INVALID_STUDY_THREAD_INPUT",
                "线程的能力目标版本已失效，请重新密封能力目标后再使用题包。",
                422,
                details={"detail": "objective_version_unavailable"},
            )
        return target
    status, detail = source_status(conn, load_json(thread["source_json"], None))
    if status != "ready":
        raise StudyThreadError(
            "INVALID_STUDY_THREAD_INPUT",
            "线程的资料定位已失效，请重新绑定原文后再使用题包。",
            422,
            details={"status": status, "detail": detail},
        )
    return target


def _objective_version_text(
    conn: sqlite3.Connection, objective_version_id: str
) -> str:
    """The sealed version's own words, bounded for a model prompt (read-only).

    A material-free Objective has no chapter text: its action and content text
    *are* the whole frozen definition, so they are what the pack practises.
    """
    version = get_objective_version(conn, objective_version_id)
    if version is None:
        return ""
    parts = [
        str(version["action_text"] or "").strip(),
        str(version["content_text"] or "").strip(),
    ]
    return "\n".join(part for part in parts if part)[:MAX_PACK_SOURCE_CHARS]


def read_pack_inputs(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> tuple[PackTarget, str, dict[str, Any] | None]:
    """``(target, source_text, note)`` for a real generation miss."""
    target = require_pack_target(conn, thread)
    if target.unit_id is not None:
        unit = get_learning_unit(conn, target.unit_id)
        if unit is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "学习单元不存在。", 404)
        source_text = _thread_unit_text(conn, unit)
    else:
        source_text = _objective_version_text(conn, str(target.objective_version_id))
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
    return target, source_text, note
