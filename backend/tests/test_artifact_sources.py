"""#519: what a stored artifact may name as its source, and what it may not.

The product question: reading a card back over HTTP, can the user see *which*
passage of their material the explanation quoted - and is a quote the material
does not contain ever shown to them as a citation?

Covered here:

* a passage that really locates a chunk of the chapter is recorded with its
  chunk id, page and quote (the "有来源" side);
* a quote the material does not contain, a chunk of another chapter, and a
  chapter that is no longer the current revision are all dropped (the record
  keeps the identity entries it has, so "nothing verified" is an empty list and
  never an invented citation);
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


def _passages(claims: object, db_path: Path, *, revision: str | None = REVISION) -> list[dict]:
    return artifact_sources.verified_passages(
        claims,
        document_id=DOC_ID,
        learning_unit_id=UNIT_ID,
        content_revision_id=revision,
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
        [{"chunkId": CHUNK_B, "excerpt": BODY_B}], db_path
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
# The explainer's list is built by the same rule
# ---------------------------------------------------------------------------


def test_explainer_sources_keep_identity_then_add_verified_passages(db_path: Path) -> None:
    sources = artifact_sources.explainer_sources(
        _material_binding(),
        [{"chunkId": CHUNK_A, "excerpt": "依赖方向只能从外层指向内层"}],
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
    sources = artifact_sources.explainer_sources(_material_binding(), None, db_path=db_path)

    assert [ref["kind"] for ref in sources] == ["study_thread", "learning_unit"]


def test_a_no_material_explanation_records_no_source(db_path: Path) -> None:
    """A thread with no chapter keeps its own empty answer, claims or not."""

    assert artifact_sources.explainer_sources(
        _no_material_binding(), [{"chunkId": CHUNK_A, "excerpt": "依赖方向只能从外层指向内层"}],
        db_path=db_path,
    ) == [{"kind": "study_thread", "id": "thread-sources"}]
