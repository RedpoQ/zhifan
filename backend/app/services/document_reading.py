"""Read persisted revision material only. No parsing, generation or history writes."""
from __future__ import annotations

import hashlib
import json
import re
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from app.storage.database import get_readonly_connection

from .source_traceability import get_chunk_sources


def _validate_block_ranges(content: str, sources: list[dict], start: int, end: int) -> None:
    """Only parser-declared DOCX table separators may be unattributed.

    The resolver validates each source atom, not the gaps between table cells.
    Check those gaps here before presenting the entire block as effective text.
    """
    cursor = start
    previous = None
    for source in sources:
        a, b = source["chunkCharRange"]
        if source["blockCharRange"] != [a - start, b - start]:
            raise ValueError("block/chunk range mismatch")
        locator = source["locator"]
        separator = ""
        if previous is not None:
            if locator.get("format") != "docx" or "rowOrdinal" not in locator:
                raise ValueError("unexpected multi-atom block")
            if any(locator[key] != previous[key] for key in ("format", "part", "bodyChildOrdinal")):
                raise ValueError("inconsistent table identity")
            position = tuple(locator[key] for key in ("rowOrdinal", "cellOrdinal", "paragraphOrdinal"))
            row, cell, paragraph = (previous[key] for key in ("rowOrdinal", "cellOrdinal", "paragraphOrdinal"))
            if position == (row, cell, paragraph + 1):
                separator = "\n"
            elif position == (row, cell + 1, 1):
                separator = " | "
            elif position == (row + 1, 1, 1):
                separator = "\n"
            else:
                raise ValueError("missing or reordered table atom")
        elif "rowOrdinal" in locator and any(locator[key] != 1 for key in ("rowOrdinal", "cellOrdinal", "paragraphOrdinal")):
            raise ValueError("missing initial table atom")
        if a < cursor or content[cursor:a] != separator:
            raise ValueError("unattributed block content")
        cursor = b
        previous = locator
    if cursor != end:
        raise ValueError("unattributed block tail")


#: The one sentence a caller shows when a retained revision cannot be read exactly.
UNLOCATABLE_LIMITATION = "该修订的来源结构缺失或不匹配，无法可靠读取；未替换为当前版本。"

RevisionContentComparison = Literal["equivalent", "different", "unreadable"]


def _revision_sidecar_directory(document_id: str, revision: str, file_path: str) -> Path:
    if not revision or not re.fullmatch(r"[A-Za-z0-9_-]+", revision):
        raise ValueError("invalid revision identity")
    directory = Path(file_path).parent
    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    if metadata.get("contentRevisionId") != revision:
        directory = directory / "revisions" / revision
        metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    if (
        metadata.get("documentId") != document_id
        or metadata.get("contentRevisionId") != revision
    ):
        raise ValueError("revision sidecar identity mismatch")
    return directory


def _file_stamp(path: Path) -> tuple[int, int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)


def _revision_signature_key(
    document_id: str, revision: str, file_path: str
) -> tuple:
    directory = _revision_sidecar_directory(document_id, revision, file_path)
    metadata_path = directory / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    fingerprint = metadata.get("sourceFingerprint")
    if not isinstance(fingerprint, str) or not fingerprint:
        raise ValueError("missing source fingerprint")
    evidence_name = metadata.get("sourceEvidenceFile")
    if (
        isinstance(evidence_name, str)
        and evidence_name
        and Path(evidence_name).name == evidence_name
    ):
        evidence_path: Path | None = directory / evidence_name
    else:
        evidence_path = None
        evidence_name = ""
    stamp = (
        _file_stamp(metadata_path),
        _file_stamp(directory / "pages.jsonl"),
        _file_stamp(directory / "chunks.jsonl"),
        None if evidence_path is None else _file_stamp(evidence_path),
        fingerprint,
    )
    return (str(directory), evidence_name, evidence_path is not None, stamp)


