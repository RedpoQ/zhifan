"""QuestionLLMService mock-first tests.

No real DeepSeek call.
No API key dependency.
Service-level only: no DB writes, no API contract changes.
"""

from __future__ import annotations

import json

import pytest

from app.services.llm_client import (
    LLMClientError,
    LLMRequestError,
    LLMResponseError,
    NotConfiguredLLMClient,
)
from app.services.question_llm_service import (
    LLMContextChunk,
    generate_question_candidates_with_llm,
)


def _make_chunks() -> list[LLMContextChunk]:
    return [
        LLMContextChunk(
            chunk_id="doc_001-chunk-0001",
            page=1,
            content="机器学习通过数据学习模式，并据此完成预测与分类。",
        ),
        LLMContextChunk(
            chunk_id="doc_001-chunk-0002",
            page=2,
            content="监督学习依赖带标签数据，常见任务包括分类和回归。",
        ),
    ]


def _make_source_refs() -> list[dict]:
    return [
        {
            "page": 1,
            "excerpt": "机器学习通过数据学习模式，并据此完成预测与分类。",
            "chunkId": "doc_001-chunk-0001",
        }
    ]


class FakeLLMClient:
    def __init__(self, content: str) -> None:
        self._content = content
        self.calls: list[tuple[str, str]] = []

    def answer_with_context(self, *, question: str, context: str) -> str:
        self.calls.append((question, context))
        return self._content


class EmptyLLMClient:
    def answer_with_context(self, *, question: str, context: str) -> str:
        return "   "


class RequestErrorClient:
    def answer_with_context(self, *, question: str, context: str) -> str:
        raise LLMRequestError("模拟 LLM 请求失败。")


class ResponseErrorClient:
    def answer_with_context(self, *, question: str, context: str) -> str:
        raise LLMResponseError("模拟 LLM 响应失败。")


class GenericFailingClient:
    def answer_with_context(self, *, question: str, context: str) -> str:
        raise LLMClientError("模拟 LLM 调用失败。")


def _run_service(llm_client: object | None) -> object:
    return generate_question_candidates_with_llm(
        learning_unit_title="学习单元 01 · 机器学习基础",
        learning_unit_summary="介绍机器学习的基本概念、监督学习与分类任务。",
        key_points=[
            "机器学习通过数据学习模式。",
            "监督学习依赖带标签数据。",
        ],
        difficulties=["分类与回归的区别容易混淆。"],
        chunks=_make_chunks(),
        source_refs=_make_source_refs(),
        llm_client=llm_client,  # type: ignore[arg-type]
        max_questions=2,
    )


def test_generates_single_candidate_from_valid_json() -> None:
    client = FakeLLMClient(
        json.dumps(
            {
                "questions": [
                    {
                        "question": "什么是监督学习？",
                        "answer": "监督学习依赖带标签数据。",
                        "question_type": "understanding",
                        "source_refs": [],
                    }
                ]
            },
            ensure_ascii=False,
        )
    )

    result = _run_service(client)

    assert result.status == "generated"
    assert len(result.candidates) == 1
    assert result.candidates[0].payload == {
        "question": "什么是监督学习？",
        "answer": "监督学习依赖带标签数据。",
        "question_type": "understanding",
        "source_refs": [],
    }


def test_generates_multiple_candidates() -> None:
    client = FakeLLMClient(
        json.dumps(
            {
                "questions": [
                    {
                        "question": "什么是机器学习？",
                        "answer": "机器学习通过数据学习模式。",
                        "question_type": "concept_recall",
                        "source_refs": [],
                    },
                    {
                        "question": "分类任务属于哪类监督学习任务？",
                        "answer": "分类任务是监督学习的常见任务。",
                        "question_type": "application",
                        "source_refs": [],
                    },
                ]
            },
            ensure_ascii=False,
        )
    )

    result = _run_service(client)

    assert result.status == "generated"
    assert len(result.candidates) == 2


