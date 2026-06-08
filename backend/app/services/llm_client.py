"""最小 LLM 客户端协议定义。

当前不实现真实 DeepSeek HTTP 请求。
NotConfiguredLLMClient 调用时抛出 LLMClientError，避免误以为已接入真实模型。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


class LLMClientError(Exception):
    """LLM 客户端调用失败时抛出。"""


@runtime_checkable
class LLMClient(Protocol):
    """最小 LLM 客户端协议。"""

    def answer_with_context(self, *, question: str, context: str) -> str:
        """基于上下文回答问题，返回回答文本。

        Raises:
            LLMClientError: 调用失败时抛出。
        """
        ...


class NotConfiguredLLMClient:
    """未配置的 LLM 客户端，调用时抛出 LLMClientError。"""

    def answer_with_context(self, *, question: str, context: str) -> str:
        raise LLMClientError(
            "LLM 未配置。请在设置中填写 DeepSeek API Key 后重试。"
        )
