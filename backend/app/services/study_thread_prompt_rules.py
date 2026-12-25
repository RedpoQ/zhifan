"""Prompt rule fragments shared by study-thread pack and correction requests."""

from __future__ import annotations

from app.models.question_delivery import INDEPENDENT_STEM_MESSAGE
from app.services.study_thread_pack_items import (
    PACK_KIND_MULTIPLE_CHOICE,
    PACK_KIND_SHORT_ANSWER,
    PACK_KIND_SINGLE_CHOICE,
    PACK_KIND_TRUE_FALSE,
)

PACK_KIND_LABELS: dict[str, str] = {
    PACK_KIND_TRUE_FALSE: "判断题",
    PACK_KIND_SINGLE_CHOICE: "单选题",
    PACK_KIND_MULTIPLE_CHOICE: "多选题",
    PACK_KIND_SHORT_ANSWER: "简答题",
}
PACK_KIND_RULES: dict[str, str] = {
    PACK_KIND_TRUE_FALSE: (
        "选项 key 固定为 true/false，label 固定为 正确/错误，且恰好一个 isCorrect=true"
    ),
    PACK_KIND_SINGLE_CHOICE: "选项 key 用 A/B/C/D，且恰好一个 isCorrect=true",
    PACK_KIND_MULTIPLE_CHOICE: (
        "选项 key 用 A/B/C/D，至少两个 isCorrect=true 且至少一个 isCorrect=false"
    ),
    PACK_KIND_SHORT_ANSWER: "不带选项，answer 写参考要点",
}
OPTION_QUALITY_RULES = (
    "- 每个错误选项都要对应一个学习者真实会犯的具体误解，并在它的 explanation "
    "里点明这个误解。\n"
    "- 正确选项与其它选项的长度、具体程度和措辞风格要接近，不要让最长或最详细的"
    "那一项就是答案。\n"
    "- 选项文字不能暗示答案：不要写“以上都对/以上都不对”，不要复述题面，也不要在"
    "选项里标注字母或序号。\n"
)
EXPLAINER_CONTEXT_RULE = (
    "- context.explainer 是学习者已经看过的讲解（source=\"explainer\"）：它的 "
    "materialScope=\"none\"（或缺失/null）时表示内容来自通用知识，不是用户资料，"
    "出题和解析都不得声称它来自用户上传的资料或原文；只有 materialScope=\"material\" "
    "才是依据用户资料写的讲解。可以据此出题，但不要超出它的范围编造事实。\n"
)
INDEPENDENT_STEM_RULE = f"- {INDEPENDENT_STEM_MESSAGE}\n"