@lru_cache(maxsize=512)
def _cached_revision_signature(
    key: tuple,
) -> tuple[str, list[tuple[int, str]], list[tuple[int, int, str | None, str, int]]]:
    directory = Path(key[0])
    evidence_name = str(key[1])
    has_evidence = bool(key[2])
    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    fingerprint = metadata.get("sourceFingerprint")
    if not isinstance(fingerprint, str) or not fingerprint:
        raise ValueError("missing source fingerprint")
    if has_evidence:
        data = (directory / evidence_name).read_bytes()
        if hashlib.sha256(data).hexdigest() != fingerprint:
            raise ValueError("source evidence fingerprint mismatch")
    pages_text = (directory / "pages.jsonl").read_text(encoding="utf-8")
    pages = [
        (int(row["pageNumber"]), str(row["text"]))
        for row in (
            json.loads(line)
            for line in pages_text.splitlines()
            if line.strip()
        )
    ]
    chunks_text = (directory / "chunks.jsonl").read_text(encoding="utf-8")
    chunks = [
        (
            int(row["pageStart"]),
            int(row["pageEnd"]),
            row.get("section"),
            str(row["content"]),
            int(row["tokenCount"]),
        )
        for row in (
            json.loads(line)
            for line in chunks_text.splitlines()
            if line.strip()
        )
    ]
    if not pages or not chunks:
        raise ValueError("empty revision sidecar")
    return fingerprint, pages, chunks


@lru_cache(maxsize=256)
def _cached_revision_comparison(
    left_key: tuple, right_key: tuple
) -> RevisionContentComparison:
    left = _cached_revision_signature(left_key)
    right = _cached_revision_signature(right_key)
    return "equivalent" if left == right else "different"


def compare_revision_contents(
    document_id: str, left_revision: str, right_revision: str, file_path: str
) -> RevisionContentComparison:
    """Classify two revisions by source bytes and published reading content.

    Only an exact match of verified source evidence and canonical page/chunk
    content counts as ``equivalent``. Missing, legacy or unverified sidecars fail
    closed as ``unreadable`` instead of guessing equivalence from titles or
    positions.
    """
    if not left_revision or not right_revision:
        return "unreadable"
    try:
        left_key = _revision_signature_key(document_id, left_revision, file_path)
        right_key = _revision_signature_key(document_id, right_revision, file_path)
        return _cached_revision_comparison(left_key, right_key)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return "unreadable"


SidecarCache = dict[tuple[str, str], dict[str, Any]]


