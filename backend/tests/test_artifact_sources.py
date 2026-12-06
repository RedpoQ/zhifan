"""#519 / #531: what a stored artifact may name as its source, and what it may not.

The product question: reading an artifact back over HTTP, can the user see
*which* passage of their material it quotes - and is a quote the material does
not contain ever shown to them as a citation?

Covered here:

* the explainer's list: identity first, then a passage that really locates a
  chunk of the chapter at its current revision **and** appears in the
  explanation's own document text (the "有来源" side);
* a quote the material does not contain, a quote the material contains but the
  explanation never says, a chunk of another chapter, and a chapter that is no
  longer the current revision are all dropped (the record keeps the identity
  entries it has, so "nothing verified" is an empty list and never an invented
  citation);
* a thread with no material keeps its thread identity and no passage at all (the
  "无来源" side of the same comparison).

The corpus a quote is looked for in is the row's own content, never an OpenUI
prop tree: which props are drawn is owned by the frontend catalog, and the card
path stopped recording passages rather than guessing it (#531, split from #519).
Its own cases live in ``test_agent_artifact_tool.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import artifact_sources
from app.storage import database, init_database

DOC_ID = "doc-sources"
REVISION = "rev-sources"
UNIT_ID = "doc-sources-rev-sources-lu-0001"
CHUNK_A = "chunk-sources-a"
CHUNK_B = "chunk-sources-b"
OTHER_CHAPTER_CHUNK = "chunk-other-chapter"
TIMESTAMP = "2026-12-06T00:00:00+00:00"

BODY_A = (
    "分层架构的价值不在分了几层，而在于依赖方向只能从外层指向内层。"
    "这条方向规则才是分层真正保护的东西。"
)
BODY_B = "适配层只负责把请求翻译成领域调用，把结果翻译成响应。"
#: The text the artifact shows. Only a quote from here may be recorded.
RENDERED = (
    "分层的价值不在层数，依赖方向只能从外层指向内层。适配层只翻译，业务判断留在领域层。"
    "这条方向规则才是分层真正保护的东西。"
)
#: A material sentence a card can put in a rendered prop *or* in a reference prop.
SHOWN_QUOTE = "依赖方向只能从外层指向内层"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    with database.get_connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,2,'ready',?,?,?)",
            (DOC_ID, "分层架构", "layers.md", "/tmp/layers.md", TIMESTAMP, TIMESTAMP, REVISION),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?, '[]','[]',?,?, 'active',?,?)",
            (
                UNIT_ID,
                DOC_ID,
                "分层架构与依赖方向",
                "摘要",
                f'[{{"chunkId": "{CHUNK_A}"}}, {{"chunkId": "{CHUNK_B}"}}]',
                REVISION,
                TIMESTAMP,
                TIMESTAMP,
            ),
        )
        for chunk_id, page, body in (
            (CHUNK_A, 1, BODY_A),
            (CHUNK_B, 2, BODY_B),
            (OTHER_CHAPTER_CHUNK, 3, "另一章讲的是复习曲线和间隔重复。"),
        ):
            conn.execute(
                "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
                " content, token_count, created_at) VALUES (?,?,?,?,?,?,10,?)",
                (chunk_id, DOC_ID, page, page, "分层架构与依赖方向", body, TIMESTAMP),
            )
    return path


def _passages(
    claims: object, db_path: Path, *, revision: str | None = REVISION, rendered: str = RENDERED
) -> list[dict]:
    return artifact_sources.verified_passages(
        claims,
        document_id=DOC_ID,
        learning_unit_id=UNIT_ID,
        content_revision_id=revision,
        rendered=rendered,
        db_path=db_path,
    )


def _material_binding() -> dict:
    return {
        "bindingKind": "study_thread",
        "bindingId": "thread-sources",
        "materialScope": "material",
        "documentId": DOC_ID,
        "learningUnitId": UNIT_ID,
        "unit": {"content_revision_id": REVISION},
    }


def _no_material_binding() -> dict:
    return {
        "bindingKind": "study_thread",
        "bindingId": "thread-sources",
        "materialScope": "none",
        "thread": {"id": "thread-sources"},
        "draft": "",
    }


# ---------------------------------------------------------------------------
# 有来源 / 无来源: the comparison this ticket asks for
# ---------------------------------------------------------------------------


def test_a_quoted_passage_of_the_chapter_is_recorded(db_path: Path) -> None:
    claims = [{"chunkId": CHUNK_A, "page": 1, "excerpt": "依赖方向只能从外层指向内层"}]

    assert _passages(claims, db_path) == [
        {
            "kind": "chunk",
            "chunkId": CHUNK_A,
            "documentId": DOC_ID,
            "contentRevisionId": REVISION,
            "learningUnitId": UNIT_ID,
            # The page is read from the chunk the quote located, never from the
            # claim: a model-supplied page is exactly the thing that could be wrong.
            "page": 1,
            "excerpt": "依赖方向只能从外层指向内层",
        }
    ]


def test_the_whole_chunk_can_be_quoted(db_path: Path) -> None:
    assert [ref["chunkId"] for ref in _passages(
        [{"chunkId": CHUNK_B, "excerpt": BODY_B}], db_path, rendered=BODY_B
    )] == [CHUNK_B]


def test_no_claim_means_no_passage(db_path: Path) -> None:
    assert _passages([], db_path) == []
    assert _passages(None, db_path) == []


# ---------------------------------------------------------------------------
# What may never become a credible source
# ---------------------------------------------------------------------------


def test_a_quote_the_material_does_not_contain_is_dropped(db_path: Path) -> None:
    claims = [{"chunkId": CHUNK_A, "excerpt": "这句话资料里根本没有出现过"}]

    assert _passages(claims, db_path) == []


def test_a_quote_the_artifact_never_shows_is_dropped(db_path: Path) -> None:
    """#519 review: locating a chunk proves the sentence exists, not that it was used.

    ``这条方向规则才是分层真正保护的东西`` really is in ``CHUNK_A``, so every
    material-side check passes. When the artifact's text does not show it, it may
    not be recorded: a source the reader cannot find in the answer is a citation
    to nothing, and a checked-but-unrendered quote walks through exactly the same
    door as an invented one.
    """
    claims = [{"chunkId": CHUNK_A, "excerpt": "这条方向规则才是分层真正保护的东西"}]

    # The same claim, two artifacts: the one that shows the sentence records it,
    # the one that does not records nothing.
    assert [ref["chunkId"] for ref in _passages(claims, db_path)] == [CHUNK_A]
    assert _passages(claims, db_path, rendered="分层的价值不在层数。") == []


def test_a_claim_without_rendered_text_is_dropped(db_path: Path) -> None:
    """No rendered text is not a wildcard: nothing can be found in it."""
    claims = [{"chunkId": CHUNK_A, "excerpt": "依赖方向只能从外层指向内层"}]

    assert _passages(claims, db_path, rendered="") == []
    assert artifact_sources.verified_passages(
        claims,
        document_id=DOC_ID,
        learning_unit_id=UNIT_ID,
        content_revision_id=REVISION,
        rendered=None,  # type: ignore[arg-type]
        db_path=db_path,
    ) == []


def test_a_chunk_of_another_chapter_is_dropped(db_path: Path) -> None:
    """The chunk exists in this document, so only the chapter decides scope."""

    claims = [{"chunkId": OTHER_CHAPTER_CHUNK, "excerpt": "另一章讲的是复习曲线"}]

    assert _passages(claims, db_path) == []


def test_a_chunk_that_does_not_exist_is_dropped(db_path: Path) -> None:
    assert _passages([{"chunkId": "chunk-made-up", "excerpt": BODY_A}], db_path) == []


def test_a_superseded_revision_is_dropped(db_path: Path) -> None:
    claims = [{"chunkId": CHUNK_A, "excerpt": "依赖方向只能从外层指向内层"}]

    assert _passages(claims, db_path, revision="rev-previous") == []
    assert _passages(claims, db_path, revision=None) == []


def test_a_claim_without_a_locator_is_dropped(db_path: Path) -> None:
    """A document-level or padded claim is not a locator and is not normalised."""

    assert _passages([{"kind": "document", "id": DOC_ID}], db_path) == []
    assert _passages([{"chunkId": CHUNK_A, "excerpt": f" {BODY_A}"}], db_path) == []
    assert _passages(["not-a-claim"], db_path) == []


def test_each_chunk_is_recorded_once(db_path: Path) -> None:
    claims = [
        {"chunkId": CHUNK_A, "excerpt": "依赖方向只能从外层指向内层"},
        {"chunkId": CHUNK_A, "excerpt": "这条方向规则才是分层真正保护的东西"},
    ]

    assert [ref["excerpt"] for ref in _passages(claims, db_path)] == [
        "依赖方向只能从外层指向内层"
    ]


# ---------------------------------------------------------------------------
# The explainer's list: identity first, then what its own text shows
# ---------------------------------------------------------------------------


def _explainer_sources(claims: object, db_path: Path, *, rendered: str = RENDERED) -> list[dict]:
    return artifact_sources.explainer_sources(
        _material_binding(), claims, rendered=rendered, db_path=db_path
    )


def _passage_ids(claims: object, db_path: Path, *, rendered: str = RENDERED) -> list[str]:
    return [
        ref["chunkId"]
        for ref in _explainer_sources(claims, db_path, rendered=rendered)
        if ref["kind"] == "chunk"
    ]


def test_identity_sources_are_the_thread_then_the_chapter() -> None:
    """One owner for the two identity shapes both artifacts write."""
    assert artifact_sources.identity_sources(
        thread_id="thread-1",
        learning_unit_id=UNIT_ID,
        document_id=DOC_ID,
        content_revision_id=REVISION,
    ) == [
        {"kind": "study_thread", "id": "thread-1"},
        {
            "kind": "learning_unit",
            "id": UNIT_ID,
            "documentId": DOC_ID,
            "contentRevisionId": REVISION,
        },
    ]
    # No chapter id is the no-material case: there is nothing to point at.
    assert artifact_sources.identity_sources(thread_id="thread-1") == [
        {"kind": "study_thread", "id": "thread-1"}
    ]
    assert artifact_sources.identity_sources() == []


def test_a_quote_the_explanation_shows_is_recorded(db_path: Path) -> None:
    """(a) The sentence locates the chunk **and** the document says it."""
    sources = _explainer_sources([{"chunkId": CHUNK_A, "excerpt": SHOWN_QUOTE}], db_path)

    assert sources[:2] == [
        {"kind": "study_thread", "id": "thread-sources"},
        {
            "kind": "learning_unit",
            "id": UNIT_ID,
            "documentId": DOC_ID,
            "contentRevisionId": REVISION,
        },
    ]
    assert sources[2:] == [
        {
            "kind": "chunk",
            "chunkId": CHUNK_A,
            "documentId": DOC_ID,
            "contentRevisionId": REVISION,
            "learningUnitId": UNIT_ID,
            "page": 1,
            "excerpt": SHOWN_QUOTE,
        }
    ]


def test_a_quote_the_explanation_does_not_say_is_dropped(db_path: Path) -> None:
    """(b) Real chunk, real sentence, absent from the document text: dropped.

    ``这条方向规则才是分层真正保护的东西`` is in ``CHUNK_A``, so every
    material-side check passes. The document the reader gets never says it, so
    storing it would point at a sentence the explanation did not make.
    """
    claims = [{"chunkId": CHUNK_A, "excerpt": "这条方向规则才是分层真正保护的东西"}]

    assert _passage_ids(claims, db_path) == [CHUNK_A]
    assert [ref["kind"] for ref in _explainer_sources(claims, db_path, rendered="分层的价值不在层数。")] == [
        "study_thread",
        "learning_unit",
    ]


def test_a_falsified_or_cross_scope_quote_is_dropped(db_path: Path) -> None:
    """(c) Not in the material, another chapter, a superseded revision: absent."""
    other_chapter = [{"chunkId": OTHER_CHAPTER_CHUNK, "excerpt": "另一章讲的是复习曲线"}]

    assert _passage_ids([{"chunkId": CHUNK_A, "excerpt": "这句话资料里根本没有出现过"}], db_path) == []
    assert _passage_ids(other_chapter, db_path) == []
    # Shown in the document text, so only the chapter scope can drop it.
    assert _passage_ids(
        other_chapter, db_path, rendered=f"{RENDERED}\n另一章讲的是复习曲线"
    ) == []
    # A chapter that is no longer the current revision cannot be cited either:
    # its chunk ids point at text that is no longer what the reader sees.
    assert _passages(
        [{"chunkId": CHUNK_A, "excerpt": SHOWN_QUOTE}], db_path, revision="rev-previous"
    ) == []


def test_a_material_explanation_without_a_claim_keeps_identity_only(db_path: Path) -> None:
    assert [ref["kind"] for ref in _explainer_sources(None, db_path)] == [
        "study_thread",
        "learning_unit",
    ]


def test_a_no_material_explanation_records_thread_identity_only(db_path: Path) -> None:
    """(e) No chapter: the thread, and no passage even when a claim names one.

    A claim a model makes in that mode is dropped instead of verified - the
    binding carries no chapter row to check it against, and there is nothing to
    point a chunk citation at.
    """
    assert artifact_sources.explainer_sources(
        _no_material_binding(), None, rendered=RENDERED, db_path=db_path
    ) == [{"kind": "study_thread", "id": "thread-sources"}]
    assert artifact_sources.explainer_sources(
        _no_material_binding(),
        [{"chunkId": CHUNK_A, "excerpt": SHOWN_QUOTE}],
        rendered=RENDERED,
        db_path=db_path,
    ) == [{"kind": "study_thread", "id": "thread-sources"}]
