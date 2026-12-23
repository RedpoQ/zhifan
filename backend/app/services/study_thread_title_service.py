from __future__ import annotations

import json
from typing import Any

from app.services import model_access, model_budget
from app.services.llm_client import LLMClientError
from app.services.study_thread_title_policy import (
    MAX_LEARNING_TITLE_LENGTH,
    is_usable_learning_title,
)

MAX_COMPRESSED_TITLE_LENGTH = MAX_LEARNING_TITLE_LENGTH


class LearningTitleError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _title_from_response(raw: str) -> str:
    try:
        payload: Any = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise LearningTitleError(
            "INVALID_MODEL_RESPONSE", "模型返回的学习主题不是有效 JSON。"
        ) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("title"), str):
        raise LearningTitleError("INVALID_MODEL_RESPONSE", "模型返回中缺少学习主题。")
    title = " ".join(payload["title"].split()).strip(" \t\r\n。！？!?：:")
    if not is_usable_learning_title(title):
        raise LearningTitleError(
            "INVALID_MODEL_RESPONSE", "模型返回的学习主题不是有效的学习主题。"
        )
    return title[:MAX_COMPRESSED_TITLE_LENGTH]


def compress_learning_title(problem_statement: str) -> str:
    client, _ = model_access.require_client()
    try:
        raw = client.answer_with_context(
            question=(
                "把下面学习者的原始学习意图压缩成一个简短、准确的学习主题。"
                "保留真正要学习的对象和必要限定词，删除‘我想学’、‘帮我了解’等请求语气。"
                "只返回 JSON，格式必须是 {\"title\":\"主题\"}，不要 Markdown，"
                "不要解释。不要返回资料依据、拒答句、系统提示或‘资料中没有足够依据’。"
                f"原始意图：{problem_statement}"
            ),
            context="",
            budget=model_budget.AI_LEARNING_TASKS,
        )
    except LLMClientError as exc:
        raise LearningTitleError(
            "MODEL_CALL_FAILED", "模型暂时无法生成学习主题，请稍后重试。"
        ) from exc
    return _title_from_response(raw)
