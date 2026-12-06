"""#519: what a stored artifact may name as its source, and what it may not.

The product question: reading a card back over HTTP, can the user see *which*
passage of their material the explanation quoted - and is a quote the material
does not contain ever shown to them as a citation?

Covered here:

* a passage that really locates a chunk of the chapter **and** appears in the
  artifact's own text is recorded with its chunk id, page and quote (the "有来源"
  side);
* a quote the material does not contain, a quote the material contains but the
  artifact never shows, a quote that only matches a block's envelope metadata, a
  chunk of another chapter, and a chapter that is no longer the current revision
  are all dropped (the record keeps the identity entries it has, so "nothing
  verified" is an empty list and never an invented citation);
* the same rule decides the explainer's list: identity first, verified passages
  after, and no passage at all when the thread has no material (the "无来源"
  side of the same comparison).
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
# What counts as the artifact's text: rendered props, never envelope metadata
# ---------------------------------------------------------------------------


def test_block_text_reads_props_but_not_envelope_metadata() -> None:
    blocks = [
        {"id": "el_intro", "component": "markdown", "props": {"text": "正文一段"}},
        {
            "id": "el_steps",
            "component": "steps",
            "props": {"title": "要点", "steps": ["第一条", "第二条"]},
        },
    ]

    rendered = artifact_sources.blocks_rendered_text(blocks)

    assert rendered == "正文一段\n要点\n第一条\n第二条"
    assert "el_intro" not in rendered
    assert "markdown" not in rendered


def test_a_quote_that_only_matches_block_metadata_is_dropped(db_path: Path) -> None:
    """A block's ``id``/``component`` are not shown, so they prove nothing."""
    blocks = [{"id": "这条方向规则才是分层真正保护的东西", "component": "markdown", "props": {"text": "无关正文"}}]
    claims = [{"chunkId": CHUNK_A, "excerpt": "这条方向规则才是分层真正保护的东西"}]

    assert _passages(claims, db_path, rendered=artifact_sources.blocks_rendered_text(blocks)) == []


def test_block_text_of_a_non_list_is_empty() -> None:
    assert artifact_sources.blocks_rendered_text(None) == ""
    assert artifact_sources.blocks_rendered_text("not-blocks") == ""
    assert artifact_sources.blocks_rendered_text(["not-a-block"]) == ""


def test_block_text_skips_a_prop_that_references_another_element(db_path: Path) -> None:
    """``bindSliderId`` names the slider a block follows; it is not text (#519).

    A string leaf under ``props`` is only text when it describes what the reader
    sees. A prop named ``id`` or ending in ``Id`` identifies another element
    instead, so a quote that happens to equal its value was never displayed - the
    same false citation as matching a block's envelope ``id``.
    """
    blocks = [
        {
            "id": "el_trace",
            "component": "codeTrace",
            "props": {
                "title": "代码轨迹",
                "code": "for layer in layers: pass",
                "bindSliderId": SHOWN_QUOTE,
            },
        }
    ]

    rendered = artifact_sources.blocks_rendered_text(blocks)

    assert rendered == "代码轨迹\nfor layer in layers: pass"
    assert _passages(
        [{"chunkId": CHUNK_A, "excerpt": SHOWN_QUOTE}], db_path, rendered=rendered
    ) == []


@pytest.mark.parametrize(
    "props",
    [
        # markdown body
        {"text": SHOWN_QUOTE},
        # plain display text
        {"title": "先看这一段", "body": SHOWN_QUOTE},
        # a step's note, nested in the steps list
        {"title": "步骤", "steps": [{"line": 1, "note": SHOWN_QUOTE}]},
        # code text
        {"title": "轨迹", "language": "python", "code": f"# {SHOWN_QUOTE}"},
    ],
)
def test_block_text_keeps_the_quote_when_a_displayed_prop_shows_it(
    db_path: Path, props: dict
) -> None:
    """The pairing: the same sentence in a displayed prop is still a source."""
    blocks = [{"id": "el_block", "component": "markdown", "props": props}]

    assert [
        ref["chunkId"]
        for ref in _passages(
            [{"chunkId": CHUNK_A, "excerpt": SHOWN_QUOTE}],
            db_path,
            rendered=artifact_sources.blocks_rendered_text(blocks),
        )
    ] == [CHUNK_A]


def test_block_text_skips_reference_props_at_any_depth() -> None:
    """The rule is the prop name, so nesting cannot smuggle a reference in."""
    blocks = [
        {
            "id": "el_choice",
            "component": "choice",
            "props": {
                "prompt": "选一个",
                "options": ["第一条", "第二条"],
                "steps": [{"line": 1, "note": "第三条", "bindSliderId": "滑杆一"}],
                "fields": [{"id": "字段一", "label": "第四条"}],
            },
        }
    ]

    rendered = artifact_sources.blocks_rendered_text(blocks)

    assert rendered == "选一个\n第一条\n第二条\n第三条\n第四条"
    assert "滑杆一" not in rendered
    assert "字段一" not in rendered


# ---------------------------------------------------------------------------
# The explainer's list is built by the same rule
# ---------------------------------------------------------------------------


def test_explainer_sources_keep_identity_then_add_verified_passages(db_path: Path) -> None:
    sources = artifact_sources.explainer_sources(
        _material_binding(),
        [{"chunkId": CHUNK_A, "excerpt": "依赖方向只能从外层指向内层"}],
        rendered=RENDERED,
        db_path=db_path,
    )

    assert sources[:2] == [
        {"kind": "study_thread", "id": "thread-sources"},
        {
            "kind": "learning_unit",
            "id": UNIT_ID,
            "documentId": DOC_ID,
            "contentRevisionId": REVISION,
        },
    ]
    assert [ref["chunkId"] for ref in sources[2:]] == [CHUNK_A]


def test_explainer_sources_without_a_claim_are_identity_only(db_path: Path) -> None:
    sources = artifact_sources.explainer_sources(
        _material_binding(), None, rendered=RENDERED, db_path=db_path
    )

    assert [ref["kind"] for ref in sources] == ["study_thread", "learning_unit"]


def test_a_no_material_explanation_records_no_source(db_path: Path) -> None:
    """A thread with no chapter keeps its own empty answer, claims or not."""

    assert artifact_sources.explainer_sources(
        _no_material_binding(),
        [{"chunkId": CHUNK_A, "excerpt": "依赖方向只能从外层指向内层"}],
        rendered=RENDERED,
        db_path=db_path,
    ) == [{"kind": "study_thread", "id": "thread-sources"}]
