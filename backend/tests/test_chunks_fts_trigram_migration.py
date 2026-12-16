"""Exercise 0759 on a pre-0759 database: the rebuild swaps the tokenizer.

``chunks_fts`` was created by the frozen baseline with FTS5's default
``unicode61`` tokenizer, which makes a run of Chinese characters one token. The
step drops that table and rebuilds it with ``trigram``, carrying over the rows the
old index already held rather than re-deriving them from ``chunks``: a rebuild of
a search index is the kind of migration that can quietly lose the corpus, so this
file proves what the rebuild has to keep: every indexed chunk still searchable,
the same ``chunk_id``/``document_id``/``content`` values, and a handler for a
database whose ``chunks_fts`` table is empty or missing.

It also proves the behaviour the step exists for: a Chinese word inside a run of
Chinese characters becomes reachable, which it was not before the step.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.storage import database
from app.storage.migrations.m0759_chunks_fts_trigram import MIGRATION

OLD_DDL = """
CREATE VIRTUAL TABLE chunks_fts USING fts5(
  chunk_id UNINDEXED,
  document_id UNINDEXED,
  content
)
"""

TIMESTAMP = "2026-12-13T00:00:00+00:00"

CHUNKS = (
    (
        "chunk-cn",
        "doc-cn",
        "数据库的事务隔离级别分为四种，读未提交是最低的一级，串行化最高。",
    ),
    (
        "chunk-en",
        "doc-cn",
        "Machine learning models require large amounts of training data.",
    ),
)

SELECT_ALL = "SELECT chunk_id, document_id, content FROM chunks_fts ORDER BY chunk_id"


def _seed(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO documents (id, title, file_name, file_path, page_count,"
        " status, created_at, updated_at)"
        " VALUES ('doc-cn', '中文资料', 'cn.pdf', '/tmp/cn.pdf', 1, 'ready', ?, ?)",
        (TIMESTAMP, TIMESTAMP),
    )
    for chunk_id, document_id, content in CHUNKS:
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at)"
            " VALUES (?, ?, 1, 1, NULL, ?, 10, ?)",
            (chunk_id, document_id, content, TIMESTAMP),
        )
    conn.execute(OLD_DDL)
    conn.execute(
        "INSERT INTO chunks_fts (chunk_id, document_id, content)"
        " SELECT id, document_id, content FROM chunks"
    )
    conn.commit()


def _declaration(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'chunks_fts'"
    ).fetchone()
    assert row is not None
    return str(row[0])


def _matches(conn: sqlite3.Connection, expression: str) -> list[str]:
    return [
        str(row[0])
        for row in conn.execute(
            "SELECT chunk_id FROM chunks_fts WHERE chunks_fts MATCH ?"
            " ORDER BY bm25(chunks_fts)",
            (expression,),
        )
    ]


@pytest.fixture()
def pre_0759(tmp_path: Path):
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    with closing(database.get_connection(path)) as conn:
        conn.execute("DROP TABLE chunks_fts")
        _seed(conn)
        yield conn


def test_the_step_replaces_the_default_tokenizer(pre_0759: sqlite3.Connection) -> None:
    conn = pre_0759
    assert "trigram" not in _declaration(conn)

    MIGRATION.apply(conn)

    assert "trigram" in _declaration(conn)


def test_every_chunk_is_searchable_after_the_rebuild(
    pre_0759: sqlite3.Connection,
) -> None:
    conn = pre_0759

    MIGRATION.apply(conn)

    assert [tuple(row) for row in conn.execute(SELECT_ALL)] == [
        (chunk_id, document_id, content)
        for chunk_id, document_id, content in sorted(CHUNKS)
    ]


def test_a_chinese_word_inside_a_run_becomes_reachable(
    pre_0759: sqlite3.Connection,
) -> None:
    conn = pre_0759
    assert _matches(conn, '"隔离级别"') == []

    MIGRATION.apply(conn)

    assert _matches(conn, '"隔离级别"') == ["chunk-cn"]


def test_an_exact_phrase_still_ranks_first(pre_0759: sqlite3.Connection) -> None:
    conn = pre_0759

    MIGRATION.apply(conn)

    assert _matches(conn, '"machine learning"') == ["chunk-en"]


def test_running_the_step_again_changes_nothing(pre_0759: sqlite3.Connection) -> None:
    conn = pre_0759
    MIGRATION.apply(conn)
    declaration = _declaration(conn)

    MIGRATION.apply(conn)

    assert _declaration(conn) == declaration
    assert [tuple(row) for row in conn.execute(SELECT_ALL)] == [
        (chunk_id, document_id, content)
        for chunk_id, document_id, content in sorted(CHUNKS)
    ]


def test_an_empty_corpus_is_not_an_error(tmp_path: Path) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    with closing(database.get_connection(path)) as conn:
        conn.execute("DROP TABLE chunks_fts")
        conn.execute(OLD_DDL)
        conn.commit()

        MIGRATION.apply(conn)

        assert "trigram" in _declaration(conn)
        assert conn.execute(SELECT_ALL).fetchall() == []


def test_the_old_shape_is_left_alone_when_the_table_is_missing(
    tmp_path: Path,
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    with closing(database.get_connection(path)) as conn:
        conn.execute("DROP TABLE chunks_fts")
        conn.commit()

        MIGRATION.apply(conn)

        names = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE name = 'chunks_fts'"
            )
        }
        assert names == set()


def test_a_chunk_the_index_did_not_hold_is_not_invented(
    pre_0759: sqlite3.Connection,
) -> None:
    """升级只换分词器，不顺手修索引漂移：旧索引里没有的行，升级后也不会有。"""
    conn = pre_0759
    conn.execute("DELETE FROM chunks_fts WHERE chunk_id = 'chunk-en'")
    conn.commit()

    MIGRATION.apply(conn)

    assert [row[0] for row in conn.execute(SELECT_ALL)] == ["chunk-cn"]
