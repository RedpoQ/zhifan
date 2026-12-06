"""资料内问答 service 的最小可测试版本。

内部流程：
1. 校验 question 非空
2. 调用 search_chunks 获取相关 chunks
3. 无结果 → status=no_context，不调用 LLM
4. 有结果 → 拼装 context，调用 llm_client.answer_with_context()
5. LLM 成功 → status=answered
6. LLM 失败 → status=llm_failed

citations 由 service 根据检索 chunks 自动生成，不依赖模型生成。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.services import model_budget
from app.services.llm_client import LLMClient, LLMClientError, NotConfiguredLLMClient
from app.services.local_retrieval import ChunkSearchResult, search_chunks


@dataclass(frozen=True, slots=True)
class Citation:
    """单条原文出处引用。"""

    page_number: int
    chunk_id: str
    quote: str


@dataclass(frozen=True, slots=True)
class DocumentAnswer:
    """资料内问答返回结构。"""

    document_id: str
    question: str
    answer: str
    citations: list[Citation]
    context_chunks: list[ChunkSearchResult]
    status: str  # "answered" | "no_context" | "llm_failed"
    error_message: str | None = None


def _build_context(chunks: list[ChunkSearchResult]) -> str:
    """把检索到的 chunks 拼为 LLM context 文本。"""
    parts: list[str] = []
    for chunk in chunks:
        header = f"[chunk_id: {chunk.chunk_id} | page: {chunk.page_start}]"
        parts.append(f"{header}\n{chunk.content}")
    return "\n\n".join(parts)


def _build_citations(chunks: list[ChunkSearchResult]) -> list[Citation]:
    """根据检索 chunks 自动生成 citations。"""
    return [
        Citation(
            page_number=chunk.page_start,
            chunk_id=chunk.chunk_id,
            quote=chunk.content[:160],
        )
        for chunk in chunks
    ]


def ask_document_question(
    *,
    document_id: str,
    question: str,
    db_path: Path | str,
    top_k: int = 5,
    llm_client: LLMClient | None = None,
) -> DocumentAnswer:
    """资料内问答入口。

    Args:
        document_id: 目标文档 ID。
        question: 用户问题。
        db_path: SQLite 数据库路径。
        top_k: 检索返回的最大 chunk 数。
        llm_client: LLM 客户端实例，None 时使用 NotConfiguredLLMClient。

    Returns:
        DocumentAnswer 结构化结果。
    """
    # 校验 question 非空
    if not question or not question.strip():
        return DocumentAnswer(
            document_id=document_id,
            question=question,
            answer="",
            citations=[],
            context_chunks=[],
            status="no_context",
            error_message="问题不能为空。",
        )

    # 调用 search_chunks
    chunks = search_chunks(
        question,
        db_path=db_path,
        document_id=document_id,
        top_k=top_k,
    )

    # 无结果 → no_context
    if not chunks:
        return DocumentAnswer(
            document_id=document_id,
            question=question,
            answer="",
            citations=[],
            context_chunks=[],
            status="no_context",
            error_message="未找到与问题相关的原文内容。",
        )

    # 有结果 → 拼装 context，调用 LLM
    context = _build_context(chunks)
    citations = _build_citations(chunks)

    client = llm_client if llm_client is not None else NotConfiguredLLMClient()

    try:
        answer = client.answer_with_context(
            question=question, context=context, budget=model_budget.DOCUMENT_ANSWER
        )
    except LLMClientError as exc:
        return DocumentAnswer(
            document_id=document_id,
            question=question,
            answer="",
            citations=citations,
            context_chunks=chunks,
            status="llm_failed",
            error_message=str(exc),
        )

    return DocumentAnswer(
        document_id=document_id,
        question=question,
        answer=answer,
        citations=citations,
        context_chunks=chunks,
        status="answered",
        error_message=None,
    )
