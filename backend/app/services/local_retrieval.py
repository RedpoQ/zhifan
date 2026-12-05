"""基于 SQLite FTS5 的最小本地 chunk 检索服务。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# The call site binds the result to a local named `connection`; importing the
# manager under that name would shadow it and raise UnboundLocalError.
from app.storage import connection as storage_connection

#: The largest number of chunks one query may ask for. The tool schema
#: (``document.search``) declares this as its ``maximum`` and the agent gate
#: refuses a larger ``topK`` instead of answering with a quietly clamped set
#: (#479); the clamp below stays for callers that do not come through the gate.
MAX_TOP_K = 20


@dataclass(frozen=True, slots=True)
class ChunkSearchResult:
    chunk_id: str
    document_id: str
    page_start: int
    page_end: int
    section: str | None
    content: str
    score: float


def _build_phrase_query(query: str) -> str:
    escaped = query.strip().replace('"', '""')
    return f'"{escaped}"'


def search_chunks(
    query: str,
    *,
    db_path: Path | str,
    document_id: str | None = None,
    top_k: int = 5,
) -> list[ChunkSearchResult]:
    """在 chunks_fts 中检索与 query 相关的 chunk 片段。

    使用 bm25(chunks_fts) 评分，分数越小越相关。
    """
    if not query or not query.strip():
        return []

    if top_k <= 0:
        return []

    if top_k > MAX_TOP_K:
        top_k = MAX_TOP_K

    resolved_db_path = Path(db_path)
    if not resolved_db_path.exists():
        return []

    fts_query = _build_phrase_query(query)

    if document_id is not None:
        sql = """
            SELECT
                c.id AS chunk_id,
                c.document_id,
                c.page_start,
                c.page_end,
                c.section,
                c.content,
                bm25(chunks_fts) AS score
            FROM chunks_fts AS fts
            JOIN chunks AS c ON c.id = fts.chunk_id
            WHERE chunks_fts MATCH ? AND fts.document_id = ?
            ORDER BY score ASC
            LIMIT ?;
        """
        params: tuple[object, ...] = (fts_query, document_id, top_k)
    else:
        sql = """
            SELECT
                c.id AS chunk_id,
                c.document_id,
                c.page_start,
                c.page_end,
                c.section,
                c.content,
                bm25(chunks_fts) AS score
            FROM chunks_fts AS fts
            JOIN chunks AS c ON c.id = fts.chunk_id
            WHERE chunks_fts MATCH ?
            ORDER BY score ASC
            LIMIT ?;
        """
        params = (fts_query, top_k)

    with storage_connection(resolved_db_path) as connection:
        try:
            rows = connection.execute(sql, params).fetchall()
        except Exception:
            # FTS5 查询语法错误或其他异常时返回空结果
            return []

    return [
        ChunkSearchResult(
            chunk_id=row["chunk_id"],
            document_id=row["document_id"],
            page_start=row["page_start"],
            page_end=row["page_end"],
            section=row["section"],
            content=row["content"],
            score=row["score"],
        )
        for row in rows
    ]
