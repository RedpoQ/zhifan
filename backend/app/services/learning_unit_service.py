"""基于规则法的最小 LearningUnit 生成服务。

从 chunks 聚合生成 learning_units，不依赖 LLM。
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.storage import (
    # Aliased: save_learning_units takes a parameter named `connection`, which
    # would shadow the manager and make the `with` expression call None.
    connection as storage_connection,
    insert_learning_unit,
    list_chunks,
)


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


def _extract_title(content: str, section: str = "") -> str:
    """Extract a title, preferring the section heading if available.

    If *section* is non-empty and passes sanitization, use it directly.
    Otherwise fall back to the first line of *content*.
    """
    if section:
        sanitized = _sanitize_title_candidate(section)
        if sanitized:
            return sanitized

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
            return first_line[:idx].strip()

    # 如果第一行太长，截断
    if len(first_line) > 60:
        return first_line[:57].strip() + "..."
    return first_line


def _sanitize_title_candidate(title: str) -> str:
    """清洗标题候选，过滤残片、疑问尾巴、纯数字和代码标识符。"""
    cleaned = re.sub(r"\s+", " ", title).strip()
    if not cleaned:
        return ""

    if re.fullmatch(r"[\W_]+", cleaned):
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


def _format_learning_unit_title(group_index: int, raw_title: str) -> str:
    """格式化最终 LearningUnit 标题。"""
    prefix = f"学习单元 {group_index:02d}"
    title = _sanitize_title_candidate(raw_title)
    if not title:
        return prefix
    return f"{prefix} · {title}"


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


def _generate_learning_units_from_chunks(
    document_id: str,
    chunk_rows: list[sqlite3.Row],
    *,
    chunks_per_unit: int | None = None,
    content_revision_id: str | None = None,
) -> list[GeneratedLearningUnit]:
    if not chunk_rows:
        return []

    # 将 chunks 转为 dict 列表
    chunks = [
        {
            "id": row["id"],
            "page_start": row["page_start"],
            "page_end": row["page_end"],
            "section": row["section"],
            "content": row["content"],
            "token_count": row["token_count"],
        }
        for row in chunk_rows
    ]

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

    units: list[GeneratedLearningUnit] = []
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")

    for group_index, group in enumerate(groups, start=1):
        # 合并组内所有 chunk 内容用于提取
        combined_content = "\n\n".join(c["content"] for c in group)

        # Prefer the section from the first chunk in the group.
        section = (group[0].get("section") or "").strip()

        unit_id = f"{document_id}-{content_revision_id}-lu-{group_index:04d}"
        title = _format_learning_unit_title(group_index, _extract_title(group[0]["content"], section))
        summary = _extract_summary(combined_content)
        key_points = _extract_key_points(combined_content)
        difficulties = _extract_difficulties(combined_content)
        source_refs = _build_source_refs(group)

        units.append(
            GeneratedLearningUnit(
                id=unit_id,
                title=title,
                summary=summary,
                key_points=key_points,
                difficulties=difficulties,
                source_refs=source_refs,
                content_revision_id=content_revision_id,
            )
        )

    return units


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
