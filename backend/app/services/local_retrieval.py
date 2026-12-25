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


MIN_MATCH_CHARS = 3
"""The fewest characters an FTS5 ``trigram`` phrase can match.

The tokenizer indexes three-character sequences, so a shorter query indexes
nothing and reaches the substring path below instead of the index.
"""

FUZZY_WINDOW_CHARS = 4
"""How long a fragment has to be before it may stand as a fuzzy term.

Three-character fragments collide with ordinary text: on a 2108-chunk corpus an
unrelated question ("量子纠缠与超弦理论的统一") matched three chunks through
fragments like ``理论的`` while a four-character fragment matched none, and
``学习单元怎么组织`` still reached every chunk holding ``学习单元``. So the windows
are four characters, not the tokenizer minimum.
"""

FUZZY_LIKE_CHARS = 2
"""The shortest term ``content LIKE`` may be asked for.

A query that is one CJK run of at most ``FUZZY_WINDOW_CHARS`` characters has no
window shorter than itself, so its MATCH expression carries the whole phrase and
nothing else: ``怎么复习`` missed every chunk that merely said ``复习``, while the
two-character ``复习`` found them (#768). Such a query falls back to the substring
path the way a query below ``MIN_MATCH_CHARS`` already does, and that path scans
the run plus its two-character windows — FTS5's trigram tokenizer indexes nothing
below three characters, so a shorter term can only be scanned literally.
"""

MAX_FUZZY_TERMS = 64
"""How many substring windows one query may carry.

A long question yields one window per character; the cap keeps the MATCH
expression bounded while the exact phrase still covers the whole query.
"""

_CJK_RANGES = (
    (0x3040, 0x30FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xAC00, 0xD7AF),
    (0xF900, 0xFAFF),
)


def _is_cjk(character: str) -> bool:
    codepoint = ord(character)
    return any(low <= codepoint <= high for low, high in _CJK_RANGES)


def _cjk_runs(text: str) -> list[str]:
    """The maximal runs of CJK characters in ``text``, in order."""
    runs: list[str] = []
    start: int | None = None
    for index, character in enumerate(text):
        if _is_cjk(character):
            if start is None:
                start = index
        elif start is not None:
            runs.append(text[start:index])
            start = None
    if start is not None:
        runs.append(text[start:])
    return runs


def _quote(term: str) -> str:
    """One FTS5 phrase, with the embedded-quote escape FTS5 requires."""
    return '"' + term.replace('"', '""') + '"'


def _like_pattern(text: str) -> str:
    """A ``LIKE`` pattern that matches ``text`` literally."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


_FTS_SQL = """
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
      AND (? IS NULL OR fts.document_id = ?)
    ORDER BY score ASC
    LIMIT ?;
"""

_SUBSTRING_SQL_TEMPLATE = """
    SELECT
        c.id AS chunk_id,
        c.document_id,
        c.page_start,
        c.page_end,
        c.section,
        c.content,
        0.0 AS score
    FROM chunks AS c
    WHERE ({conditions})
      AND (? IS NULL OR c.document_id = ?)
    ORDER BY c.page_start ASC, c.id ASC
    LIMIT ?;
"""


_ONE_LIKE = "c.content LIKE ? ESCAPE '\\'"


def _substring_sql(pattern_count: int) -> str:
    """``_SUBSTRING_SQL_TEMPLATE`` with one ``LIKE`` per pattern, ORed."""
    conditions = "\n         OR ".join([_ONE_LIKE] * pattern_count)
    return _SUBSTRING_SQL_TEMPLATE.format(conditions=conditions)


def _short_cjk_run(text: str) -> str | None:
    """The single CJK run ``text`` consists of, when it cannot be windowed.

    ``range(len(run) - FUZZY_WINDOW_CHARS + 1)`` is empty for a three-character
    run and yields the run itself for a four-character one, so such a query
    produces no fuzzy term and the window filter leaves the phrase alone.
    """
    if len(text) > FUZZY_WINDOW_CHARS:
        return None
    runs = _cjk_runs(text)
    return text if runs == [text] else None


def _substring_patterns(text: str) -> list[str] | None:
    """The ``LIKE`` patterns that answer ``text``, or ``None`` when FTS5 can.

    The first pattern is the text itself, so a chunk holding the whole query is
    still found; the rest are the two-character windows of a short CJK run (see
    ``FUZZY_LIKE_CHARS``). Windows shorter than two characters are single
    characters, which match nearly everything.
    """
    if len(text) < MIN_MATCH_CHARS:
        return [_like_pattern(text)]
    run = _short_cjk_run(text)
    if run is None:
        return None
    windows = [
        run[start:start + FUZZY_LIKE_CHARS]
        for start in range(len(run) - FUZZY_LIKE_CHARS + 1)
    ]
    return [_like_pattern(term) for term in dict.fromkeys([run, *windows])]


def _build_match_query(query: str) -> str | None:
    """Turn a user query into an FTS5 MATCH expression, or ``None`` when empty.

    The expression is the exact phrase of the whole query, plus every
    ``FUZZY_WINDOW_CHARS``-long window of its CJK runs. The exact phrase keeps a
    hit that reproduces the query ranked first, because such a chunk matches the
    phrase and every window at once; the windows are what let ``数据库隔离级别有多少种``
    reach a chunk that only contains ``事务隔离级别分为四种``. English keeps the phrase
    alone: its words are already separate tokens, and windowing them would trade
    precision for recall nobody asked for.
    """
    text = query.strip()
    if not text:
        return None

    windows: list[str] = []
    for run in _cjk_runs(text):
        windows.extend(
            run[start:start + FUZZY_WINDOW_CHARS]
            for start in range(len(run) - FUZZY_WINDOW_CHARS + 1)
        )
    distinct = [window for window in dict.fromkeys(windows) if window != text]

    terms = [_quote(text), *map(_quote, distinct[:MAX_FUZZY_TERMS])]
    return " OR ".join(terms)


def search_chunks(
    query: str,
    *,
    db_path: Path | str,
    document_id: str | None = None,
    top_k: int = 5,
) -> list[ChunkSearchResult]:
    """在 chunks_fts 中检索与 query 相关的 chunk 片段。

    使用 bm25(chunks_fts) 评分，分数越小越相关。查询被拆成「整句短语 + CJK 四字
    窗口」的 OR 表达式：整句短语保证复现原句的 chunk 排在最前，四字窗口让一个词能在
    连续汉字串里命中，也让一句自然语言问题不必原样出现。

    chunks_fts 用 FTS5 的 trigram 分词器（m0759），三个字符以下它索引不到任何东西，
    所以短查询（「复习」「AI」这类最常见的词）走 `content LIKE` 全表扫描，与
    `note_service.search_notes` 的 `mode` 分流同一个约定。三个或四个汉字的查询没有
    比自己更短的四字窗口可退化，也走这条路（见 `FUZZY_LIKE_CHARS`）。扫描路径没有 bm25，
    每一行的 score 固定为 0.0，顺序按页码与 chunk id 稳定给出。
    """
    text = (query or "").strip()
    if not text:
        return []

    if top_k <= 0:
        return []

    if top_k > MAX_TOP_K:
        top_k = MAX_TOP_K

    resolved_db_path = Path(db_path)
    if not resolved_db_path.exists():
        return []

    patterns = _substring_patterns(text)
    if patterns is not None:
        sql = _substring_sql(len(patterns))
        params: tuple[object, ...] = (
            *patterns, document_id, document_id, top_k
        )
    else:
        fts_query = _build_match_query(text)
        sql = _FTS_SQL
        params = (fts_query, document_id, document_id, top_k)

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
