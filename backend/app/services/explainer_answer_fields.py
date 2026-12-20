"""Shared title and summary bounds for one explainer model answer (#1017)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

TITLE_LENGTH = 200
SUMMARY_LENGTH = 4000


def parse_answer_fields(data: Mapping[str, Any]) -> tuple[str, str]:
    """The shared ``title``/``summaryMarkdown`` bounds of a model answer."""
    title = data.get("title")
    if (
        not isinstance(title, str)
        or not title.strip()
        or len(title.strip()) > TITLE_LENGTH
    ):
        raise ValueError("AI 返回缺少有效 title。")
    summary_markdown = data.get("summaryMarkdown")
    if (
        not isinstance(summary_markdown, str)
        or not summary_markdown.strip()
        or len(summary_markdown.strip()) > SUMMARY_LENGTH
    ):
        raise ValueError("AI 返回缺少有效 summaryMarkdown。")
    return title.strip(), summary_markdown.strip()
