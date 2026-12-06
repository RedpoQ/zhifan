"""What a stored artifact may name as its source (``artifacts.sources_json``).

One owner for the whole rule (#519):

* an artifact's source list carries the *identity* of what it was made from
  (the thread, the chapter at its content revision) **plus** the material
  passages the answer actually quoted;
* a passage is stored only when it verifies against the material the caller was
  given: the chunk must belong to that chapter at that content revision, and the
  quote must really locate that chunk (``retrieval_contract``). The chapter's own
  text is never registered as a citation just because it was in the prompt;
* a passage is also stored only when the artifact **shows** it: ``rendered`` is
  the text the reader gets (the explanation body and its step panel, or the
  strings a card's blocks render), and a quote that is not a literal substring
  of it is dropped. Locating a chunk proves the sentence exists in the user's
  material; it does not prove this answer used it, and a source the reader
  cannot find in the artifact is the same false citation as an invented quote,
  only harder to notice (#519 review). ``blocks_rendered_text`` is the card
  side of that check;
* what a card renders is a prop's string **only when that prop describes what
  is on screen**. Props also carry references to other elements - a block's
  ``id`` and ``component``, and a prop that names another node such as
  ``bindSliderId``. Those are never displayed, so a quote that happens to equal
  one was not shown either. The test is the prop's **name**: ``id``, or any name
  ending in ``Id``, at any depth. A per-component list of "which props are
  references" is deliberately absent - the component specs live in the frontend
  catalog (``frontend/src/lib/workspace/openui/catalog.ts``), and a copy here
  would be a second owner that silently rots when a component changes;
* nothing verifies, and the list keeps the identity entries it already had. An
  artifact made with no material keeps ``[]``. Empty means "no verifiable source
  was recorded", never "collection failed" - the explainer's document already
  separates the two with ``materialScope``, so no second marker is invented here.
  A binding without a resolved chapter row is the no-material case, and it is
  also the case where there is nothing to verify against.

Why the verification exists: the model supplies the quote, and without a check
any string it invents is stored as a credible citation to the user's material.
The bound keeps one write from turning into an unbounded row.

What this module does **not** own: the ``materialScope`` document field, the
prompt, or the artifact row itself - those belong to the explainer and
``artifact_service``.
"""
from __future__ import annotations

import json
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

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


def blocks_rendered_text(blocks: object) -> str:
    """The text an OpenUI block list shows, joined with newlines.

    Only strings under a block's ``props``, minus the props that name another
    element instead of describing what is shown (``_is_reference_prop``). Envelope
    metadata (``id``, ``component``) and reference props are not text the reader
    sees, so a quote that matches one was never displayed. Nested prop values (a
    ``steps`` list with its notes, a comparison's side labels, a list of options)
    are rendered too, so they count. Nothing is normalised - the caller compares
    this verbatim.
    """
    if not isinstance(blocks, Sequence) or isinstance(blocks, (str, bytes)):
        return ""
    parts: list[str] = []
    for block in blocks:
        if isinstance(block, Mapping):
            _rendered_leaves(block.get("props"), parts)
    return "\n".join(parts)


def _rendered_leaves(value: object, into: list[str]) -> None:
    """Collect the strings one prop value renders, in document order."""
    if isinstance(value, str):
        if value.strip():
            into.append(value)
    elif isinstance(value, Mapping):
        for name, item in value.items():
            if not _is_reference_prop(name):
                _rendered_leaves(item, into)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for item in value:
            _rendered_leaves(item, into)


def _is_reference_prop(name: object) -> bool:
    """Whether a prop name points at another element rather than at text.

    ``id`` and ``<something>Id`` (``bindSliderId``) hold the identity of another
    node - an id the frontend resolves. The reader operates that node; the value
    itself is never drawn. The suffix is matched case-sensitively, so an ordinary
    word ending in "id" (``valid``) stays text.
    """
    return isinstance(name, str) and (name == "id" or name.endswith("Id"))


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
    """The quoted passages this chapter contains **and** this artifact shows.

    Empty when there is nothing to verify: no claims, no material, a chapter that
    is no longer the current revision, a quote that does not locate its chunk, or
    a quote the artifact never renders. Never raises for a bad claim - a model
    that cites badly loses the citation, not the write.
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
            # The material does contain the quote, but this artifact does not
            # show it: the reader would look for it and find something else.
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

    ``rendered`` is the stored document's static text - the caller passes the
    text of the ``fallbackBlocks`` it is about to write, which is the same
    summary and step panel the reader sees.

    A no-material explanation has **no** learning-unit provenance: there is no
    chunk, document or revision to point at, and that emptiness is part of the
    contract (see ``materialScope`` on the document). It is also why a claim the
    model makes in that mode is dropped instead of verified: the binding carries
    no chapter row to check it against.
    """
    sources: list[dict[str, Any]] = []
    if binding["bindingKind"] == "study_thread":
        sources.append({"kind": "study_thread", "id": binding["bindingId"]})
    unit = binding.get("unit")
    if not isinstance(unit, Mapping) or not unit:
        return sources
    sources.append(
        {
            "kind": "learning_unit",
            "id": binding["learningUnitId"],
            "documentId": binding["documentId"],
            "contentRevisionId": unit.get("content_revision_id"),
        }
    )
    sources.extend(
        verified_passages(
            claims,
            document_id=str(binding["documentId"]),
            learning_unit_id=str(binding["learningUnitId"]),
            content_revision_id=unit.get("content_revision_id"),
            rendered=rendered,
            db_path=db_path,
        )
    )
    return sources


__all__ = [
    "MAX_PASSAGE_SOURCES",
    "blocks_rendered_text",
    "explainer_sources",
    "verified_passages",
]