def test_prompt_contains_learning_unit_and_context() -> None:
    client = FakeLLMClient(
        json.dumps(
            {
                "questions": [
                    {
                        "question": "什么是机器学习？",
                        "answer": "机器学习通过数据学习模式。",
                        "question_type": "concept_recall",
                        "source_refs": [],
                    }
                ]
            },
            ensure_ascii=False,
        )
    )

    _run_service(client)

    prompt, context = client.calls[0]
    assert "学习单元 01 · 机器学习基础" in prompt
    assert "介绍机器学习的基本概念" in prompt
    assert "监督学习依赖带标签数据" in prompt
    assert "分类与回归的区别容易混淆" in prompt
    assert "doc_001-chunk-0001" in context
    assert "机器学习通过数据学习模式" in context


def test_empty_content_returns_parse_failed() -> None:
    result = _run_service(EmptyLLMClient())

    assert result.status == "parse_failed"
    assert result.candidates == []
    assert result.error_message == "LLM 返回空内容。"


def test_malformed_json_returns_parse_failed() -> None:
    result = _run_service(FakeLLMClient("{not-json"))

    assert result.status == "parse_failed"
    assert result.candidates == []
    assert result.error_message is not None


def test_missing_questions_key_returns_parse_failed() -> None:
    result = _run_service(FakeLLMClient(json.dumps({"items": []})))

    assert result.status == "parse_failed"
    assert "questions" in result.error_message


def test_questions_not_list_returns_parse_failed() -> None:
    result = _run_service(FakeLLMClient(json.dumps({"questions": {}})))

    assert result.status == "parse_failed"
    assert "不是 list" in result.error_message


def test_invalid_question_items_are_preserved_for_downstream_validation() -> None:
    client = FakeLLMClient(
        json.dumps(
            {
                "questions": [
                    {
                        "question": "",
                        "answer": "空题干应跳过",
                        "question_type": "concept_recall",
                    },
                    {
                        "question": "缺少答案的题目",
                        "answer": "",
                        "question_type": "concept_recall",
                    },
                    {
                        "question": "保留的有效题目是什么？",
                        "answer": "这是唯一有效答案。",
                        "question_type": "concept_recall",
                    },
                ]
            },
            ensure_ascii=False,
        )
    )

    result = _run_service(client)

    assert result.status == "generated"
    assert len(result.candidates) == 3
    assert result.candidates[0].payload["question"] == ""
    assert result.candidates[1].payload["answer"] == ""
    assert result.candidates[2].payload["question"] == "保留的有效题目是什么？"


