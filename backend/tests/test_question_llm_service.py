"""QuestionLLMService mock-first tests.

No real DeepSeek call.
No API key dependency.
Service-level only: no DB writes, no API contract changes.
"""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from app.services.llm_client import (
    DeepSeekClient,
    LLMClientError,
    LLMRequestError,
    LLMResponseError,
    NotConfiguredLLMClient,
)
from app.services import model_budget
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

    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        self.calls.append((question, context))
        return self._content


class EmptyLLMClient:
    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        return "   "


class RequestErrorClient:
    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        raise LLMRequestError("模拟 LLM 请求失败。")


class ResponseErrorClient:
    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        raise LLMResponseError("模拟 LLM 响应失败。")


class GenericFailingClient:
    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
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
    # The message names what was observed, not just "it failed" (#522).
    assert result.error_message is not None
    assert result.error_message.startswith("LLM 返回空内容")
    assert "max_tokens=" in result.error_message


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


# ---------------------------------------------------------------------------
# #522: the question path owns its per-call budget and timeout
# ---------------------------------------------------------------------------
#
# Measured on the real provider (opencode-go / deepseek-v4.1-flash, 6 questions
# plus their source_refs): completion_tokens 3811 and 4975 in two runs, of which
# 2657 / 3936 were reasoning tokens; wall time 33.9 s and 42.6 s. The inherited
# generic budget (2400, then ``model_access._MAX_TOKENS``) stopped the reply at
# 1272 characters, mid-string, and the client default of 30 s cut the replay that
# needed 33.9 s. Both are budget bugs, so the test asserts the call carries the
# action's declaration (``model_budget.QUESTION_GENERATION``) instead of "the
# function was called".


class BudgetRecordingClient:
    """Records the per-call arguments the generation path asks with."""

    def __init__(self, content: str, finish_reason: str | None = None) -> None:
        self._content = content
        self.calls: list[dict[str, object]] = []
        self.last_response_metadata: dict[str, object] = (
            {"finishReason": finish_reason} if finish_reason is not None else {}
        )

    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        self.calls.append({"question": question, "context": context, **kwargs})
        return self._content


def test_generation_asks_with_its_own_budget_and_timeout() -> None:
    """The request must carry a budget of its own, not the generic defaults."""

    client = BudgetRecordingClient(json.dumps({"questions": []}))

    _run_service(client)

    assert len(client.calls) == 1
    sent = client.calls[0]
    budget = sent.get("budget")
    assert budget is model_budget.QUESTION_GENERATION, (
        "出题请求没有声明动作预算，客户端会拿自己的默认值"
    )
    assert budget.max_tokens > 2400  # type: ignore[union-attr]
    assert budget.timeout_seconds > 30  # type: ignore[union-attr]


def test_generation_sends_the_declared_row() -> None:
    """One owner for the numbers: the call sends the registry row itself."""

    client = BudgetRecordingClient(json.dumps({"questions": []}))

    _run_service(client)

    assert client.calls[0]["budget"] is model_budget.BY_ACTION["question_generation"]


def test_budget_covers_measured_six_question_reply() -> None:
    """Keep the number above the measured need (4975 completion tokens)."""

    budget = model_budget.QUESTION_GENERATION
    assert budget.max_tokens >= 6000
    assert budget.timeout_seconds >= 60


@pytest.mark.parametrize("second_reason", ["stop", "length"])
def test_generation_retries_truncated_reply_once(second_reason: str) -> None:
    prompts = []

    def respond(request: httpx.Request) -> httpx.Response:
        prompts.append(json.loads(request.content)["messages"][-1]["content"])
        reason = "length" if len(prompts) == 1 else second_reason
        content = '{"questions":[{"question":"什么是' if reason == "length" else json.dumps({
            "questions": [{
                "question": "什么是监督学习？",
                "answer": "监督学习依赖带标签数据。",
                "question_type": "understanding",
                "source_refs": [],
            }],
        })
        return httpx.Response(200, json={"choices": [{
            "message": {"content": content}, "finish_reason": reason,
        }]})

    client = DeepSeekClient(
        api_key="test",
        http_client_factory=lambda **kw: httpx.Client(transport=httpx.MockTransport(respond), **kw),
    )
    result = _run_service(client)
    assert len(prompts) == 2
    assert prompts[1] != prompts[0]
    if second_reason == "stop":
        assert result.status == "generated"
        assert result.candidates[0].payload["question"] == "什么是监督学习？"
    else:
        assert result.status == "truncated"
        assert not result.candidates
        assert "finish_reason=length" in result.error_message
        assert "回复 30 字符" in result.error_message
        assert "解析停在 char 26" in result.error_message


def test_truncated_reply_is_reported_as_truncation_with_its_position() -> None:
    truncated = (
        '{"questions":[{"question":"什么是监督学习？","question_type":"concept_recall",'
        '"options":[],"correct_answers":["监督学习依赖带标签数据。"],'
        '"source_refs":[{"page":2,"excerpt":"监督学习依赖带标'
    )
    client = BudgetRecordingClient(truncated, finish_reason="length")

    result = _run_service(client)

    assert result.status == "truncated"
    with pytest.raises(json.JSONDecodeError) as excinfo:
        json.loads(truncated)
    message = result.error_message or ""
    assert "finish_reason=length" in message
    assert f"char {excinfo.value.pos}" in message
    assert str(model_budget.QUESTION_GENERATION.max_tokens) in message


class ReasoningOnlyTruncatedClient:
    """The shape the real provider gave at ``max_tokens=1200``: no content, length.

    Reasoning tokens took the whole budget, so the adapter raised instead of
    returning a string; the finish reason is the only fact that says why.
    """

    def __init__(self) -> None:
        self.last_response_metadata: dict[str, object] = {"finishReason": "length"}

    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        raise LLMResponseError("响应中 content 无效（finish_reason=length）。")


def test_reply_that_spent_its_budget_on_reasoning_is_reported_as_truncation() -> None:
    result = _run_service(ReasoningOnlyTruncatedClient())

    assert result.status == "truncated"
    assert "finish_reason=length" in (result.error_message or "")
    assert str(model_budget.QUESTION_GENERATION.max_tokens) in (result.error_message or "")
    assert "content 无效" in (result.error_message or "")


def test_upstream_error_is_not_reported_as_truncation() -> None:
    """A failing provider and a cut-off reply must stay distinguishable."""

    result = _run_service(RequestErrorClient())

    assert result.status == "llm_failed"
    assert "截断" not in (result.error_message or "")
    assert "finish_reason" not in (result.error_message or "")


def test_failure_logs_one_structured_record_without_the_prompt(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = BudgetRecordingClient('{"questions":[{"question":"什么是', finish_reason="length")

    with caplog.at_level(logging.WARNING, logger="app.services.question_llm_service"):
        _run_service(client)

    records = [r for r in caplog.records if r.name == "app.services.question_llm_service"]
    assert len(records) == 1
    message = records[0].getMessage()
    assert "status=truncated" in message
    assert "finish_reason=length" in message
    assert "response_chars=" in message
    assert "parse_position=" in message
    assert "max_tokens=" in message
    # No prompt text and no material: a log line must not carry the request.
    assert "Generate up to" not in message
    assert "chunk_id" not in message
