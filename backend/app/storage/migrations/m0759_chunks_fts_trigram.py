"""0759: the chunk index tokenizes Chinese by trigram, not by whole runs.

``chunks_fts`` was created with FTS5's default ``unicode61`` tokenizer. That
tokenizer treats a run of Chinese characters as one token, so ``隔离级别`` inside
``数据库的事务隔离级别分为四种`` is not a token at all. No query form reaches it:
the quoted phrase, the bare term and the prefix form all miss, and FTS5 has no
infix wildcard. Chinese retrieval therefore only worked when the word happened to
sit between two punctuation marks, which is why a word search returned nothing on
real material while the same index answered English fine.

``trigram`` indexes every three-character sequence, so a word is a substring and
a substring query resolves. ``note_search_fts`` (m0008) already chose it for this
reason; this step gives the chunk index the same tokenizer.

The three-character minimum belongs to the tokenizer and is handled by the
retrieval service, not here.

``schema.sql`` is the frozen baseline and stays untouched: a fresh database gets
the ``unicode61`` table from it, and this step replaces that table later in the
same startup.

The rows are re-inserted exactly as the old index held them, in the same order.
An upgrade must not rewrite a row that was already there, and repairing index
drift is a separate, deliberate operation, so a row the old index lacked stays
absent.
"""

from __future__ import annotations

import sqlite3

from . import Migration

TABLE = "chunks_fts"
TOKENIZER = "trigram"

CREATE_SQL = f"""
CREATE VIRTUAL TABLE {TABLE} USING fts5(
  chunk_id UNINDEXED,
  document_id UNINDEXED,
  content,
  tokenize='{TOKENIZER}'
)
"""


def _declaration(conn: sqlite3.Connection) -> str | None:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (TABLE,),
    ).fetchone()
    if row is None:
        return None
    return str(row[0] or "")


def apply(conn: sqlite3.Connection) -> None:
    declared = _declaration(conn)
    if declared is None:
        return
    if TOKENIZER in declared:
        return
    rows = conn.execute(
        f"SELECT chunk_id, document_id, content FROM {TABLE} ORDER BY rowid"
    ).fetchall()
    conn.execute(f"DROP TABLE {TABLE}")
    conn.execute(CREATE_SQL)
    conn.executemany(
        f"INSERT INTO {TABLE} (chunk_id, document_id, content) VALUES (?, ?, ?)",
        [tuple(row) for row in rows],
    )


MIGRATION = Migration(
    version="0759_chunks_fts_trigram", name="chunks_fts_trigram", apply=apply,
)