def test_unknown_question_type_is_preserved_for_downstream_validation() -> None:
    result = _run_service(
        FakeLLMClient(
            json.dumps(
                {
                    "questions": [
                        {
                            "question": "什么是监督学习？",
                            "answer": "监督学习依赖带标签数据。",
                            "question_type": "essay_like",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        )
    )

    assert result.status == "generated"
    assert result.candidates[0].payload["question_type"] == "essay_like"


def test_judgement_variant_is_preserved_without_normalization() -> None:
    result = _run_service(
        FakeLLMClient(
            json.dumps(
                {
                    "questions": [
                        {
                            "question": "这个说法是否正确？",
                            "answer": "正确，因为监督学习依赖带标签数据。",
                            "question_type": "judgement",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        )
    )

    assert result.status == "generated"
    assert result.candidates[0].payload["question_type"] == "judgement"


def test_multiple_choice_variant_is_preserved_without_normalization() -> None:
    result = _run_service(
        FakeLLMClient(
            json.dumps(
                {
                    "questions": [
                        {
                            "question": "以下哪项属于监督学习任务？",
                            "answer": "分类任务。",
                            "question_type": "multiple_choice",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        )
    )

    assert result.status == "generated"
    assert result.candidates[0].payload["question_type"] == "multiple_choice"


def test_missing_source_refs_is_preserved_without_fallback() -> None:
    result = _run_service(
        FakeLLMClient(
            json.dumps(
                {
                    "questions": [
                        {
                            "question": "什么是机器学习？",
                            "answer": "机器学习通过数据学习模式。",
                            "question_type": "concept_recall",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        )
    )

    assert result.status == "generated"
    assert "source_refs" not in result.candidates[0].payload


def test_request_error_returns_llm_failed() -> None:
    result = _run_service(RequestErrorClient())

    assert result.status == "llm_failed"
    assert result.candidates == []
    assert result.error_message == "模拟 LLM 请求失败。"


def test_response_error_returns_llm_failed() -> None:
    result = _run_service(ResponseErrorClient())

    assert result.status == "llm_failed"
    assert result.candidates == []
    assert result.error_message == "模拟 LLM 响应失败。"


def test_generic_llm_error_returns_llm_failed() -> None:
    result = _run_service(GenericFailingClient())

    assert result.status == "llm_failed"
    assert result.candidates == []
    assert result.error_message == "模拟 LLM 调用失败。"


def test_not_configured_client_returns_llm_failed() -> None:
    result = _run_service(NotConfiguredLLMClient())

    assert result.status == "llm_failed"
    assert result.candidates == []
    assert "LLM 未配置" in result.error_message


def test_empty_chunks_return_no_context() -> None:
    result = generate_question_candidates_with_llm(
        learning_unit_title="学习单元 01 · 机器学习基础",
        learning_unit_summary="介绍机器学习的基本概念。",
        key_points=["机器学习通过数据学习模式。"],
        difficulties=[],
        chunks=[],
        source_refs=_make_source_refs(),
        llm_client=FakeLLMClient("{}"),
    )

    assert result.status == "no_context"
    assert result.candidates == []
    assert "上下文" in result.error_message


def test_parse_failed_keeps_rule_fallback_possible() -> None:
    result = _run_service(FakeLLMClient(json.dumps({"questions": []})))

    assert result.status == "parse_failed"
    assert result.candidates == []
    assert "没有可用题目" in result.error_message


def test_service_uses_fake_client_without_real_deepseek_call() -> None:
    client = FakeLLMClient(
        json.dumps(
            {
                "questions": [
                    {
                        "question": "什么是机器学习？",
                        "answer": "机器学习通过数据学习模式。",
                        "question_type": "concept_recall",
                    }
                ]
            },
            ensure_ascii=False,
        )
    )

    result = _run_service(client)

    assert result.status == "generated"
    assert len(client.calls) == 1


def test_prompt_does_not_contain_markdown_fence_requirement() -> None:
    """prompt 不要求 Markdown code fence，避免 MiMo 输出被包裹。"""
    client = FakeLLMClient(
        json.dumps(
            {
                "questions": [
                    {
                        "question": "Q",
                        "answer": "A",
                        "question_type": "concept_recall",
                    }
                ]
            },
            ensure_ascii=False,
        )
    )

    _run_service(client)

    prompt, _ = client.calls[0]
    # 不应出现要求 Markdown 包裹的指令
    assert "```" not in prompt
    assert "Markdown" not in prompt or "No Markdown" in prompt


def test_prompt_explicitly_requests_top_level_questions_object() -> None:
    """prompt 明确要求顶层对象是 {"questions":[...]}。"""
    client = FakeLLMClient(
        json.dumps(
            {
                "questions": [
                    {
                        "question": "Q",
                        "answer": "A",
                        "question_type": "concept_recall",
                    }
                ]
            },
            ensure_ascii=False,
        )
    )

    _run_service(client)

    prompt, _ = client.calls[0]
    assert '{"questions":' in prompt or '{"questions":[' in prompt


def test_prompt_requests_only_json_output() -> None:
    """prompt 要求只输出 JSON，无额外解释。"""
    client = FakeLLMClient(
        json.dumps(
            {
                "questions": [
                    {
                        "question": "Q",
                        "answer": "A",
                        "question_type": "concept_recall",
                    }
                ]
            },
            ensure_ascii=False,
        )
    )

    _run_service(client)

    prompt, _ = client.calls[0]
    assert "valid JSON" in prompt or "JSON" in prompt
