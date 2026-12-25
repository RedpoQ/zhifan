"""Read-only revision-scoped locator resolution, without schema or history writes.

Existing SourceRef.chunkId selects this sidecar. The legacy page integer remains
compatible but is not an actual page locator for DOCX/Markdown. A preview excerpt
is not the original quote. Missing legacy sidecars fail closed, never use current
chunks to reinterpret an old reference.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from app.storage.database import get_readonly_connection

from .document_parsers import _docx_paragraph_text


def _ordinal(children, ordinal):
    if not isinstance(ordinal, int) or ordinal < 1:
        raise ValueError("invalid source ordinal")
    return children[ordinal - 1]


def _quote(data: bytes, locator: dict) -> str:
    if locator["format"] == "markdown":
        start, end = locator["charRange"]
        byte_start, byte_end = locator["byteRange"]
        text = data.decode("utf-8")
        if not (0 <= start <= end <= len(text) and 0 <= byte_start <= byte_end <= len(data)):
            raise ValueError("invalid original range")
        quote = text[start:end]
        if (len(text[:start].encode("utf-8")) != byte_start
                or len(text[:end].encode("utf-8")) != byte_end
                or data[byte_start:byte_end].decode("utf-8") != quote):
            raise ValueError("character/byte range mismatch")
        lines = re.findall(r"[^\r\n]*(?:\r\n|\r|\n|$)", text)
        if lines and lines[-1] == "":
            lines.pop()
        offsets = [0]
        for line in lines:
            offsets.append(offsets[-1] + len(line))
        line_start, line_end = locator["lines1BasedHalfOpen"]
        if (not 1 <= line_start <= line_end <= len(offsets)
                or offsets[line_start - 1] != start or offsets[line_end - 1] != end):
            raise ValueError("line/character range mismatch")
        return quote
    if locator["format"] == "docx":
        if locator["part"] != "word/document.xml":
            raise ValueError("unsupported OOXML part")
        import io

        from docx.oxml.ns import qn

        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            body = ET.fromstring(archive.read(locator["part"])).find(qn("w:body"))
        node = _ordinal(list(body), locator["bodyChildOrdinal"])
        if "rowOrdinal" in locator:
            if node.tag != qn("w:tbl"):
                raise ValueError("table locator does not point to a table")
            row = _ordinal(node.findall(qn("w:tr")), locator["rowOrdinal"])
            cell = _ordinal(row.findall(qn("w:tc")), locator["cellOrdinal"])
            node = _ordinal(cell.findall(qn("w:p")), locator["paragraphOrdinal"])
        if node.tag != qn("w:p"):
            raise ValueError("paragraph locator does not point to a paragraph")
        return _docx_paragraph_text(node)
    raise ValueError("unsupported locator")


def revision_is_readable(
    conn: sqlite3.Connection, document_id: str, content_revision_id: str
) -> bool:
    """The one fact for "this document's revision still has readable material".

    A revision stays readable while it is the document's published one, or while
    a learning unit of that document still names it: reprocessing retains the
    sidecars of the revisions its chapters keep (#414), so a unit's own pointer is
    evidence the material can still be read, not a stale one.

    This is the retention evidence, not the readiness rule: whether a *thread
    pointer* may still be opened belongs to ``study_thread_locatable_revisions``
    (m0580). This answers "can this revision's chunks and sidecars still be
    resolved at all", and it names which revision a refused pointer moved with.
    """
    return conn.execute(
        "SELECT 1 FROM documents AS d WHERE d.id = ? AND ("
        " d.current_content_revision_id = ? OR EXISTS ("
        "  SELECT 1 FROM learning_units AS u WHERE u.document_id = d.id"
        "   AND u.content_revision_id = ?))",
        (document_id, content_revision_id, content_revision_id),
    ).fetchone() is not None


def get_chunk_sources(document_id: str, content_revision_id: str, chunk_id: str, *, db_path: Path | str) -> dict:
    """Resolve only retained, known revisions and verify original evidence bytes.

    This internal service does not expand public API contracts or upgrade old
    Instrument Snapshots. It also works for retained old LUs after reprocessing.
    """
    unresolved = {"status": "UNLOCATABLE", "documentId": document_id,
                  "contentRevisionId": content_revision_id, "chunkId": chunk_id,
                  "sources": []}
    try:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", content_revision_id):
            raise ValueError("invalid revision identity")
        # mode=ro prevents database creation or accidental migration on reads.
        connection = get_readonly_connection(db_path)
        try:
            doc = connection.execute("SELECT file_path FROM documents WHERE id = ?", (document_id,)).fetchone()
            if doc is None:
                raise ValueError("document missing")
            if not revision_is_readable(connection, document_id, content_revision_id):
                raise ValueError("revision is not published or retained")
        finally:
            connection.close()
        directory = Path(doc[0]).parent
        baseline = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        if baseline.get("contentRevisionId") != content_revision_id:
            directory = directory / "revisions" / content_revision_id
        metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        if metadata.get("documentId") != document_id or metadata.get("contentRevisionId") != content_revision_id:
            raise ValueError("sidecar revision mismatch or legacy locator missing")
        name = metadata["sourceEvidenceFile"]
        if Path(name).name != name:
            raise ValueError("invalid evidence path")
        data = (directory / name).read_bytes()
        fingerprint = hashlib.sha256(data).hexdigest()
        if fingerprint != metadata["sourceFingerprint"]:
            raise ValueError("original evidence fingerprint mismatch")
        rows = [json.loads(line) for line in (directory / "chunks.jsonl").read_text(encoding="utf-8").splitlines()]
        matching = [row for row in rows if row["id"] == chunk_id]
        if len(matching) != 1:
            raise ValueError("chunk is not in this revision")
        row = matching[0]
        if row.get("contentRevisionId") != content_revision_id or row.get("documentId") != document_id or row.get("sourceStatus") != "RESOLVED":
            raise ValueError("chunk source is not resolved for this revision")
        segments = row["sourceSegments"]
        if not segments:
            raise ValueError("source segments missing")
        for source in segments:
            if (source["documentId"] != document_id or source["contentRevisionId"] != content_revision_id
                    or source["sourceSha256"] != fingerprint or source["status"] != "RESOLVED"):
                raise ValueError("source identity mismatch")
            quote = _quote(data, source["locator"])
            if quote != source["quote"] or hashlib.sha256(quote.encode("utf-8")).hexdigest() != source["quoteSha256"]:
                raise ValueError("original quote mismatch")
            start, end = source["chunkCharRange"]
            if not 0 <= start <= end <= len(row["content"]):
                raise ValueError("invalid chunk range")
            display = row["content"][start:end]
            if source["textRelation"] == "literal":
                if display != quote:
                    raise ValueError("literal chunk/source mismatch")
            elif source["textRelation"] == "derived_from_source_span":
                # The rendering may differ from raw Markdown. Verify the display
                # captured by the parser, independently of the original quote.
                if hashlib.sha256(display.encode("utf-8")).hexdigest() != source["displaySha256"]:
                    raise ValueError("derived chunk/display mismatch")
            else:
                raise ValueError("unsupported text relation")
        return {**unresolved, "status": "RESOLVED", "sources": segments}
    except (OSError, sqlite3.Error, ValueError, KeyError, IndexError, TypeError, AttributeError, ET.ParseError, zipfile.BadZipFile):
        # No fallback to current text, fuzzy search or guessed page coordinates.
        return {**unresolved, "reason": "来源信息缺失或不匹配，无法可靠定位原始资料。"}