def _revision_sidecar(
    document_id: str,
    revision: str,
    file_path: str,
    cache: SidecarCache | None,
) -> dict[str, Any]:
    """One revision's sidecar files, each parsed at most once per read.

    Retained units of a re-parsed document share one revision directory, so a
    reader that asks about N units would otherwise parse the same ``chunks.jsonl``
    or ``pages.jsonl`` N times. ``pages`` is read on first use and kept beside the
    chunks, so the text formats and the page formats cost one parse each. The
    cache is per read, not a module global: a reprocessed document must not be
    answered from an older parse.
    """
    key = (document_id, revision)
    cached = None if cache is None else cache.get(key)
    if cached is not None:
        return cached
    directory = _revision_sidecar_directory(document_id, revision, file_path)
    sidecar = {
        "directory": directory,
        "metadata": json.loads(
            (directory / "metadata.json").read_text(encoding="utf-8")
        ),
        "chunks": [
            json.loads(line)
            for line in (directory / "chunks.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ],
    }
    if cache is not None:
        cache[key] = sidecar
    return sidecar


def _revision_sidecar_pages(sidecar: dict[str, Any]) -> list[dict]:
    """The revision's page rows, parsed on first use and kept with the sidecar."""
    pages = sidecar.get("pages")
    if pages is None:
        pages = [
            json.loads(line)
            for line in (sidecar["directory"] / "pages.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        sidecar["pages"] = pages
    return pages


def _read_revision_blocks(
    document_id: str,
    revision: str | None,
    chunk_ids: list[str],
    file_path: str,
    db_path: Path | str,
    cache: SidecarCache | None = None,
) -> tuple[str, str, list[dict], list[str]]:
    """Resolve one chunk interval of one retained revision into readable blocks.

    Returns ``(documentTitle, status, blocks, limitations)``. Every failure mode
    raises instead of returning partial text: the caller answers ``UNLOCATABLE``
    rather than substituting the current revision for an old one, or silently
    dropping content it could not attribute.

    The chunk interval is the caller's anchor (a learning unit's ``source_refs``
    or one structural section), not a second structure of its own: this function
    never decides which chunks belong together.
    """

    if not revision or not re.fullmatch(r"[A-Za-z0-9_-]+", revision):
        raise ValueError("missing revision")
    sidecar = _revision_sidecar(document_id, revision, file_path, cache)
    title = sidecar["metadata"]["title"]
    if not isinstance(title, str):
        raise ValueError("invalid revision title")
    ids = set(chunk_ids)
    selected = [row for row in sidecar["chunks"] if row["id"] in ids]
    if not ids or len(selected) != len(ids):
        raise ValueError("missing chunks")
    if any(row.get("documentId") != document_id or row.get("contentRevisionId") != revision for row in selected):
        raise ValueError("chunk revision mismatch")
    suffix = Path(sidecar["metadata"]["fileName"]).suffix.lower()
    blocks = []
    if suffix in (".md", ".markdown", ".docx"):
        seen = {}
        for row in selected:
            resolved = get_chunk_sources(document_id, revision, row["id"], db_path=db_path)
            if resolved["status"] != "RESOLVED":
                raise ValueError("unresolved sources")
            groups = {}
            for source in resolved["sources"]:
                groups.setdefault(source["blockId"], []).append(source)
            cursor = 0
            for block_index, (block_id, sources) in enumerate(groups.items()):
                start = min(s["chunkCharRange"][0] for s in sources)
                end = max(s["chunkCharRange"][1] for s in sources)
                # Only the chunker's declared inter-block newline may be
                # omitted. Never silently discard unattributed text.
                if row["content"][cursor:start] != ("\n" if block_index else "") or start < cursor:
                    raise ValueError("unattributed chunk content")
                cursor = end
                _validate_block_ranges(row["content"], sources, start, end)
                text = row["content"][start:end]
                identity = [(s["locator"], s["quoteSha256"]) for s in sources]
                if block_id in seen:
                    previous = seen[block_id]
                    if previous[0] != text or previous[1] != identity:
                        raise ValueError("inconsistent overlapping block")
                    previous[2]["chunkIds"].append(row["id"])
                    continue
                block = {"id": block_id, "text": text, "section": row["section"],
                         "chunkIds": [row["id"]], "locationType": "logical",
                         "sources": sources}
                seen[block_id] = (text, identity, block)
                blocks.append(block)
            if cursor != len(row["content"]):
                raise ValueError("unattributed chunk tail")
        return title, "RESOLVED", blocks, ["文本型阅读；标题和表格以基础文本结构展示，不还原原始版面。"]
    if suffix in (".pdf", ".pptx"):
        pages = _revision_sidecar_pages(sidecar)
        numbers = {n for row in selected for n in range(row["pageStart"], row["pageEnd"] + 1)}
        for page in pages:
            if page["pageNumber"] not in numbers:
                continue
            if page["documentId"] != document_id:
                raise ValueError("page document mismatch")
            blocks.append({"id": page["id"], "text": page["text"], "section": None,
                           "chunkIds": [r["id"] for r in selected if r["pageStart"] <= page["pageNumber"] <= r["pageEnd"]],
                           "locationType": "page" if suffix == ".pdf" else "slide",
                           "number": page["pageNumber"], "sources": []})
        located = {b["number"] for b in blocks}
        if not blocks or len(located) != len(blocks):
            raise ValueError("missing or duplicate pages")
        if numbers != located:
            # Missing is not safely distinguishable from an omitted blank
            # slide in legacy PPTX. Fail closed rather than silently skip.
            raise ValueError("incomplete page scope")
        return title, "PAGE_SCOPE", blocks, [
            "显示该单元覆盖的完整页/幻灯片，可能包含相邻单元内容；已有存储不支持精确字符定位。",
            "PDF 使用已提取文本顺序，不保证复杂多栏版面顺序。" if suffix == ".pdf" else
            "PPTX 仅提取文本框和基础表格；不还原位置、项目符号层级、动画、图片、图表、组合对象或备注。",
        ]
    raise ValueError("unsupported format")


def revision_blocks_are_readable(
    document_id: str,
    revision: str,
    source_refs_json: str,
    file_path: str,
    db_path: Path | str,
    cache: SidecarCache | None = None,
) -> bool:
    """Whether read_learning_unit resolves readable blocks for this revision.

    ``cache`` is the caller's per-read sidecar cache. It covers the sidecar files
    this function reads (``metadata.json``, ``chunks.jsonl``, ``pages.jsonl``), so
    several retained units of one revision parse them once; the per-chunk source
    lookup goes through ``get_chunk_sources`` and is not part of that cache.
    """
    try:
        refs = json.loads(source_refs_json or "[]")
        chunk_ids = [ref["chunkId"] for ref in refs]
        _read_revision_blocks(
            document_id, revision, chunk_ids, file_path, db_path, cache
        )
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return False
    return True


def read_revision_material(
    document_id: str,
    content_revision_id: str | None,
    chunk_ids: list[str],
    *,
    db_path: Path | str,
) -> dict:
    """Read exact blocks of one retained revision for a caller's chunk interval.

    Same fail-closed resolution as unit reading: a missing, unverified or
    mismatched sidecar answers ``UNLOCATABLE`` with no fallback to the current
    revision. The chunk interval is still the caller's anchor.
    """
    with closing(get_readonly_connection(db_path)) as connection:
        doc = connection.execute(
            "SELECT * FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
    result = {
        "documentId": document_id,
        "contentRevisionId": content_revision_id,
        "documentTitle": "资料（该修订标题不可定位）",
        "status": "UNLOCATABLE",
        "blocks": [],
        "limitations": [],
    }
    if doc is None:
        result["limitations"] = [UNLOCATABLE_LIMITATION]
        return result
    try:
        title, status, blocks, limitations = _read_revision_blocks(
            document_id,
            content_revision_id,
            chunk_ids,
            doc["file_path"],
            db_path,
        )
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        result["limitations"] = [UNLOCATABLE_LIMITATION]
        return result
    result.update(
        documentTitle=title,
        status=status,
        blocks=blocks,
        limitations=limitations,
    )
    return result


def read_learning_unit(document_id: str, unit_id: str, *, db_path: Path | str) -> dict:
    with closing(get_readonly_connection(db_path)) as connection:
        unit = connection.execute("SELECT * FROM learning_units WHERE id = ? AND document_id = ?", (unit_id, document_id)).fetchone()
        doc = connection.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
    if unit is None or doc is None:
        raise LookupError("学习单元或文档不存在。")
    revision = unit["content_revision_id"]
    result = {"documentId": document_id, "learningUnitId": unit_id,
              "contentRevisionId": revision, "documentTitle": "资料（该修订标题不可定位）",
              "unitTitle": unit["title"], "status": "UNLOCATABLE", "blocks": [],
              "limitations": []}
    try:
        refs = json.loads(unit["source_refs_json"] or "[]")
        title, status, blocks, limitations = _read_revision_blocks(
            document_id,
            revision,
            [ref["chunkId"] for ref in refs],
            doc["file_path"],
            db_path,
        )
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        result["limitations"] = [UNLOCATABLE_LIMITATION]
        return result
    result.update(documentTitle=title, status=status, blocks=blocks, limitations=limitations)
    return result


def read_document_section(document_id: str, section_key: str, *, db_path: Path | str) -> dict:
    """Read one of a document's own structural sections: no unit, no model, no write.

    The section list and its chunk interval stay owned by
    :mod:`app.services.teaching_organization`; this reader only turns the anchor
    the outline already showed into the persisted text of the current revision.
    It never creates a learning unit, thread or question, and it never asks for a
    model: reading is a deterministic capability (DEF-07 §1).
    """

    from .teaching_organization import document_sections

    with closing(get_readonly_connection(db_path)) as connection:
        doc = connection.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        sections = document_sections(connection, document_id) if doc is not None else []
    section = next((item for item in sections if item.key == section_key), None)
    if doc is None or section is None:
        raise LookupError("该区间不在资料的当前结构中。")
    revision = doc["current_content_revision_id"]
    result = {"documentId": document_id, "sectionKey": section.key,
              "sectionTitle": section.title, "contentRevisionId": revision,
              "documentTitle": "资料（该修订标题不可定位）", "status": "UNLOCATABLE",
              "blocks": [], "limitations": []}
    try:
        title, status, blocks, limitations = _read_revision_blocks(
            document_id,
            revision,
            list(section.chunk_ids),
            doc["file_path"],
            db_path,
        )
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        result["limitations"] = [UNLOCATABLE_LIMITATION]
        return result
    result.update(documentTitle=title, status=status, blocks=blocks, limitations=limitations)
    return result
