"""What a pack practises, and the text its model prompt may read.

Split out of ``study_thread_practice_pack`` because it is a different job from
running a pack command: this module answers two questions for the command that
does — *which target does this thread's pack belong to* (a chapter of a document,
a sealed Objective version that names no material, #718, or the thread's own
explainer artifact, #782), and *what source text may the model see* for that
target. It writes nothing: both readers open no transaction of their own and
every statement here is a read.

The target names a review scope too; the card identity of that scope stays
``release_projection_service.practice_card_id``'s and no module spells one of its
own (#577).

Ordinary practice without material (#782) is the third branch: a thread that has
no chapter and no sealed Objective may still practise what its own explainer
already explained. The explainer is *not* user material, so it travels with its
``materialScope`` marker and never takes the ``sourceText`` slot — the model is
told which of the two it is reading. Its identity is the artifact id plus the
artifact revision, so regenerating the explanation makes a new pack identity
instead of serving the previous pack's questions.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.services import (
    artifact_service,
    interactive_explainer_service,
    model_access,
    note_service,
)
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
from app.storage.note_repository import list_note_revisions
from app.storage.repositories import get_learning_unit
from app.storage.study_thread_repository import (
    get_thread,
    latest_thread_command_receipt,
    list_thread_receipt_results,
)

MAX_PACK_SOURCE_CHARS = 6000
MAX_EXPLAINER_SUMMARY_CHARS = 1800
MAX_EXPLAINER_BLOCK_CHARS = 240
MAX_EXPLAINER_BLOCKS = 6
MAX_EXPLAINER_TITLE_CHARS = 200


@dataclass(frozen=True)
class ExplainerContext:
    """The thread's current explanation, bounded, with its source boundary.

    ``material_scope`` is the explainer owner's own marker (``material``: the
    explanation was written from the learner's material; ``none``: it was written
    from general knowledge). It travels with the text so no prompt has to guess,
    and so a no-material explanation is never described as the learner's material
    (#782). ``summary`` and ``blocks`` are already bounded for a model prompt.
    """

    artifact_id: str
    revision: int
    material_scope: str
    title: str
    summary: str
    blocks: tuple[str, ...]

    @property
    def identity(self) -> str:
        """Pack-target identity: the artifact *and* the revision it was read at."""

        return f"explainer:{self.artifact_id}:r{self.revision}"

    def prompt_payload(self) -> dict[str, Any]:
        """What a model prompt may read: bounded text + which kind of source it is."""

        return {
            "source": "explainer",
            "materialScope": self.material_scope,
            "title": self.title,
            "summary": self.summary,
            "steps": list(self.blocks),
        }


def _bounded_blocks(document: Mapping[str, Any]) -> tuple[str, ...]:
    """The explanation's own step/block texts, bounded and de-duplicated."""

    blocks: list[str] = []
    fallback = document.get("fallbackBlocks")
    if isinstance(fallback, list):
        for raw in fallback:
            if not isinstance(raw, Mapping):
                continue
            text = str(raw.get("text") or "").strip()[:MAX_EXPLAINER_BLOCK_CHARS]
            if text and text not in blocks:
                blocks.append(text)
            if len(blocks) >= MAX_EXPLAINER_BLOCKS:
                break
    return tuple(blocks)


def _explainer_context_from_artifact(
    artifact: Mapping[str, Any] | None,
) -> ExplainerContext | None:
    if not isinstance(artifact, Mapping):
        return None
    document = artifact.get("document")
    if not isinstance(document, Mapping):
        return None
    summary = str(document.get("summaryMarkdown") or "").strip()
    artifact_id = str(artifact.get("artifactId") or "").strip()
    if not artifact_id or not summary:
        return None
    try:
        revision = int(artifact.get("revision") or 0)
    except (TypeError, ValueError):
        return None
    if revision <= 0:
        return None
    scope = str(document.get("materialScope") or "none")
    return ExplainerContext(
        artifact_id=artifact_id,
        revision=revision,
        material_scope=scope,
        title=str(document.get("title") or "")[:MAX_EXPLAINER_TITLE_CHARS],
        summary=summary[:MAX_EXPLAINER_SUMMARY_CHARS],
        blocks=_bounded_blocks(document),
    )


def _explainer_artifact_from_read(
    *, thread_id: str, db_path: Path | str | None, check_model: bool = False
) -> tuple[Mapping[str, Any] | None, dict[str, Any] | None]:
    try:
        envelope = interactive_explainer_service.get_unit_explanation(
            study_thread_id=thread_id, db_path=db_path, check_model=check_model
        )
    except model_access.ModelUnavailable as exc:
        return None, {"status": "model_unavailable", "error": exc.body()}
    except interactive_explainer_service.ExplainerError as exc:
        if check_model and exc.code == "RESOURCE_NOT_FOUND":
            return None, {"status": "missing"}
        return None, None
    except (sqlite3.Error, ValueError):
        return None, None
    artifact = envelope.get("artifact") if isinstance(envelope, Mapping) else None
    return (artifact if isinstance(artifact, Mapping) else None), None


def read_explainer_context(
    *, thread_id: str, db_path: Path | str | None = None
) -> ExplainerContext | None:
    """The thread's current explanation as a bounded context, or ``None``.

    One read of the explainer owner's public read entry (never the generator), so
    this module inherits its cache key and its ``materialScope`` marker instead of
    re-deriving either. A thread with no explanation yet, or one the explainer
    owner refuses (a chapter that moved, a row from an older build), simply has
    no context: practice falls back to whatever target it does have.
    """

    artifact, _ = _explainer_artifact_from_read(thread_id=thread_id, db_path=db_path)
    return _explainer_context_from_artifact(artifact)


def _read_explainer_artifact_view(
    *,
    artifact_id: str,
    revision: int | None = None,
    db_path: Path | str | None = None,
) -> Mapping[str, Any] | None:
    if db_path is None or not artifact_id.strip():
        return None
    try:
        artifact = artifact_service.get_artifact_view(
            artifact_id, revision=revision, db_path=db_path
        )
    except (artifact_service.ArtifactError, sqlite3.Error, ValueError):
        return None
    return artifact if isinstance(artifact, Mapping) else None


def read_explainer_artifact(
    *,
    artifact_id: str,
    revision: int | None = None,
    db_path: Path | str | None = None,
) -> ExplainerContext | None:
    """Read an explainer artifact directly by id when its draft fingerprint moved."""

    artifact = _read_explainer_artifact_view(
        artifact_id=artifact_id, revision=revision, db_path=db_path
    )
    return _explainer_context_from_artifact(artifact)


def _connection_db_path(conn: sqlite3.Connection) -> Path | None:
    """The database file this read connection is open on, if it is a file at all."""

    try:
        rows = conn.execute("PRAGMA database_list;").fetchall()
    except sqlite3.Error:
        return None
    for row in rows:
        if str(row[1]) == "main" and row[2]:
            return Path(str(row[2]))
    return None


def _artifact_names_thread(artifact: Mapping[str, Any], thread_id: str) -> bool:
    sources = artifact.get("sources")
    if not isinstance(sources, list):
        return False
    return any(
        isinstance(source, Mapping)
        and source.get("kind") == "study_thread"
        and str(source.get("id") or "") == thread_id
        for source in sources
    )


def _receipt_thread_snapshot(result: object) -> Mapping[str, Any] | None:
    if not isinstance(result, Mapping):
        return None
    snapshot = result.get("thread")
    if not isinstance(snapshot, Mapping):
        bundle = result.get("bundle")
        snapshot = bundle.get("thread") if isinstance(bundle, Mapping) else None
    return snapshot if isinstance(snapshot, Mapping) else None


def _thread_draft_candidates(
    conn: sqlite3.Connection, note_id: object
) -> tuple[str, ...]:
    drafts: list[str] = [""]
    if not note_id:
        return tuple(drafts)
    limit = interactive_explainer_service.MAX_DRAFT_CHARS
    for row in list_note_revisions(conn, str(note_id)):
        draft = str(row["body_markdown"] or "").strip()[:limit]
        if draft not in drafts:
            drafts.append(draft)
    try:
        note = note_service.get_note_in_tx(conn, str(note_id))
    except (sqlite3.Error, ValueError):
        note = None
    if note is not None and note.get("deletedAt") is None:
        draft = str(note.get("bodyMarkdown") or "").strip()[:limit]
        if draft not in drafts:
            drafts.append(draft)
    return tuple(drafts)


def _thread_source_or_note_changed_since(
    conn: sqlite3.Connection, thread: sqlite3.Row, generated_at: str
) -> bool:
    previous: tuple[object, object] | None = None
    for row in list_thread_receipt_results(conn, str(thread["id"])):
        snapshot = _receipt_thread_snapshot(load_json(row["result_json"], None))
        if snapshot is None:
            continue
        marker = (snapshot.get("sourceRef"), snapshot.get("noteId"))
        if previous is None:
            previous = marker
            continue
        if marker != previous:
            if str(row["created_at"] or "") >= generated_at:
                return True
            previous = marker
    if previous is None:
        return True
    return previous != (load_json(thread["source_json"], None), thread["note_id"])


def _artifact_matches_current_thread(
    artifact: Mapping[str, Any], thread: sqlite3.Row, conn: sqlite3.Connection
) -> bool:
    """Whether a no-material artifact still belongs to this thread's topic/source."""

    if not _artifact_names_thread(artifact, str(thread["id"])):
        return False
    document = artifact.get("document")
    if not isinstance(document, Mapping):
        return False
    if (
        str(document.get("materialScope") or "none")
        != interactive_explainer_service.MATERIAL_SCOPE_NONE
    ):
        return False
    stored = document.get("threadContentFingerprint")
    if not isinstance(stored, str) or not stored:
        return False
    source = load_json(thread["source_json"], None)
    if source_kind(source) == SOURCE_KIND_DOCUMENT:
        return False
    title = thread["title"]
    statement = thread["problem_statement"]
    if not any(
        interactive_explainer_service.content_fingerprint(title, statement, draft)
        == stored
        for draft in _thread_draft_candidates(conn, thread["note_id"])
    ):
        return False
    generated_at = artifact.get("updatedAt") or artifact.get("createdAt")
    if not isinstance(generated_at, str) or not generated_at:
        return False
    return not _thread_source_or_note_changed_since(conn, thread, generated_at)


def _latest_thread_explainer_artifact_id(
    conn: sqlite3.Connection, thread_id: str
) -> str | None:
    """The newest live explainer artifact whose source identity names this thread."""

    try:
        rows = conn.execute(
            "SELECT id, sources_json FROM artifacts "
            "WHERE id NOT LIKE '%@%' AND kind = 'lesson' "
            "AND renderer_kind = 'interactive_html' AND sources_json LIKE ? "
            "ORDER BY updated_at DESC, rowid DESC;",
            (f"%{thread_id}%",),
        ).fetchall()
    except sqlite3.Error:
        return None
    for row in rows:
        sources = load_json(row["sources_json"], [])
        if not isinstance(sources, list):
            continue
        if any(
            isinstance(source, Mapping)
            and source.get("kind") == "study_thread"
            and str(source.get("id") or "") == thread_id
            for source in sources
        ):
            return str(row["id"])
    return None


def _recovered_explainer_context_for_connection(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> ExplainerContext | None:
    """The thread's latest stored explanation when only its note draft moved."""

    db_path = _connection_db_path(conn)
    thread_id = str(thread["id"])
    artifact_id = _latest_thread_explainer_artifact_id(conn, thread_id)
    if db_path is None or artifact_id is None:
        return None
    artifact = _read_explainer_artifact_view(artifact_id=artifact_id, db_path=db_path)
    if artifact is None or not _artifact_matches_current_thread(artifact, thread, conn):
        return None
    return _explainer_context_from_artifact(artifact)


def explainer_context_for_connection(
    conn: sqlite3.Connection,
    thread_id: str,
    *,
    thread: sqlite3.Row | None = None,
    check_model: bool = False,
) -> tuple[ExplainerContext | None, dict[str, Any] | None]:
    """The explainer context for a read that only holds a connection.

    A note edit shifts the no-material draft fingerprint so the explainer owner's
    draft-keyed read misses. The thread's latest stored artifact is then the
    current explanation *version*, and only its own current revision counts when
    the same topic and source still hold.
    """

    db_path = _connection_db_path(conn)
    row = thread if thread is not None else get_thread(conn, thread_id)
    artifact, miss = _explainer_artifact_from_read(
        thread_id=thread_id, db_path=db_path, check_model=check_model
    )
    if artifact is not None:
        context = _explainer_context_from_artifact(artifact)
        if context is not None:
            if (
                context.material_scope
                != interactive_explainer_service.MATERIAL_SCOPE_NONE
            ):
                return context, None
            if row is not None and _artifact_matches_current_thread(
                artifact, row, conn
            ):
                return context, None
    if row is None:
        return None, miss
    return _recovered_explainer_context_for_connection(conn, row), miss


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
    explainer: ExplainerContext | None = None

    @property
    def is_explainer(self) -> bool:
        return self.explainer is not None or self.content_revision_id.startswith(
            "explainer:"
        )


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


def pack_target(
    thread: sqlite3.Row, *, explainer: ExplainerContext | None = None
) -> PackTarget | None:
    """The target this thread's pack belongs to, or ``None`` when it names none.

    A document range is the material journey and wins, so an existing unit-bound
    thread keeps its exact behaviour even after it seals a version. Every other
    thread (no source, or a conversation context) may practise the Objective
    version it last sealed in this thread (#718), and a thread that sealed none
    practises its own explanation (#782). ``explainer`` is passed in rather than
    read here because only the caller knows the database the read should use.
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
    if version_id is not None:
        return PackTarget(
            unit_id=None, objective_version_id=str(version_id), content_revision_id=""
        )
    if explainer is None:
        return None
    return PackTarget(
        unit_id=None,
        objective_version_id=None,
        content_revision_id=explainer.identity,
        explainer=explainer,
    )


def committed_explainer_pack_receipt(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> tuple[PackTarget, dict[str, Any]] | None:
    """Recover a committed explainer pack only at its artifact's current revision."""

    source = load_json(thread["source_json"], None)
    if source_kind(source) == SOURCE_KIND_DOCUMENT:
        return None
    if thread["objective_version_id"] is not None:
        return None
    row = latest_thread_command_receipt(
        conn, str(thread["id"]), "generate_structured_practice_pack"
    )
    if row is None:
        return None
    result = load_json(row["result_json"], None)
    if not isinstance(result, dict) or not isinstance(result.get("pack"), dict):
        return None
    if result.get("unitId") is not None or result.get("objectiveVersionId") is not None:
        return None
    pack = result["pack"]
    content_revision_id = str(result.get("contentRevisionId") or "")
    artifact_id = str(pack.get("explainerArtifactId") or "").strip()
    if not content_revision_id.startswith("explainer:") and not artifact_id:
        return None
    raw_revision = pack.get("explainerRevision")
    try:
        revision = int(raw_revision) if raw_revision is not None else None
    except (TypeError, ValueError):
        revision = None
    artifact = _read_explainer_artifact_view(
        artifact_id=artifact_id,
        db_path=_connection_db_path(conn),
    )
    if artifact is None or not _artifact_matches_current_thread(artifact, thread, conn):
        return None
    explainer = _explainer_context_from_artifact(artifact)
    if explainer is None:
        return None
    resolved_revision = content_revision_id or explainer.identity
    if resolved_revision != explainer.identity:
        return None
    if revision is not None and (revision <= 0 or revision != explainer.revision):
        return None
    target = PackTarget(
        unit_id=None,
        objective_version_id=None,
        content_revision_id=explainer.identity,
        explainer=explainer,
    )
    return target, pack


def resolve_pack_target(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> PackTarget | None:
    """The thread's pack target, reading the explainer only when it decides one.

    The material and Objective branches are answered from the thread row, so a
    thread that already had a target never pays for an explainer read.
    """

    target = pack_target(thread)
    if target is not None:
        return target
    explainer, _ = explainer_context_for_connection(
        conn, str(thread["id"]), thread=thread
    )
    if explainer is not None:
        return pack_target(thread, explainer=explainer)
    committed = committed_explainer_pack_receipt(conn, thread)
    return None if committed is None else committed[0]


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
    pack would practise nothing. The explainer branch (#782) has no material to
    lose: its liveness is the artifact revision the identity names.
    """
    target = resolve_pack_target(conn, thread)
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
    if target.is_explainer:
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
    """``(target, source_text, note)`` for a real generation miss.

    ``source_text`` is user material only. The explainer branch deliberately
    returns an empty string: its own text travels as the boundary-marked
    ``explainer`` context, not as material the learner uploaded (#782).
    """
    target = require_pack_target(conn, thread)
    if target.is_explainer:
        source_text = ""
    elif target.unit_id is not None:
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
    if not target.is_explainer and not source_text.strip() and not note_ready:
        raise StudyThreadError(
            "INVALID_STUDY_THREAD_INPUT",
            "该线程没有可用的原文或笔记，无法生成题包。",
            422,
        )
    return target, source_text, note
