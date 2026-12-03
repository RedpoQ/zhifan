"""基于规则法的最小 LearningUnit 生成服务。

从 chunks 聚合生成 learning_units，不依赖 LLM。

除生成与落盘外，本模块还拥有「章节在工作台里怎么出现」的两个最小写入口
（产品需求：章节软隐藏 / 相邻章节合并）：

* :func:`hide_learning_unit` 只把 ``status`` 改成 ``hidden``。行、``source_refs``、
  关联题目与笔记一律不动，所以隐藏可追溯、可回读（``include_hidden=True``）；
* :func:`merge_learning_units` 把 ``source`` 章节合并进同文档的**上一相邻**章节：
  原子合并 ``source_refs`` / 摘要 / 要点，然后把 source 标为 ``merged``（同样留在表里）。
  只要 source 已经绑定了任何学习工作数据（题目、作答、弱点、复习任务、目标绑定、
  复习会话、学习线程、FSRS 卡片），合并就被拒绝——那些数据的归属不由本模块决定，
  不能在这里被悄悄改嫁。

两个写入口都用 ``BEGIN IMMEDIATE`` 把「校验 → 写入」放在同一事务里，异常回滚。

读侧只有一件事需要外部答案：章节「今天要复习什么」。到期投影由
``app.services.study_thread_due_review``（``due_review_batch``）提供，所以本模块
（:func:`due_reviews_for_units`）只做一次批量代理，投影里恒带
``dueReviewCount`` / ``dueItems`` / ``nextDueAt`` 三个字段（无卡时 ``0/[]/None``）。
列表读、合并响应共用这一份批量投影：合并响应在**同一写事务内**读目标章节的
排期，避免响应描述与已提交状态错序。生成响应不读排期，仍带默认值，
使列表、生成、合并三个响应用同一形状。
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence


from app.models.learning_unit_status import HIDDEN_UNIT_STATUSES, UNIT_STATUS_HIDDEN, UNIT_STATUS_MERGED
from app.services.study_thread_due_review import due_review_batch
from app.storage import (
    # Aliased: save_learning_units takes a parameter named `connection`, which
    # would shadow the manager and make the `with` expression call None.
    connection as storage_connection,
    get_learning_unit,
    insert_learning_unit,
    list_chunks,
)
from app.storage.history import SupersededScopeError, require_current_unit
from app.storage.repositories import list_current_learning_units

#: ``status`` values this module owns. A unit is listed in the navigation tree only
#: while it is ``active``; ``hidden`` and ``merged`` rows stay in the table (and stay
#: readable with ``include_hidden=True``) so the chapter, its source refs and its
#: questions remain traceable.
UNIT_STATUS_ACTIVE = "active"

MAX_ID_LENGTH = 200
#: The due-review shape every chapter carries, whether or not it has cards. The
#: defaults are the honest "nothing due": ``0`` cards, an empty list, and no next
#: date (never a fabricated timestamp).
EMPTY_DUE_REVIEWS: Mapping[str, Any] = {
    "dueReviewCount": 0,
    "dueItems": [],
    "nextDueAt": None,
}
#: Merged text bounds. A merge keeps the target's title and concatenates the two
#: bodies; the bounds are stated so a merge cannot silently create an unbounded
#: summary the UI cannot render.
MAX_MERGED_SUMMARY_CHARS = 600
MAX_MERGED_KEY_POINTS = 6
MAX_MERGED_DIFFICULTIES = 4
MERGE_SUMMARY_SEPARATOR = "\n\n（并入上一章节：{title}）\n"
MERGE_TRUNCATION_MARK = "…（合并后摘要已截断）"


class LearningUnitError(ValueError):
    """Domain error carrying a frozen contract code and an HTTP status."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 422,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.status = status
        self.details = dict(details or {})
        super().__init__(message)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _require_id(value: object, what: str = "learning unit") -> str:
    text = str(value or "").strip()
    if not text or len(text) > MAX_ID_LENGTH:
        raise LearningUnitError(
            "INVALID_LEARNING_UNIT_INPUT", f"{what} 标识不合法。", 422
        )
    return text


