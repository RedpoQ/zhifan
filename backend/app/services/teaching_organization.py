"""On-demand teaching organization: anchors, checks and the coverage report.

Import only produces readable material. A TeachingGroup (an existing
``learning_units`` row) is produced by an **explicit** action, and it must be
explainable: which part of the document it covers, and which part is still
unorganized (Issue #287).

Ownership:

* the *wording* of a chapter (title, summary, key points, difficulties) and the
  rule "how chunks are grouped" stay in
  :mod:`app.services.learning_unit_service`; this module calls
  :func:`app.services.learning_unit_service.generate_learning_units_for_connection`
  and :func:`app.services.learning_unit_service.build_learning_units` and never
  re-implements those rules;
* this module owns the **anchor checks** run before anything is persisted, the
  **declared coverage** of one organization request, and the **coverage report**
  ("which ranges are organized, which are not").

Anchor model: a TeachingGroup's anchor is the ordered run of ``chunkId`` values in
its ``source_refs_json``. The section path of each chunk is owned by the ``chunks``
row (``chunks.section``), so no second copy of a heading path is stored on the
unit. ``section`` in a response is therefore *resolved* from the current chunk
rows; a chapter whose chunks no longer exist (a superseded revision) simply has no
resolved section, which is the honest answer.

Coverage is a report, never a gate: organizing only part of a document succeeds,
and the remaining ranges are returned as ``unorganizedRanges``. Nothing here
generates extra chapters to fill a gap.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.models.learning_unit_status import HIDDEN_UNIT_STATUSES
from app.services import learning_unit_service
from app.services.learning_unit_service import (
    GeneratedLearningUnit,
    generate_learning_units_for_connection,
    save_learning_units,
    writable_connection,
)
from app.storage import list_chunks, readonly_connection
from app.storage.repositories import get_document, list_current_learning_units

#: Title shown for a chunk run whose chunks carry no heading path.
UNNAMED_SECTION_TITLE = "未命名小节"

#: Only a document in this status can be organized.
READY_DOCUMENT_STATUS = "ready"


class TeachingOrganizationError(ValueError):
    """A typed failure of one organization request.

    ``code`` is the stable contract the API maps onto an HTTP status and the UI
    maps onto copy, so neither side has to parse a message.
    """

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 422,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


@dataclass(frozen=True, slots=True)
class DocumentSection:
    """One contiguous chunk run that shares a heading path.

    This is the structure an unorganized document can show: it exists before any
    TeachingGroup does, because it is read from ``chunks`` only.
    """

    key: str
    title: str
    section: str
    chunk_ids: tuple[str, ...]
    char_count: int
    page_start: int
    page_end: int


@dataclass(frozen=True, slots=True)
class CoverageRange:
    """A contiguous run of chunks that is either organized or not."""

    section: str
    title: str
    chunk_ids: tuple[str, ...]
    unit_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "title": self.title,
            "chunkIds": list(self.chunk_ids),
            "unitIds": list(self.unit_ids),
        }


def _section_title(section: str) -> str:
    """Display text of a heading path: its own last segment, else a fallback."""

    leaf = section.rsplit(" / ", 1)[-1].strip()
    return leaf or UNNAMED_SECTION_TITLE


def document_sections(
    conn: sqlite3.Connection, document_id: str
) -> list[DocumentSection]:
    """The document's structure, read from ``chunks`` only (no unit required).

    Consecutive chunks with the same ``chunks.section`` form one run. The order is
    the storage order (``list_chunks``), so every run is a contiguous interval of
    the document.
    """

    runs: list[list[sqlite3.Row]] = []
    for row in list_chunks(conn, document_id):
        section = str(row["section"] or "")
        if not runs or str(runs[-1][0]["section"] or "") != section:
            runs.append([])
        runs[-1].append(row)

    sections: list[DocumentSection] = []
    for index, run in enumerate(runs):
        section = str(run[0]["section"] or "")
        sections.append(
            DocumentSection(
                # A heading path is unique inside one document (the chunker numbers
                # repeats), so it can serve as the key; an empty path cannot appear
                # as two runs without a heading in between, so its index is stable.
                key=section or f"__run-{index:04d}",
                title=_section_title(section),
                section=section,
                chunk_ids=tuple(str(row["id"]) for row in run),
                char_count=sum(len(str(row["content"] or "")) for row in run),
                page_start=int(run[0]["page_start"]),
                page_end=int(run[-1]["page_end"]),
            )
        )
    return sections


def section_anchors(conn: sqlite3.Connection, document_id: str) -> dict[str, str]:
    """``chunkId -> heading path`` for the current chunks of one document.

    The anchor of a chapter is its ordered chunk ids; the heading path of each
    anchor is owned by the chunk row. Callers that want to show a chapter's
    section resolve it here instead of storing a second copy on the unit.
    """

    return {
        chunk_id: section.section
        for section in document_sections(conn, document_id)
        for chunk_id in section.chunk_ids
    }


def anchor_section(unit: dict[str, Any], anchors: dict[str, str]) -> str | None:
    """The heading path a projected chapter is anchored to, or ``None``.

    A chapter may cover several headings after a merge or a small-sibling merge;
    the first anchor is its starting point, and the full range stays readable from
    ``sourceRefs``. A chapter whose chunks no longer exist has no resolved path.
    """

    for ref in unit.get("sourceRefs") or []:
        section = anchors.get(str(ref.get("chunkId") or ""))
        if section is not None:
            return section or None
    return None


def project_units(conn: sqlite3.Connection, document_id: str) -> dict[str, Any]:
    """The chapters a response shows, each with its resolved section anchor.

    The caller keeps its own connection: this only projects rows the chapter owner
    already produced, so "which chapters exist" is not re-derived here.
    """

    listing = learning_unit_service.project_learning_units(
        list_current_learning_units(conn, document_id, include_inactive=True), document_id=document_id
    )
    anchors = section_anchors(conn, document_id)
    return {
        "units": [
            {**unit, "sectionKey": anchor_section(unit, anchors)}
            for unit in listing["units"]
        ],
        "hiddenCount": listing["hiddenCount"],
    }


def _current_units(conn: sqlite3.Connection, document_id: str) -> list[dict[str, Any]]:
    """Chapters of the current revision, hidden and merged included.

    Reads through the chapter owner's projection, so "which chapters the current
    revision has" is not re-derived here. Hidden and merged chapters still organize
    their chunks, and re-organizing them would create a second chapter for text the
    reader already decided to hide.
    """

    return learning_unit_service.project_learning_units(
        list_current_learning_units(conn, document_id, include_inactive=True),
        document_id=document_id,
        include_hidden=True,
    )["units"]


def _units_by_chunk(units: Sequence[dict[str, Any]]) -> dict[str, str]:
    """Map each anchored chunk to the current chapter that covers it.

    One chunk can only be anchored by one chapter; if legacy data disagrees, the
    first chapter in read order wins and the chunk still reports as organized.
    """

    mapping: dict[str, str] = {}
    for unit in units:
        for ref in unit["sourceRefs"]:
            chunk_id = str(ref.get("chunkId") or "")
            if chunk_id and chunk_id not in mapping:
                mapping[chunk_id] = str(unit["id"])
    return mapping


def _split_runs(
    ordered: Sequence[tuple[str, str]],
    *,
    units_by_chunk: dict[str, str],
    organized: bool,
) -> list[CoverageRange]:
    """Maximal runs of one state, one heading, adjacent in document order.

    ``ordered`` is ``(chunkId, section)`` in document order. A run breaks on a
    state change (organized vs not) or a heading change, so every reported range is
    contiguous and attributable to one heading.
    """

    runs: list[list[tuple[str, str]]] = []
    for entry in ordered:
        chunk_id, section = entry
        if runs:
            previous_chunk, previous_section = runs[-1][-1]
            same_state = (previous_chunk in units_by_chunk) == (chunk_id in units_by_chunk)
            if same_state and previous_section == section:
                runs[-1].append(entry)
                continue
        runs.append([entry])

    return [
        CoverageRange(
            section=run[0][1],
            title=_section_title(run[0][1]),
            chunk_ids=tuple(chunk_id for chunk_id, _section in run),
            unit_ids=_unit_ids_for(
                (chunk_id for chunk_id, _section in run), units_by_chunk
            ),
        )
        for run in runs
        if bool(run[0][0] in units_by_chunk) is organized
    ]


def _unit_ids_for(
    chunk_ids: Iterable[str], units_by_chunk: dict[str, str]
) -> tuple[str, ...]:
    ordered: list[str] = []
    for chunk_id in chunk_ids:
        unit_id = units_by_chunk.get(chunk_id)
        if unit_id and unit_id not in ordered:
            ordered.append(unit_id)
    return tuple(ordered)


def coverage(conn: sqlite3.Connection, document_id: str) -> dict[str, Any]:
    """What this document has organized, and what it has not.

    Both lists are chunk intervals, so the answer stays meaningful when only part
    of one heading was organized. An empty ``unorganizedRanges`` means the whole
    document is organized; it is never a requirement for a request to succeed.
    """

    sections = document_sections(conn, document_id)
    units_by_chunk = _units_by_chunk(_current_units(conn, document_id))
    ordered = [
        (chunk_id, section.section)
        for section in sections
        for chunk_id in section.chunk_ids
    ]
    organized_runs = _split_runs(ordered, units_by_chunk=units_by_chunk, organized=True)
    unorganized_runs = _split_runs(ordered, units_by_chunk=units_by_chunk, organized=False)
    return {
        "documentId": document_id,
        "organizedRanges": [run.to_dict() for run in organized_runs],
        "unorganizedRanges": [run.to_dict() for run in unorganized_runs],
        "organizedChunkCount": sum(len(run.chunk_ids) for run in organized_runs),
        "totalChunkCount": len(ordered),
        "sections": [
            {
                "key": section.key,
                "title": section.title,
                "section": section.section,
                "chunkIds": list(section.chunk_ids),
                "charCount": section.char_count,
                "pageStart": section.page_start,
                "pageEnd": section.page_end,
                "unitIds": list(_unit_ids_for(section.chunk_ids, units_by_chunk)),
            }
            for section in sections
        ],
    }


def _declared_chunks(
    ordered_chunk_ids: Sequence[str],
    declared: Sequence[Sequence[str]],
) -> list[str]:
    """Validate one declared organization plan and return its chunk set.

    Three checks, each with its own code so a caller can tell them apart:

    * every declared anchor must be a chunk of the document's **current revision**
      - a chunk id from a superseded revision or another document is not one of
      ``ordered_chunk_ids``;
    * each declared range must be contiguous in document order - a range that
      skips a chunk is not a legal boundary;
    * declared ranges must not overlap each other - two plans covering one chunk
      contradict each other.
    """

    positions = {chunk_id: index for index, chunk_id in enumerate(ordered_chunk_ids)}
    owner: dict[str, int] = {}
    for range_index, chunk_ids in enumerate(declared):
        ids = [str(chunk_id).strip() for chunk_id in chunk_ids if str(chunk_id).strip()]
        if not ids:
            raise TeachingOrganizationError(
                "TEACHING_RANGE_EMPTY",
                "声明的教学组织区间为空。",
                details={"rangeIndex": range_index},
            )
        missing = [chunk_id for chunk_id in ids if chunk_id not in positions]
        if missing:
            raise TeachingOrganizationError(
                "TEACHING_ANCHOR_OUT_OF_REVISION",
                "声明的锚点不属于该资料的当前版本，请刷新资料后重试。",
                details={"rangeIndex": range_index, "chunkIds": missing},
            )
        for previous, current in zip(ids, ids[1:]):
            if positions[current] != positions[previous] + 1:
                raise TeachingOrganizationError(
                    "TEACHING_RANGE_INVALID",
                    "声明的区间在文档中不连续。",
                    details={"rangeIndex": range_index, "chunkIds": ids},
                )
        for chunk_id in ids:
            if chunk_id in owner:
                raise TeachingOrganizationError(
                    "TEACHING_RANGE_OVERLAP",
                    "声明的教学组织区间彼此重叠。",
                    details={
                        "chunkId": chunk_id,
                        "rangeIndex": range_index,
                        "otherRangeIndex": owner[chunk_id],
                    },
                )
            owner[chunk_id] = range_index
    return [chunk_id for chunk_id in ordered_chunk_ids if chunk_id in owner]


def _adjacent_runs(
    positions: dict[str, int], chunk_ids: Sequence[str]
) -> list[list[str]]:
    """Split one candidate's in-scope anchors into runs adjacent in the document.

    A candidate's own chunks are adjacent, but the declared ranges and the chapters
    already written can remove chunks from the middle. Two pieces left around such a
    gap are two chapters: one chapter anchored across the gap would describe text it
    does not own. A *declared* range that skips a chunk is still rejected by
    :func:`_declared_chunks`, where the caller's own input is checked.
    """

    runs: list[list[str]] = []
    for chunk_id in sorted(chunk_ids, key=positions.__getitem__):
        if runs and positions[chunk_id] == positions[runs[-1][-1]] + 1:
            runs[-1].append(chunk_id)
        else:
            runs.append([chunk_id])
    return runs


@dataclass(frozen=True, slots=True)
class _SelectionScope:
    """What one organization request may write, read once in its transaction."""

    document_id: str
    content_revision_id: str | None
    ordered_chunk_ids: tuple[str, ...]
    target_chunks: frozenset[str]
    already_organized: dict[str, str]
    chunks_by_id: dict[str, dict[str, Any]]
    existing_titles: tuple[str, ...]
    document_title: str


def _select_candidates(
    candidates: Sequence[GeneratedLearningUnit], scope: _SelectionScope
) -> list[GeneratedLearningUnit]:
    """Clamp the owner's candidates to this request and re-word what is kept.

    The owner decides where a chapter ends; this keeps the chunks the request
    declared, minus the chunks an existing chapter already covers, and hands every
    remaining run back to the chapter owner. Wording, identity and anchors therefore
    all describe the same run: a repeated range cannot duplicate an ID, and a
    chapter can no longer describe a neighbouring section it does not anchor.
    """

    positions = {
        chunk_id: index for index, chunk_id in enumerate(scope.ordered_chunk_ids)
    }
    planned: list[tuple[int, list[dict[str, Any]]]] = []
    claimed: set[str] = set()
    for candidate in candidates:
        remaining = [
            ref.chunkId
            for ref in candidate.source_refs
            if ref.chunkId in scope.target_chunks
            and ref.chunkId not in scope.already_organized
        ]
        for run in _adjacent_runs(positions, remaining):
            overlap = sorted(claimed.intersection(run), key=positions.__getitem__)
            if overlap:
                raise TeachingOrganizationError(
                    "TEACHING_RANGE_OVERLAP",
                    "候选教学单元的区间彼此重叠。",
                    details={"chunkIds": overlap},
                )
            claimed.update(run)
            planned.append(
                (
                    positions[run[0]] + 1,
                    [scope.chunks_by_id[chunk_id] for chunk_id in run],
                )
            )
    return learning_unit_service.build_learning_units(
        scope.document_id,
        planned,
        content_revision_id=scope.content_revision_id,
        existing_titles=scope.existing_titles,
        fallback_title=scope.document_title,
    )


def _fully_organized(ordered_chunk_ids: Sequence[str], units_by_chunk: dict[str, str]) -> bool:
    return bool(ordered_chunk_ids) and all(
        chunk_id in units_by_chunk for chunk_id in ordered_chunk_ids
    )


def organize_document(
    document_id: str,
    *,
    ranges: Sequence[Sequence[str]] | None = None,
    db_path: Path | str,
) -> dict[str, Any]:
    """The explicit teaching-organization action for one document.

    ``ranges`` is the caller's declared plan (ordered runs of chunk ids). ``None``
    means "organize what this document's structure supports", which is what the UI
    button sends. A partially declared plan organizes only those ranges; the rest
    stays unorganized on purpose and is reported as such.

    Idempotent: chunks already covered by a current chapter are never organized
    twice, so repeating a request creates nothing and reports ``created=0``.
    """

    created = 0
    try:
        with writable_connection(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                doc = get_document(conn, document_id)
                if doc is None:
                    raise TeachingOrganizationError(
                        "DOCUMENT_NOT_FOUND", "文档不存在。", 404
                    )
                if str(doc["status"]) != READY_DOCUMENT_STATUS:
                    raise TeachingOrganizationError(
                        "DOCUMENT_NOT_READY", "文档尚未就绪。", 409
                    )

                chunk_rows = list_chunks(conn, document_id)
                ordered_chunk_ids = [str(row["id"]) for row in chunk_rows]
                if not ordered_chunk_ids:
                    raise TeachingOrganizationError(
                        "NO_CHUNKS", "文档没有可学习的 chunk，无法生成学习单元。", 422
                    )

                current_units = _current_units(conn, document_id)
                already_organized = _units_by_chunk(current_units)
                if ranges is None:
                    target_chunks: set[str] | None = set(ordered_chunk_ids)
                else:
                    declared = _declared_chunks(ordered_chunk_ids, ranges)
                    if not declared:
                        raise TeachingOrganizationError(
                            "TEACHING_RANGE_EMPTY", "声明的教学组织区间为空。", 422
                        )
                    target_chunks = set(declared)

                revision = doc["current_content_revision_id"]
                if _fully_organized(ordered_chunk_ids, already_organized):
                    selected: list[GeneratedLearningUnit] = []
                else:
                    candidates = generate_learning_units_for_connection(
                        document_id, conn, content_revision_id=revision
                    )
                    scope = _SelectionScope(
                        document_id=document_id,
                        content_revision_id=revision,
                        ordered_chunk_ids=tuple(ordered_chunk_ids),
                        target_chunks=frozenset(target_chunks),
                        already_organized=already_organized,
                        chunks_by_id={str(row["id"]): dict(row) for row in chunk_rows},
                        # Only what the reader currently sees competes for a display
                        # title; a hidden chapter must not push a visible one to （2）.
                        existing_titles=tuple(
                            str(unit["title"])
                            for unit in current_units
                            if str(unit["status"]) not in HIDDEN_UNIT_STATUSES
                        ),
                        # A declared range in a material without headings is still
                        # named by the material, not by its first body line.
                        document_title=str(doc["title"] or ""),
                    )
                    selected = _select_candidates(candidates, scope)
                if selected:
                    save_learning_units(
                        document_id,
                        selected,
                        connection=conn,
                        expected_current_revision=revision,
                    )
                created = len(selected)
                report = coverage(conn, document_id)
                # Project inside the same write transaction: the response describes
                # exactly the state that is about to be committed.
                projection = project_units(conn, document_id)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
    except TeachingOrganizationError:
        raise

    return {
        "documentId": document_id,
        "created": created,
        "coverage": report,
        "units": projection["units"],
        "hiddenCount": projection["hiddenCount"],
    }


def read_outline(document_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """Read-only structure + coverage of one document: no write, no unit needed."""

    with readonly_connection(Path(db_path)) as conn:
        if get_document(conn, document_id) is None:
            raise TeachingOrganizationError("DOCUMENT_NOT_FOUND", "文档不存在。", 404)
        return coverage(conn, document_id)
