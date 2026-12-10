"""What a stored artifact may name as its source (``artifacts.sources_json``).

One owner for the rule, two artifacts (#519, #531):

* an artifact's source list carries the **identity** of what it was made from:
  the study thread, and the learning unit at its content revision. The card path
  (``artifact.create``) records that identity and nothing else;
* the explainer additionally records the material passages its answer quotes, and
  a passage is stored only when it verifies twice: the chunk must belong to that
  chapter at that content revision and the quote must really locate it
  (``retrieval_contract``), **and** the quote must be a literal substring of the
  explanation's own document text. Locating a chunk proves the sentence exists in
  the user's material; it does not prove this answer used it, and a source the
  reader cannot find in the artifact is the same false citation as an invented
  quote, only harder to notice (#519 review). ``rendered`` is the text the reader
  gets - the explanation body and its step panel - never an OpenUI prop tree;
* nothing guesses which props are displayed. Props are untyped JSON, and the
  display/reference distinction is owned by the frontend catalog
  (``frontend/src/lib/workspace/openui/catalog.ts``). A name rule here was that
  second owner, and three reviews of the card path each found a different prop it
  got wrong: ``bindSliderId``, then ``diagram.edges[].from``/``to``. Cards
  therefore stopped recording per-passage sources rather than guessing, until the
  catalog exposes which props are display and which are references (#531, split
  out of #519). What a card stores is the identity below;
* the list keeps the identity entries it already had, and nothing is invented
  when there is nothing to verify. An artifact made without material keeps no
  chapter entry - that emptiness is part of the explainer document's own contract
  (``materialScope``), so no second marker is invented here.

Why the verification exists: the model supplies the quote, and without a check
any string it invents is stored as a credible citation to the user's material.
The bound keeps one write from turning into an unbounded row.

What this module does **not** own: the ``materialScope`` document field, the
prompt, the artifact row itself (``artifact_service``), or which of the two
source shapes a caller is allowed to produce - the card path decides that in
``app.services.agent.tools.artifacts``.
"""
from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from app.services.retrieval_contract import locates_material
from app.storage.database import get_readonly_connection
from app.storage.repositories import list_chunks

#: How many quoted passages one artifact may record. A citation list is a
#: pointer back to the material, not a second copy of it.
MAX_PASSAGE_SOURCES = 8


@contextmanager
def _reader(*, conn: Any = None, db_path: Path | str | None = None) -> Iterator[Any]:
    """The connection to read material through: the caller's, else read-only."""
    if conn is not None:
        yield conn
        return
    if db_path is None:
        raise ValueError("verified_passages needs a connection or a db_path")
    with closing(get_readonly_connection(db_path)) as opened:
        yield opened


def _quote(claim: Any) -> tuple[str, str] | None:
    """The ``(chunkId, excerpt)`` a claim really states, or ``None``.

    A claim names a chunk and quotes it. Anything else - a document id, a page
    without a quote, a claim carrying whitespace-padded text - is not a locator
    and is refused rather than normalised into one.
    """
    if not isinstance(claim, Mapping):
        return None
    chunk_id = claim.get("chunkId")
    excerpt = claim.get("excerpt")
    if not isinstance(chunk_id, str) or not chunk_id or chunk_id != chunk_id.strip():
        return None
    if not isinstance(excerpt, str) or not excerpt or excerpt != excerpt.strip():
        return None
    return chunk_id, excerpt


def identity_sources(
    *,
    thread_id: object = None,
    learning_unit_id: object = None,
    document_id: object = None,
    content_revision_id: object = None,
) -> list[dict[str, Any]]:
    """The identity entries: the thread, then the chapter at its revision.

    Both artifacts name what they were made from with the same two shapes, so
    the shapes are written once here. A missing ``learning_unit_id`` is the
    no-material case: there is no chapter to point at, and an entry with an empty
    id would be an identity of nothing.
    """
    sources: list[dict[str, Any]] = []
    if thread_id:
        sources.append({"kind": "study_thread", "id": thread_id})
    if learning_unit_id:
        sources.append({
            "kind": "learning_unit",
            "id": learning_unit_id,
            "documentId": document_id,
            "contentRevisionId": content_revision_id,
        })
    return sources


