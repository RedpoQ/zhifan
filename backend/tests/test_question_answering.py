"""question_answering service 测试。

使用 monkeypatch 替换 search_chunks，不依赖真实数据库。
使用 fake LLM client，不依赖真实网络。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.llm_client import LLMClientError
from app.services.local_retrieval import ChunkSearchResult
from app.services.question_answering import (
    Citation,
    DocumentAnswer,
    ask_document_question,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _make_chunks() -> list[ChunkSearchResult]:
    """返回一组测试用 chunks。"""
    return [
        ChunkSearchResult(
            chunk_id="doc_001-chunk-0001",
            document_id="doc_001",
            page_start=1,
            page_end=1,
            section="chapter one",
            content="Machine learning is an important branch of artificial intelligence. "
                    "It uses data driven approaches to let computers learn patterns automatically.",
            score=-1.5,
        ),
        ChunkSearchResult(
            chunk_id="doc_001-chunk-0002",
            document_id="doc_001",
            page_start=2,
            page_end=2,
            section="chapter two",
            content="Deep learning uses multi layer neural networks to solve complex nonlinear problems.",
            score=-1.2,
        ),
    ]


class FakeLLMClient:
    """返回固定回答的 fake LLM client。"""

    def answer_with_context(self, *, question: str, context: str) -> str:
        return f"这是关于「{question}」的回答。"


class FailingLLMClient:
    """调用时抛出 LLMClientError 的 client。"""

    def answer_with_context(self, *, question: str, context: str) -> str:
        raise LLMClientError("模拟 LLM 调用失败。")


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------

DB_PATH = Path(":memory:")


def test_answered_when_chunks_found(monkeypatch: pytest.MonkeyPatch) -> None:
    """有检索结果时调用 fake llm，并返回 status=answered。"""
    monkeypatch.setattr(
        "app.services.question_answering.search_chunks",
        lambda *a, **kw: _make_chunks(),
    )

    result = ask_document_question(
        document_id="doc_001",
        question="什么是机器学习？",
        db_path=DB_PATH,
        llm_client=FakeLLMClient(),
    )

    assert result.status == "answered"
    assert result.document_id == "doc_001"
    assert result.question == "什么是机器学习？"
    assert "机器学习" in result.answer
    assert result.error_message is None
    assert len(result.context_chunks) == 2


def test_no_context_when_no_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    """无检索结果时返回 status=no_context，且不调用 llm。"""
    call_log: list[str] = []

    monkeypatch.setattr(
        "app.services.question_answering.search_chunks",
        lambda *a, **kw: [],
    )

    result = ask_document_question(
        document_id="doc_001",
        question="什么是量子计算？",
        db_path=DB_PATH,
        llm_client=FakeLLMClient(),
    )

    assert result.status == "no_context"
    assert result.answer == ""
    assert result.citations == []
    assert result.context_chunks == []
    assert result.error_message is not None


def test_llm_failed_when_client_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """llm_client 抛 LLMClientError 时返回 status=llm_failed。"""
    monkeypatch.setattr(
        "app.services.question_answering.search_chunks",
        lambda *a, **kw: _make_chunks(),
    )

    result = ask_document_question(
        document_id="doc_001",
        question="什么是机器学习？",
        db_path=DB_PATH,
        llm_client=FailingLLMClient(),
    )

    assert result.status == "llm_failed"
    assert result.answer == ""
    assert result.error_message == "模拟 LLM 调用失败。"
    # citations 仍然从 chunks 生成
    assert len(result.citations) == 2


def test_citations_generated_from_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    """citations 从 chunks 自动生成，包含正确的 page_number / chunk_id / quote。"""
    monkeypatch.setattr(
        "app.services.question_answering.search_chunks",
        lambda *a, **kw: _make_chunks(),
    )

    result = ask_document_question(
        document_id="doc_001",
        question="什么是机器学习？",
        db_path=DB_PATH,
        llm_client=FakeLLMClient(),
    )

    assert len(result.citations) == 2

    c0 = result.citations[0]
    assert c0.page_number == 1
    assert c0.chunk_id == "doc_001-chunk-0001"
    assert c0.quote.startswith("Machine learning")

    c1 = result.citations[1]
    assert c1.page_number == 2
    assert c1.chunk_id == "doc_001-chunk-0002"
    assert c1.quote.startswith("Deep learning")


def test_citation_quote_truncated_to_160_chars() -> None:
    """quote 取 chunk content 的前 160 个字符。"""
    long_content = "A" * 300
    chunk = ChunkSearchResult(
        chunk_id="c1",
        document_id="d1",
        page_start=1,
        page_end=1,
        section=None,
        content=long_content,
        score=-1.0,
    )

    from app.services.question_answering import _build_citations

    citations = _build_citations([chunk])
    assert len(citations) == 1
    assert len(citations[0].quote) == 160
    assert citations[0].quote == "A" * 160


def test_top_k_passed_to_search_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    """top_k 参数正确传递给 search_chunks。"""
    received_kwargs: dict = {}

    def fake_search(query: str, **kwargs) -> list[ChunkSearchResult]:
        received_kwargs.update(kwargs)
        return _make_chunks()

    monkeypatch.setattr(
        "app.services.question_answering.search_chunks",
        fake_search,
    )

    ask_document_question(
        document_id="doc_001",
        question="什么是机器学习？",
        db_path=DB_PATH,
        top_k=3,
        llm_client=FakeLLMClient(),
    )

    assert received_kwargs.get("top_k") == 3
    assert received_kwargs.get("document_id") == "doc_001"


def test_empty_question_returns_no_context() -> None:
    """空 question 返回 status=no_context，不调用 search_chunks。"""
    result = ask_document_question(
        document_id="doc_001",
        question="",
        db_path=DB_PATH,
    )

    assert result.status == "no_context"
    assert result.error_message == "问题不能为空。"


def test_whitespace_only_question_returns_no_context() -> None:
    """纯空白 question 返回 status=no_context。"""
    result = ask_document_question(
        document_id="doc_001",
        question="   ",
        db_path=DB_PATH,
    )

    assert result.status == "no_context"
    assert result.error_message == "问题不能为空。"