@contextmanager
def writable_connection(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    try:
        with storage_connection(Path(db_path)) as conn:
            yield conn
    except LearningUnitError:
        raise
    except SupersededScopeError as exc:
        raise LearningUnitError(
            "SUPERSEDED_SCOPE",
            "资料已重新解析，旧学习章节不能继续修改，请返回当前资料。",
            409,
        ) from exc
    except sqlite3.Error as exc:
        raise LearningUnitError(
            "STORAGE_UNAVAILABLE", "学习章节暂时不可用（数据库不可写）。", 503
        ) from exc


@dataclass(slots=True)
class SourceRef:
    page: int
    excerpt: str
    chunkId: str


@dataclass(slots=True)
class GeneratedLearningUnit:
    id: str
    title: str
    summary: str
    key_points: list[str]
    difficulties: list[str]
    source_refs: list[SourceRef]
    content_revision_id: str | None = None


_TITLE_FRAGMENT_BLACKLIST = {
    "是什么",
    "是什么？",
    "是什么?",
    "怎么办",
    "怎么办？",
    "怎么办?",
    "有哪些",
    "有哪些？",
    "有哪些?",
    "为什么",
    "为什么？",
    "为什么?",
}

# Pure numbers, function/constant names, or very short code identifiers.
_IDENTIFIER_RE = re.compile(
    r"^[A-Z][A-Z0-9_]+$"       # CHAIN_APPROX_SIMPLE, API_KEY
    r"|^[a-z_][a-zA-Z0-9_]+$"  # angle(), cv2.imread
    r"|^\d+(\.\d+)*$"          # 3, 1.2.3
)


#: ``_Sections.label`` appends ``（2）`` to a repeated identical heading path.
_SECTION_OCCURRENCE_RE = re.compile(r"（\d+）$")


def _section_leaf(section: str) -> str:
    """The heading text of the section itself (last path segment)."""
    leaf = section.rsplit(" / ", 1)[-1].strip()
    return _SECTION_OCCURRENCE_RE.sub("", leaf).strip()


def _clean_title_text(title: str) -> str:
    """Whitespace-normalized display text; empty for blank or punctuation only.

    The two candidate paths share this step so "collapse spacing, drop pure
    punctuation" is stated once. What makes a *body* line unusable is decided by
    :func:`_sanitize_title_candidate` and only applies there.
    """
    cleaned = re.sub(r"\s+", " ", title).strip()
    return "" if not cleaned or re.fullmatch(r"[\W_]+", cleaned) else cleaned


def _extract_title(content: str, section: str = "") -> str:
    """The title candidate for a chapter: its own heading, else a body line.

    Only the section's **last** path segment names the chapter. The ancestor path
    is a locator, not a title: showing it pushed the real difference off the end of
    a truncated sidebar row, and it made a nested chapter's title a different shape
    from a top-level one. The heading itself is kept as written, so a short heading
    (``DNS``, ``A.1``) stays a title instead of being dropped as a fragment.

    Without a heading, the first non-empty body line is only a *candidate* - it may
    be a stray sentence, a question tail or an identifier - so it must pass
    :func:`_sanitize_title_candidate`.
    """
    heading = _clean_title_text(_section_leaf(section))
    if heading:
        return heading

    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if not lines:
        return ""

    # Skip section markers that might have leaked through.
    first_line = lines[0]
    if first_line.startswith("[H"):
        for line in lines[1:]:
            if not line.startswith("[H"):
                first_line = line
                break

    for sep in ["。", "：", ":", "；", "，", ","]:
        idx = first_line.find(sep)
        if 0 < idx < 60:
            return _sanitize_title_candidate(first_line[:idx].strip())

    # 如果第一行太长，截断
    if len(first_line) > 60:
        return _sanitize_title_candidate(first_line[:57].strip() + "...")
    return _sanitize_title_candidate(first_line)


def _sanitize_title_candidate(title: str) -> str:
    """清洗正文候选标题，过滤残片、疑问尾巴、纯数字和代码标识符。

    These rules describe a *body* line that is not a name, so they are not applied
    to a heading: :func:`_extract_title` returns heading text as written.
    """
    cleaned = _clean_title_text(title)
    if not cleaned:
        return ""

    if "？" in cleaned or "?" in cleaned:
        return ""

    if cleaned in _TITLE_FRAGMENT_BLACKLIST:
        return ""

    if len(cleaned) <= 4:
        return ""

    if cleaned[0] in {"么", "吗", "呢", "呀", "啊"}:
        return ""

    # Reject pure numbers (e.g. "3", "1.2") and code identifiers
    # (e.g. "CHAIN_APPROX_SIMPLE", "cv2.imread").
    if _IDENTIFIER_RE.match(cleaned):
        return ""

    return cleaned


#: Shown only when neither the section heading nor the chunk text yields a usable
#: title. A neutral word beats an ordinal: "学习单元 07" tells the reader nothing.
FALLBACK_UNIT_TITLE = "未命名小节"


def _format_learning_unit_title(raw_title: str, *, occurrence: int = 1) -> str:
    """The single owner of a chapter's display title.

    The title is heading text only: no ``学习单元 NN ·`` ordinal prefix and no
    source locator such as ``[markdown:8]`` - both pushed the real difference off
    the end of a truncated sidebar row. ``occurrence`` is secondary information,
    used only when one document would otherwise show the same title twice (a long
    section split across chapters, or two headings with identical text).

    *raw_title* is a candidate that :func:`_extract_title` already validated; this
    function owns the display shape (fallback word, occurrence marker), not the
    judgement about which body lines are usable titles.
    """
    title = _clean_title_text(raw_title) or FALLBACK_UNIT_TITLE
    if occurrence > 1:
        return f"{title}（{occurrence}）"
    return title


def _extract_summary(content: str, max_len: int = 200) -> str:
    """从 chunk 内容提取摘要：取前 max_len 字符。"""
    text = content.replace("\n", " ").strip()
    if len(text) <= max_len:
        return text
    # 尝试在句号处截断
    cut = text[:max_len]
    for sep in ["。", "；", ".", ";"]:
        idx = cut.rfind(sep)
        if idx > max_len // 2:
            return cut[: idx + 1].strip()
    return cut.strip() + "..."


def _extract_key_points(content: str, max_points: int = 3) -> list[str]:
    """从 chunk 内容提取核心要点：取较长的句子。"""
    # A dot inside an identifier is not a sentence boundary.
    sentences = re.split(r"[。；;\n]+|\.(?=\s|$)", content)
    sentences = [s.strip() for s in sentences if len(s.strip()) > 15]

    # 按长度排序，取较长的作为要点（更有信息量）
    scored = [(s, len(s)) for s in sentences]
    scored.sort(key=lambda x: x[1], reverse=True)

    points = []
    for sent, _ in scored[:max_points]:
        # Retain the selected sentence, including trailing applicability conditions.
        points.append(sent)

    return points if points else ["暂无核心要点"]


def _extract_difficulties(content: str, max_items: int = 2) -> list[str]:
    """启发式提取难点：包含技术术语或较长解释的句子。"""
    difficulty_markers = [
        "区别", "不同", "注意", "容易", "误解", "难点", "复杂",
        "特殊", "例外", "但是", "然而", "并非", "不一定",
    ]
    sentences = re.split(r"[。；;\n]+|\.(?=\s|$)", content)
    sentences = [s.strip() for s in sentences if len(s.strip()) > 10]

    candidates = []
    for sent in sentences:
        score = sum(1 for m in difficulty_markers if m in sent)
        if score > 0:
            candidates.append((sent, score))

    if not candidates:
        # 没有找到标记句子，取中间的句子作为"可能的难点"
        mid = len(sentences) // 2
        if mid < len(sentences):
            s = sentences[mid]
            return [s]
        return []

    candidates.sort(key=lambda x: x[1], reverse=True)
    result = []
    for sent, _ in candidates[:max_items]:
        result.append(sent)

    return result


def _build_source_refs(chunk_group: list[dict]) -> list[SourceRef]:
    """从 chunk 组构建原文引用。"""
    refs = []
    # A logical DOCX/Markdown page can contain many distinct source chunks.
    seen_chunks: set[str] = set()

    for chunk in chunk_group:
        page = chunk["page_start"]
        if chunk["id"] in seen_chunks:
            continue
        seen_chunks.add(chunk["id"])

        content = chunk["content"]
        excerpt = content[:150].replace("\n", " ").strip()
        if len(content) > 150:
            excerpt += "..."

        refs.append(SourceRef(page=page, excerpt=excerpt, chunkId=chunk["id"]))

    return refs


def _auto_chunks_per_unit(chunk_count: int) -> int:
    """根据 chunk 数量自动计算聚合因子。

    策略：
    - chunk_count <= 20: 每个 chunk 生成一个学习单元（chunks_per_unit=1）
    - chunk_count > 20: 将学习单元数量控制在 ~20 个（chunks_per_unit=ceil(chunk_count/20)）

    目标：学习单元数量在 1-20 个之间，避免长文档被过度聚合。
    """
    if chunk_count <= 20:
        return 1
    # 向上取整，确保不超过 20 个学习单元
    return -(-chunk_count // 20)  # ceil division without math import


#: Body-length bounds for a chapter. A chapter under ``MIN`` shows two lines and
#: cannot carry a question, so a run of adjacent small sibling sections merges into
#: one chapter whose body stays within ``MIN``..``MAX``; a merged body never grows
#: past ``MAX``. Both bounds measure body text only (the heading line is not body).
MIN_UNIT_BODY_CHARS = 200
MAX_UNIT_BODY_CHARS = 1200

def _section_parent(section: str) -> str:
    """The parent heading path, or ``""`` for a top-level section.

    Merging is only defined between siblings, so a section without a parent path
    has no merge partner.
    """
    parent, separator, _leaf = section.rpartition(" / ")
    return parent.strip() if separator else ""


def _chunk_body_chars(chunk: dict) -> int:
    """Characters of a chunk that are its body, not its own heading line.

    The chunker keeps the heading block inside the section's chunk, so a chunk's
    ``content`` starts with the heading text. Length thresholds are about reading
    material, so that first line is not counted.
    """
    content = chunk["content"]
    section = (chunk.get("section") or "").strip()
    if section:
        first_line, separator, rest = content.partition("\n")
        if separator and first_line.strip() == _section_leaf(section):
            return len(rest)
    return len(content)


def _group_body_chars(group: list[dict]) -> int:
    return sum(_chunk_body_chars(chunk) for chunk in group)


def _merge_adjacent_small_groups(groups: list[list[dict]]) -> list[list[dict]]:
    """Merge adjacent small sibling sections into one chapter.

    The problem this solves: a note split into ``一句话定义`` / ``它解决什么问题`` /
    ``核心概念`` produced one chapter per subsection, each two lines long and too
    small to carry a question.

    Rules (product decision on issue #171):

    * only **siblings** merge - both sections must share the same parent path, so a
      merge never relabels text under a heading it does not sit under;
    * only **small** bodies are merged (``< MIN_UNIT_BODY_CHARS``): a chapter that
      is already big enough never absorbs a neighbour;
    * a run of adjacent small siblings merges into one chapter whose body stays
      within the target range ``MIN_UNIT_BODY_CHARS``..``MAX_UNIT_BODY_CHARS``; the
      next sibling that would push it past the upper bound starts a new chapter;
    * a group that continues its predecessor's section (an oversized section split
      into several chunks) is not a merge start: its title belongs to the section
      above it, not to the text it would absorb.

    A small section with no small sibling is left alone; content is never dropped.
    """
    merged: list[list[dict]] = []
    index = 0
    while index < len(groups):
        group = groups[index]
        starts_section = index == 0 or (
            (groups[index - 1][0].get("section") or "")
            != (group[0].get("section") or "")
        )
        body_chars = _group_body_chars(group)
        if starts_section and body_chars < MIN_UNIT_BODY_CHARS:
            while index + 1 < len(groups):
                following = groups[index + 1]
                section = (group[0].get("section") or "").strip()
                next_section = (following[0].get("section") or "").strip()
                parent = _section_parent(section)
                next_body_chars = _group_body_chars(following)
                if (
                    not parent
                    or _section_parent(next_section) != parent
                    # A continuation chunk of the same section is not a sibling.
                    or next_section == section
                    or next_body_chars >= MIN_UNIT_BODY_CHARS
                    or body_chars + next_body_chars > MAX_UNIT_BODY_CHARS
                ):
                    break
                group = [*group, *following]
                body_chars += next_body_chars
                index += 1
        merged.append(group)
        index += 1
    return merged


def build_learning_units(
    document_id: str,
    runs: Sequence[tuple[int, Sequence[Mapping[str, Any]]]],
    *,
    content_revision_id: str | None = None,
    existing_titles: Sequence[str] = (),
) -> list[GeneratedLearningUnit]:
    """Chapters whose wording and identity come from exactly their own chunks.

    The caller owns *which* chunks form one chapter (the declared range and the
    organization boundary live in :mod:`app.services.teaching_organization`); this
    function owns the wording derived from them. ``runs`` pairs a chunk run with
    ``ordinal``, the document position of its first chunk, so identity follows the
    anchor instead of place in a generation pass - otherwise a later partial request
    re-derives an ID an earlier one already wrote. ``existing_titles`` seeds the
    display-title count for "one document, one title per chapter".
    """

    occurrences: dict[str, int] = {}
    for title in existing_titles:
        base = _SECTION_OCCURRENCE_RE.sub("", str(title)).strip()
        occurrences[base] = occurrences.get(base, 0) + 1
    units: list[GeneratedLearningUnit] = []
    for ordinal, run in runs:
        group = [dict(chunk) for chunk in run]
        content = "\n\n".join(str(chunk.get("content") or "") for chunk in group)
        section = str(group[0].get("section") or "").strip()
        candidate = _extract_title(str(group[0].get("content") or ""), section)
        # Count the title the reader sees, not the candidate text.
        base = _format_learning_unit_title(candidate)
        occurrence = occurrences.get(base, 0) + 1
        occurrences[base] = occurrence
        units.append(
            GeneratedLearningUnit(
                id=f"{document_id}-{content_revision_id}-lu-{ordinal:04d}",
                title=_format_learning_unit_title(candidate, occurrence=occurrence),
                summary=_extract_summary(content),
                key_points=_extract_key_points(content),
                difficulties=_extract_difficulties(content),
                source_refs=_build_source_refs(group),
                content_revision_id=content_revision_id,
            )
        )
    return units


def _generate_learning_units_from_chunks(
    document_id: str,
    chunk_rows: list[sqlite3.Row],
    *,
    chunks_per_unit: int | None = None,
    content_revision_id: str | None = None,
) -> list[GeneratedLearningUnit]:
    if not chunk_rows:
        return []

    # The rows already carry every field a chapter is derived from.
    chunks = [dict(row) for row in chunk_rows]

    # 确定聚合因子
    if chunks_per_unit is None:
        chunks_per_unit = _auto_chunks_per_unit(len(chunks))

    if chunks_per_unit <= 0:
        raise ValueError("chunks_per_unit 必须大于 0")

    # Selectively reuse N1–N3's section gate, not its text normalization.
    groups: list[list[dict]] = []
    for chunk in chunks:
        if (not groups or len(groups[-1]) >= chunks_per_unit
                or (groups[-1][-1]["section"] or "") != (chunk["section"] or "")):
            groups.append([])
        groups[-1].append(chunk)

    # Then merge adjacent small siblings: a section boundary is where a chapter
    # may end, not where it must end.
    groups = _merge_adjacent_small_groups(groups)

    # Identity is the leading chunk's document position, not this pass's ordinal,
    # so a later partial request cannot re-derive an ID an earlier one wrote.
    positions = {chunk["id"]: index for index, chunk in enumerate(chunks)}
    runs = [(positions[group[0]["id"]] + 1, group) for group in groups]
    return build_learning_units(
        document_id, runs, content_revision_id=content_revision_id
    )


def generate_learning_units_for_connection(
    document_id: str,
    connection: sqlite3.Connection,
    *,
    chunks_per_unit: int | None = None,
    content_revision_id: str | None = None,
) -> list[GeneratedLearningUnit]:
    """在 caller-owned SQLite connection 上生成 learning units。

    该函数只读取已经在 connection 中可见的 chunks，不打开新连接，也不
    提交事务，供需要把生成结果与其他数据库变更放在同一短事务中的流程使用。
    """
    if not connection.in_transaction:
        connection.execute("BEGIN;")
    doc = connection.execute("SELECT current_content_revision_id FROM documents WHERE id = ?", (document_id,)).fetchone()
    revision = content_revision_id or (doc[0] if doc else None)
    return _generate_learning_units_from_chunks(
        document_id,
        list_chunks(connection, document_id),
        chunks_per_unit=chunks_per_unit,
        content_revision_id=revision,
    )


def generate_learning_units_for_document(
    document_id: str,
    *,
    db_path: Path | str,
    chunks_per_unit: int | None = None,
) -> list[GeneratedLearningUnit]:
    """为指定文档生成 learning units。

    规则法：按 chunk 顺序每 chunks_per_unit 个 chunk 聚合为一个学习单元。

    当 chunks_per_unit 为 None 时，使用自动策略：
    - chunk_count <= 20 → chunks_per_unit = 1
    - chunk_count > 20 → chunks_per_unit = ceil(chunk_count / 20)
    """
    resolved_db_path = Path(db_path)

    with storage_connection(resolved_db_path) as conn:
        return generate_learning_units_for_connection(
            document_id,
            conn,
            chunks_per_unit=chunks_per_unit,
        )


def _save_learning_units_to_connection(
    document_id: str,
    units: list[GeneratedLearningUnit],
    connection: sqlite3.Connection,
    expected_current_revision: str | None = None,
) -> None:
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    for unit in units:
        insert_learning_unit(
            connection,
            id=unit.id,
            document_id=document_id,
            title=unit.title,
            summary=unit.summary,
            key_points_json=json.dumps(unit.key_points, ensure_ascii=False),
            difficulties_json=json.dumps(unit.difficulties, ensure_ascii=False),
            source_refs_json=json.dumps(
                [{"page": r.page, "excerpt": r.excerpt, "chunkId": r.chunkId} for r in unit.source_refs],
                ensure_ascii=False,
            ),
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
            content_revision_id=unit.content_revision_id,
            expected_current_revision=expected_current_revision,
        )


def save_learning_units(
    document_id: str,
    units: list[GeneratedLearningUnit],
    *,
    db_path: Path | str | None = None,
    connection: sqlite3.Connection | None = None,
    expected_current_revision: str | None = None,
) -> None:
    """将生成的 learning units 写入数据库。

    When ``connection`` is supplied, the caller owns the transaction and this
    function only performs inserts.  The existing ``db_path`` mode retains its
    standalone transaction behavior for other callers.
    """
    if connection is not None:
        _save_learning_units_to_connection(document_id, units, connection, expected_current_revision)
        return

    if db_path is None:
        raise ValueError("db_path or connection is required")

    resolved_db_path = Path(db_path)

    with storage_connection(resolved_db_path) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            _save_learning_units_to_connection(document_id, units, conn)
            conn.commit()
        except Exception:
            conn.rollback()
            raise


# ---------------------------------------------------------------------------
# Chapter visibility: soft hide and adjacent merge
# ---------------------------------------------------------------------------


def project_learning_units(
    rows: list[sqlite3.Row],
    *,
    document_id: str,
    include_hidden: bool = False,
    due_reviews: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """The navigation tree of one document, projected from already-read rows.

    Pure: the caller keeps its own read (the legacy GET entry stays frozen), this
    function owns only the product rule "which chapters the tree shows". Hidden
    and merged chapters are excluded by default - that is what "hidden" means for
    navigation - and stay listable with ``include_hidden=True`` so the data
    remains traceable. The excluded count is always reported, so "this document
    has 3 chapters" cannot quietly become "the other 2 were deleted".

    ``due_reviews`` is the batched projection from :func:`due_reviews_for_units`
    (keyed by unit id). When it is absent - the generate response - every chapter
    still carries ``0/[]/None``, so one ``LearningUnitItem`` shape serves all
    three endpoints.
    """

    identifier = _require_id(document_id, "documentId")
    units = [_unit_projection(row) for row in rows]
    if due_reviews:
        for unit in units:
            _apply_due_reviews(unit, due_reviews.get(unit["id"]))
    visible = [unit for unit in units if unit["status"] not in HIDDEN_UNIT_STATUSES]
    hidden = [unit for unit in units if unit["status"] in HIDDEN_UNIT_STATUSES]
    listed = units if include_hidden else visible
    return {
        "documentId": identifier,
        "units": listed,
        "total": len(listed),
        "visibleTotal": len(visible),
        "hiddenCount": len(hidden),
        "includeHidden": bool(include_hidden),
    }


def due_reviews_for_units(
    conn: sqlite3.Connection,
    unit_ids: Iterable[str],
    *,
    now: str | None = None,
) -> dict[str, dict[str, Any]]:
    """One batched due-review read for the chapters a list is about to show.

    The due-review service uses this connection so the projection shares the
    caller's snapshot, without opening a second connection or doing N+1 reads.
    Units without due cards come back as ``0/[]/None``.
    """

    requested = [str(unit_id) for unit_id in unit_ids if unit_id]
    if not requested:
        return {}
    return due_review_batch(conn, requested, now=now)


def _apply_due_reviews(
    unit: dict[str, Any], payload: Mapping[str, Any] | None
) -> None:
    """Overlay the owner's due-review facts on one chapter (never interprets)."""

    if payload is None:
        return
    unit["dueReviewCount"] = int(payload.get("dueReviewCount") or 0)
    unit["dueItems"] = [dict(item) for item in payload.get("dueItems") or []]
    unit["nextDueAt"] = payload.get("nextDueAt")


def visible_learning_units(rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """The chapters a reader can see, in the owner's order (``active`` only)."""

    return [
        row for row in rows if str(row["status"] or UNIT_STATUS_ACTIVE) == UNIT_STATUS_ACTIVE
    ]


def hide_learning_unit(unit_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """Soft-hide one chapter: status only, no row and no reference is removed.

    Idempotent: hiding an already hidden/merged chapter reports the current state
    with ``changed=False`` instead of writing a second time. A chapter that
    belongs to a superseded revision is refused (``SUPERSEDED_SCOPE``) - the
    current revision owns which chapters exist.
    """

    identifier = _require_id(unit_id, "unitId")
    timestamp = _now()
    with writable_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            unit = require_current_unit(conn, identifier)
            if unit is None:
                raise LearningUnitError(
                    "LEARNING_UNIT_NOT_FOUND",
                    "学习章节不存在。",
                    404,
                    details={"unitId": identifier},
                )
            document_id = str(unit["document_id"])
            status = str(unit["status"] or UNIT_STATUS_ACTIVE)
            if status in HIDDEN_UNIT_STATUSES:
                conn.commit()
                return {
                    "unitId": identifier,
                    "documentId": document_id,
                    "status": status,
                    "changed": False,
                    "hiddenAt": None,
                }
            conn.execute(
                "UPDATE learning_units SET status = ?, updated_at = ? WHERE id = ?;",
                (UNIT_STATUS_HIDDEN, timestamp, identifier),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {
        "unitId": identifier,
        "documentId": document_id,
        "status": UNIT_STATUS_HIDDEN,
        "changed": True,
        "hiddenAt": timestamp,
    }


def merge_learning_units(
    target_unit_id: str,
    source_unit_id: str,
    *,
    db_path: Path | str,
) -> dict[str, Any]:
    """Merge ``source`` into the previous adjacent chapter ``target`` (one transaction).

    Rules, all checked before any write:

    * same document, not the same chapter;
    * ``source`` is the **immediately following visible** chapter of ``target``:
      adjacency is decided on the navigation tree (hidden/merged chapters are not
      chapters the user sees), so merging across a gap the reader can see is
      refused while a hidden chapter in between does not invent one;
    * both chapters are currently visible (``active``);
    * ``source`` owns no learning work data (questions, attempts, weaknesses,
      review tasks, objective bindings, review sessions, study threads, FSRS
      cards). Those rows are owned by other modules and must not be re-parented
      here, so the merge is refused with the counts instead of silently
      orphaning them.

    The write keeps the target's title and identity, unions ``sourceRefs``, key
    points and difficulties, appends the source summary, and marks ``source`` as
    ``merged`` (a hidden status) so the row, its refs and its questions stay
    traceable. Everything commits together or not at all.
    """

    target_id = _require_id(target_unit_id, "targetUnitId")
    source_id = _require_id(source_unit_id, "sourceUnitId")
    if target_id == source_id:
        raise LearningUnitError(
            "MERGE_SAME_UNIT",
            "不能把章节合并到它自己。",
            422,
            details={"unitId": target_id},
        )
    timestamp = _now()
    with writable_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            target = require_current_unit(conn, target_id)
            source = require_current_unit(conn, source_id)
            for row, field, identifier in (
                (target, "targetUnitId", target_id),
                (source, "sourceUnitId", source_id),
            ):
                if row is None:
                    raise LearningUnitError(
                        "LEARNING_UNIT_NOT_FOUND",
                        "学习章节不存在。",
                        404,
                        details={field: identifier},
                    )
            document_id = str(target["document_id"])
            if document_id != str(source["document_id"]):
                raise LearningUnitError(
                    "MERGE_DOCUMENT_MISMATCH",
                    "只能合并同一份资料里的相邻章节。",
                    409,
                    details={
                        "targetDocumentId": document_id,
                        "sourceDocumentId": str(source["document_id"]),
                    },
                )
            for row, label in ((target, "target"), (source, "source")):
                status = str(row["status"] or UNIT_STATUS_ACTIVE)
                if status != UNIT_STATUS_ACTIVE:
                    raise LearningUnitError(
                        "LEARNING_UNIT_NOT_ACTIVE",
                        "只有可见章节可以合并。",
                        409,
                        details={f"{label}Status": status},
                    )
            order = [
                str(row["id"])
                for row in visible_learning_units(
                    list_current_learning_units(conn, document_id)
                )
            ]
            if target_id not in order or source_id not in order:
                raise LearningUnitError(
                    "MERGE_NOT_ADJACENT",
                    "只能合并当前版本里相邻的两个章节。",
                    409,
                    details={"targetUnitId": target_id, "sourceUnitId": source_id},
                )
            target_index, source_index = order.index(target_id), order.index(source_id)
            if source_index != target_index + 1:
                raise LearningUnitError(
                    "MERGE_NOT_ADJACENT",
                    "只能把章节合并到它的上一相邻章节。",
                    409,
                    details={
                        "targetUnitId": target_id,
                        "sourceUnitId": source_id,
                        "targetIndex": target_index,
                        "sourceIndex": source_index,
                    },
                )
            bound = _bound_learning_data(conn, source_id)
            if any(bound.values()):
                raise LearningUnitError(
                    "MERGE_SOURCE_HAS_LEARNING_DATA",
                    "该章节已经有学习记录，不能合并进其他章节。",
                    409,
                    details={"sourceUnitId": source_id, "boundData": bound},
                )
            merged = _merged_unit_fields(target, source)
            conn.execute(
                """
                UPDATE learning_units
                SET summary = ?, key_points_json = ?, difficulties_json = ?,
                    source_refs_json = ?, updated_at = ?
                WHERE id = ?;
                """,
                (
                    merged["summary"],
                    json.dumps(merged["keyPoints"], ensure_ascii=False),
                    json.dumps(merged["difficulties"], ensure_ascii=False),
                    json.dumps(merged["sourceRefs"], ensure_ascii=False),
                    timestamp,
                    target_id,
                ),
            )
            conn.execute(
                "UPDATE learning_units SET status = ?, updated_at = ? WHERE id = ?;",
                (UNIT_STATUS_MERGED, timestamp, source_id),
            )
            updated = get_learning_unit(conn, target_id)
            # Same batched read the chapter list uses, read inside this write
            # transaction so the response describes exactly what is committed
            # below (no second connection, no reordering window).
            target_due = due_reviews_for_units(conn, [target_id])
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    if updated is None:  # pragma: no cover - the row was just written
        raise LearningUnitError(
            "LEARNING_UNIT_NOT_FOUND",
            "学习章节不存在。",
            404,
            details={"targetUnitId": target_id},
        )
    target_projection = _unit_projection(updated)
    _apply_due_reviews(target_projection, target_due.get(target_id))
    return {
        "targetUnitId": target_id,
        "sourceUnitId": source_id,
        "documentId": document_id,
        "targetStatus": UNIT_STATUS_ACTIVE,
        "sourceStatus": UNIT_STATUS_MERGED,
        "mergedAt": timestamp,
        "mergedSourceRefs": merged["mergedSourceRefs"],
        "summaryTruncated": merged["summaryTruncated"],
        "target": target_projection,
    }


#: Tables that hold learning work bound to one chapter. A merge may not re-parent
#: them (their owners decide those transitions), so a non-empty count refuses it.
#: JSON columns are matched with ``json_extract`` on the exact field the owner
#: writes - a substring match would let one unit id "match" another one that
#: happens to contain it, and it would miss a scope whose spacing differs.
_BOUND_DATA_QUERIES: tuple[tuple[str, str, str], ...] = (
    ("questions", "questions", "SELECT COUNT(*) FROM questions WHERE learning_unit_id = ?;"),
    (
        "answerAttempts",
        "answer_attempts",
        "SELECT COUNT(*) FROM answer_attempts a JOIN questions q ON q.id = a.question_id"
        " WHERE q.learning_unit_id = ?;",
    ),
    (
        "weaknessItems",
        "weakness_items",
        "SELECT COUNT(*) FROM weakness_items WHERE learning_unit_id = ?;",
    ),
    (
        "reviewTasks",
        "review_tasks",
        "SELECT COUNT(*) FROM review_tasks WHERE learning_unit_id = ?;",
    ),
    (
        "objectiveBindings",
        "objective_learning_unit_bindings",
        "SELECT COUNT(*) FROM objective_learning_unit_bindings WHERE learning_unit_id = ?;",
    ),
    (
        "reviewSessions",
        "review_sessions",
        "SELECT COUNT(*) FROM review_sessions"
        " WHERE json_extract(scope_json, '$.unitId') = ?;",
    ),
    (
        "studyThreads",
        "study_threads",
        "SELECT COUNT(*) FROM study_threads"
        " WHERE deleted_at IS NULL"
        " AND json_extract(source_json, '$.learningUnitId') = ?;",
    ),
    (
        "fsrsCards",
        "fsrs_cards",
        "SELECT COUNT(*) FROM fsrs_cards WHERE learning_unit_id = ?;",
    ),
)


def _bound_learning_data(conn: sqlite3.Connection, unit_id: str) -> dict[str, int]:
    """Counts of learning work already bound to one chapter (read-only)."""

    counts: dict[str, int] = {}
    for name, table, query in _BOUND_DATA_QUERIES:
        if not _table_exists(conn, table):
            # A database without that table cannot hold bound work for the unit.
            counts[name] = 0
            continue
        counts[name] = int(conn.execute(query, (unit_id,)).fetchone()[0])
    return counts


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?;", (table,)
    ).fetchone()
    return row is not None


def _merged_unit_fields(
    target: sqlite3.Row, source: sqlite3.Row
) -> dict[str, Any]:
    """The surviving chapter's merged text and refs (bounded, deduplicated)."""

    target_summary = str(target["summary"] or "").strip()
    source_summary = str(source["summary"] or "").strip()
    separator = MERGE_SUMMARY_SEPARATOR.format(title=str(source["title"] or "").strip())
    if not source_summary:
        summary = target_summary
    elif not target_summary:
        summary = source_summary
    else:
        summary = f"{target_summary}{separator}{source_summary}"
    truncated = len(summary) > MAX_MERGED_SUMMARY_CHARS
    if truncated:
        summary = summary[:MAX_MERGED_SUMMARY_CHARS] + MERGE_TRUNCATION_MARK
    target_refs = _source_refs(target["source_refs_json"])
    source_refs = _source_refs(source["source_refs_json"])
    merged_refs = _unique_source_refs(target_refs + source_refs)
    return {
        "summary": summary,
        "summaryTruncated": truncated,
        "keyPoints": _unique_texts(
            _text_list(target["key_points_json"]) + _text_list(source["key_points_json"]),
            MAX_MERGED_KEY_POINTS,
        ),
        "difficulties": _unique_texts(
            _text_list(target["difficulties_json"])
            + _text_list(source["difficulties_json"]),
            MAX_MERGED_DIFFICULTIES,
        ),
        "sourceRefs": merged_refs,
        # How many refs the source contributed beyond the target's own: the caller
        # can report "3 条来源已并入" without recomputing the union.
        "mergedSourceRefs": len(merged_refs) - len(target_refs),
    }


def _unique_source_refs(refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[object, object, object]] = set()
    unique: list[dict[str, Any]] = []
    for ref in refs:
        key = (ref.get("chunkId"), ref.get("page"), ref.get("excerpt"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(ref)
    return unique


def _unique_texts(items: list[str], limit: int) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for item in items:
        text = item.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        unique.append(text)
        if len(unique) >= limit:
            break
    return unique


def _unit_projection(row: sqlite3.Row) -> dict[str, Any]:
    """One chapter as the API/UI reads it (no row object leaves this module)."""

    return {
        "id": str(row["id"]),
        "documentId": str(row["document_id"]),
        "title": str(row["title"]),
        "summary": str(row["summary"] or ""),
        "keyPoints": _text_list(row["key_points_json"]),
        "difficulties": _text_list(row["difficulties_json"]),
        "sourceRefs": _source_refs(row["source_refs_json"]),
        "status": str(row["status"] or UNIT_STATUS_ACTIVE),
        "contentRevisionId": (
            None if row["content_revision_id"] is None else str(row["content_revision_id"])
        ),
        "createdAt": str(row["created_at"]),
        "updatedAt": str(row["updated_at"]),
        # Due-review facts are filled by ``project_learning_units`` / the merge
        # owner; the defaults here are what a generate response (no due read)
        # honestly says.
        "dueReviewCount": EMPTY_DUE_REVIEWS["dueReviewCount"],
        "dueItems": [],
        "nextDueAt": EMPTY_DUE_REVIEWS["nextDueAt"],
    }


def _decode_json(raw: object) -> object:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _text_list(raw: object) -> list[str]:
    value = _decode_json(raw)
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item.strip()]


def _source_refs(raw: object) -> list[dict[str, Any]]:
    value = _decode_json(raw)
    if not isinstance(value, list):
        return []
    refs: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        page = item.get("page")
        refs.append(
            {
                "page": page if isinstance(page, int) and not isinstance(page, bool) else 0,
                "excerpt": str(item.get("excerpt") or ""),
                "chunkId": str(item.get("chunkId") or ""),
            }
        )
    return refs