def verified_passages(
    claims: object,
    *,
    document_id: str,
    learning_unit_id: str,
    content_revision_id: str | None,
    rendered: str,
    db_path: Path | str | None = None,
    conn: Any = None,
) -> list[dict[str, Any]]:
    """The quoted passages this chapter contains **and** this document says.

    The explainer's passage check (``explainer_sources`` above builds the list it
    belongs in); no card calls this, see the module docstring for why.

    Empty when there is nothing to verify: no claims, no material, a chapter that
    is no longer the current revision, a quote that does not locate its chunk, or
    a quote the document never says. Never raises for a bad claim - a model that
    cites badly loses the citation, not the write.
    """
    if not isinstance(claims, Sequence) or isinstance(claims, (str, bytes)) or not claims:
        return []
    if not isinstance(rendered, str):
        # No rendered text means no answer to find the quote in: nothing passes.
        return []
    if not document_id or not learning_unit_id or not content_revision_id:
        return []
    with _reader(conn=conn, db_path=db_path) as reader:
        unit = reader.execute(
            "SELECT source_refs_json, content_revision_id FROM learning_units"
            " WHERE id = ? AND document_id = ?",
            (learning_unit_id, document_id),
        ).fetchone()
        if unit is None or unit["content_revision_id"] != content_revision_id:
            # A superseded chapter cannot be cited: its chunk ids point at text
            # that is no longer what the reader sees.
            return []
        chunk_ids = _unit_chunk_ids(unit["source_refs_json"])
        if not chunk_ids:
            return []
        chunks = {
            str(row["id"]): row
            for row in list_chunks(reader, document_id)
            if str(row["id"]) in chunk_ids
        }

    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for claim in claims:
        resolved = _quote(claim)
        if resolved is None:
            continue
        chunk_id, excerpt = resolved
        chunk = chunks.get(chunk_id)
        if chunk is None or chunk_id in seen:
            continue
        if not locates_material(str(chunk["content"]), excerpt):
            continue
        if excerpt not in rendered:
            # The material does contain the quote, but this document does not say
            # it: the reader would look for it and find something else.
            continue
        seen.add(chunk_id)
        sources.append({
            "kind": "chunk",
            "chunkId": chunk_id,
            "documentId": document_id,
            "contentRevisionId": content_revision_id,
            "learningUnitId": learning_unit_id,
            "page": chunk["page_start"],
            "excerpt": excerpt,
        })
        if len(sources) >= MAX_PASSAGE_SOURCES:
            break
    return sources


def _unit_chunk_ids(source_refs_json: object) -> set[str]:
    """The chunk ids the chapter was built from (its own stored locators)."""
    try:
        refs = json.loads(str(source_refs_json) or "[]")
    except ValueError:
        return set()
    if not isinstance(refs, list):
        return set()
    return {
        str(ref["chunkId"])
        for ref in refs
        if isinstance(ref, Mapping) and isinstance(ref.get("chunkId"), str) and ref["chunkId"]
    }


def explainer_sources(
    binding: Mapping[str, Any],
    claims: object = None,
    *,
    rendered: str,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """The explainer artifact's source list: identity first, then quoted passages.

    ``rendered`` is the explainer document's own text - the caller passes the
    summary and step panel it is about to store, which is what the reader sees.
    It is deliberately not the ``fallbackBlocks`` prop tree: a prop is not a
    reader-facing string just because it is a prop (see the module docstring).

    A no-material explanation has **no** learning-unit provenance: there is no
    chunk, document or revision to point at, and that emptiness is part of the
    contract (see ``materialScope`` on the document). It is also why a claim the
    model makes in that mode is dropped instead of verified: the binding carries
    no chapter row to check it against.
    """
    unit = binding.get("unit")
    chapter = unit if isinstance(unit, Mapping) and unit else None
    sources = identity_sources(
        thread_id=binding["bindingId"] if binding["bindingKind"] == "study_thread" else None,
        learning_unit_id=binding["learningUnitId"] if chapter is not None else None,
        document_id=binding["documentId"] if chapter is not None else None,
        content_revision_id=chapter.get("content_revision_id") if chapter is not None else None,
    )
    if chapter is None:
        return sources
    sources.extend(
        verified_passages(
            claims,
            document_id=str(binding["documentId"]),
            learning_unit_id=str(binding["learningUnitId"]),
            content_revision_id=chapter.get("content_revision_id"),
            rendered=rendered,
            db_path=db_path,
        )
    )
    return sources


__all__ = [
    "MAX_PASSAGE_SOURCES",
    "explainer_sources",
    "identity_sources",
    "verified_passages",
]
