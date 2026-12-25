"""Text-alternative contract, fallback block projection and completeness gate (#1066).

The model supplies a short plain-text alternative with every new explanation so
a degraded or non-rendered visual still carries its key concepts. Legacy
responses without the field stay readable; their completeness is reported as
unknown/missing instead of turning them into invalid responses.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

from app.services.explainer_demo_contract import DEMO_HTML_SHAPES

logger = logging.getLogger(__name__)

MAX_TEXT_ALTERNATIVE_LENGTH = 400
FALLBACK_COMPLETENESS_THRESHOLD = 0.9
_CONCEPT_SPLIT_RE = re.compile(r"[，。；、：:,.!?！？;；\n\r]+")
_ASCII_TOKEN_RE = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
_MATCH_NOISE_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")
_VISUAL_PHRASE_RE = re.compile(
    r"(?:如(?:下|上)?图(?:所示)?|图[中里内]|下[图]|上[图]|见图|示意图)"
)
_VISUAL_CLAIM_RE = re.compile(
    r"拖动|拖拽|滑块|点击|按钮|动画|播放|图例|侧边(?:独立)?面板|交互式|可交互"
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")
_SYNONYM_PAIRS = (
    ("二叉查找树", "二叉搜索树"),
    ("查找树", "搜索树"),
    ("二分搜索", "二分查找"),
    ("查询", "解析"),
    ("查找", "搜索"),
    ("搜寻", "搜索"),
    ("左侧", "左"),
    ("左边", "左"),
    ("左端", "左"),
    ("左孩子", "左"),
    ("左分支", "左"),
    ("右侧", "右"),
    ("右边", "右"),
    ("右端", "右"),
    ("右孩子", "右"),
    ("右分支", "右"),
    ("树根", "根"),
    ("根节点", "根"),
    ("根结点", "根"),
    ("父节点", "父"),
    ("父结点", "父"),
    ("父亲", "父"),
    ("子节点", ""),
    ("子结点", ""),
    ("结点", ""),
    ("节点", ""),
    ("子树", ""),
    ("孩子", "子"),
    ("分支", ""),
    ("分出", ""),
    ("分为", ""),
    ("分成", ""),
    ("分开", ""),
    ("指向", ""),
    ("连接", ""),
    ("连到", ""),
    ("bst", "二叉搜索树"),
    ("列表", "数组"),
)
_STOP_CHARS = frozenset(
    "的了是在与和及或把被将为会能可等时从向由于就都也很更还只要有无这那其之所而但并且再先最每"
)
_DEGRADED_TEXT_FALLBACK = "已降级为文字讲解。"


def parse_text_alternative(value: Any) -> str | None:
    """Accept the model's plain-text alternative; absent or blank means missing."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("textAlternative 必须是字符串。")
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > MAX_TEXT_ALTERNATIVE_LENGTH:
        raise ValueError(
            f"textAlternative 超过 {MAX_TEXT_ALTERNATIVE_LENGTH} 字符。"
        )
    return stripped


def has_visual_payload(answer: Mapping[str, Any]) -> bool:
    return bool(
        answer.get("svg")
        or answer.get("generic") is not None
        or answer.get("demo") is not None
    )


def is_degraded_answer(answer: Mapping[str, Any]) -> bool:
    return not has_visual_payload(answer)


def _answer_fallback_text(answer: Mapping[str, Any]) -> str:
    summary = answer.get("summaryMarkdown")
    parts = [summary if isinstance(summary, str) else ""]
    steps = answer.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, Mapping) and isinstance(step.get("text"), str):
                parts.append(step["text"])
    demo = answer.get("demo")
    if isinstance(demo, Mapping) and isinstance(demo.get("messages"), list):
        for message in demo["messages"]:
            if isinstance(message, Mapping):
                for key in ("label", "note"):
                    if isinstance(message.get(key), str):
                        parts.append(message[key])
    generic = answer.get("generic")
    if isinstance(generic, Mapping):
        from app.services.explainer_generic_templates import generic_fallback_points
        parts.extend(generic_fallback_points(generic))
    return "\n".join(part for part in parts if part)


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _compact(text: str) -> str:
    return _MATCH_NOISE_RE.sub("", _canonical(text))


def _canonical(text: str) -> str:
    value = _normalized(text)
    for source, target in _SYNONYM_PAIRS:
        value = value.replace(source, target)
    return value


def _ascii_tokens(text: str) -> set[str]:
    return set(_ASCII_TOKEN_RE.findall(_canonical(text)))


def _content_chars(text: str) -> list[str]:
    canonical = _canonical(text)
    return [
        char
        for char in canonical
        if _CJK_CHAR_RE.fullmatch(char) and char not in _STOP_CHARS
    ]


def _bigrams(chars: Sequence[str]) -> set[str]:
    if len(chars) < 2:
        return set()
    return {"".join(chars[index:index + 2]) for index in range(len(chars) - 1)}


def _concept_matches(concept: str, fallback_text: str) -> bool:
    """Match a concept by canonical meaning, required numbers and fuzzy coverage."""
    concept_compact = _compact(concept)
    fallback_compact = _compact(fallback_text)
    if not concept_compact:
        return False
    if concept_compact in fallback_compact:
        return True
    required_tokens = _ascii_tokens(concept)
    fallback_tokens = _ascii_tokens(fallback_text)
    if required_tokens and not required_tokens <= fallback_tokens:
        return False
    concept_chars = _content_chars(concept)
    if not concept_chars:
        return bool(required_tokens)
    fallback_chars = _content_chars(fallback_text)
    concept_set = set(concept_chars)
    fallback_set = set(fallback_chars)
    char_coverage = len(concept_set & fallback_set) / len(concept_set)
    concept_bigrams = _bigrams(concept_chars)
    if concept_bigrams:
        bigram_coverage = len(
            concept_bigrams & _bigrams(fallback_chars)
        ) / len(concept_bigrams)
    else:
        bigram_coverage = 1.0 if concept_set <= fallback_set else 0.0
    return (0.65 * char_coverage + 0.35 * bigram_coverage) >= 0.6


def _strip_visual_claims(text: Any) -> str:
    if not isinstance(text, str) or not text.strip():
        return ""
    cleaned = _VISUAL_PHRASE_RE.sub("", text)
    kept = [
        sentence
        for sentence in _SENTENCE_SPLIT_RE.split(cleaned)
        if not _VISUAL_CLAIM_RE.search(sentence)
    ]
    return "".join(kept).strip()


def _derive_text_alternative(answer: Mapping[str, Any]) -> str | None:
    summary = answer.get("summaryMarkdown")
    parts: list[str] = []
    if isinstance(summary, str) and summary.strip():
        parts.append(re.sub(r"^#{1,6}\s*", "", summary, flags=re.MULTILINE))
    steps = answer.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if (
                isinstance(step, Mapping)
                and isinstance(step.get("text"), str)
                and step["text"].strip()
            ):
                parts.append(step["text"])
    text = " ".join(" ".join(parts).split())
    if not text:
        return None
    if len(text) > MAX_TEXT_ALTERNATIVE_LENGTH:
        text = text[: MAX_TEXT_ALTERNATIVE_LENGTH - 1] + "…"
    return text


def answer_fallback_text(answer: Mapping[str, Any]) -> str:
    """The words a fallback answer carries: its summary and its steps.

    The same composition ``apply_fallback_fields`` measures, exposed so another
    owner can ask the completeness question of the same text instead of
    re-joining it (``_answer_fallback_text`` stays the one composition rule).
    """

    return _answer_fallback_text(answer)


def extract_concepts(text: str) -> list[str]:
    """Split a text alternative into ordered, deduplicated concept fragments."""
    normalized = unicodedata.normalize("NFKC", text)
    fragments = [part.strip() for part in _CONCEPT_SPLIT_RE.split(normalized)]
    concepts: list[str] = []
    for fragment in fragments:
        if fragment and fragment not in concepts:
            concepts.append(fragment)
    return concepts


def assess_fallback_completeness(
    fallback_text: str,
    *,
    text_alternative: str | None = None,
    required_concepts: Sequence[str] | None = None,
    threshold: float = FALLBACK_COMPLETENESS_THRESHOLD,
) -> dict[str, Any]:
    """Score concept recall against the >=0.9 gate with missing-concept diagnostics."""
    if required_concepts is None:
        if text_alternative is None:
            return {
                "complete": False,
                "recall": 0.0,
                "threshold": threshold,
                "requiredConcepts": [],
                "matchedConcepts": [],
                "missingConcepts": [],
                "diagnostic": "text_alternative:missing",
                "degraded": True,
                "reason": "text_alternative:missing",
                "textAlternative": text_alternative,
            }
        stripped = text_alternative.strip()
        if not stripped:
            return {
                "complete": False,
                "recall": 0.0,
                "threshold": threshold,
                "requiredConcepts": [],
                "matchedConcepts": [],
                "missingConcepts": [],
                "diagnostic": "text_alternative:empty",
                "degraded": True,
                "reason": "text_alternative:empty",
                "textAlternative": text_alternative,
            }
        concepts = extract_concepts(stripped)
    else:
        concepts = []
        for raw in required_concepts:
            concept = str(raw).strip()
            if concept and concept not in concepts:
                concepts.append(concept)
    if not concepts:
        return {
            "complete": False,
            "recall": 0.0,
            "threshold": threshold,
            "requiredConcepts": [],
            "matchedConcepts": [],
            "missingConcepts": [],
            "diagnostic": "concepts:missing",
            "degraded": True,
            "reason": "concepts:missing",
            "textAlternative": text_alternative,
        }
    matched = [
        concept for concept in concepts if _concept_matches(concept, fallback_text)
    ]
    missing = [concept for concept in concepts if concept not in matched]
    recall = round(len(matched) / len(concepts), 4)
    complete = recall >= threshold
    diagnostic = "complete" if complete else "fallback:incomplete"
    return {
        "complete": complete,
        "recall": recall,
        "threshold": threshold,
        "requiredConcepts": concepts,
        "matchedConcepts": matched,
        "missingConcepts": missing,
        "diagnostic": diagnostic,
        "degraded": not complete,
        "reason": None if complete else diagnostic,
        "textAlternative": text_alternative,
    }


def build_fallback_blocks(
    summary_markdown: str,
    points: list[str],
    *,
    text_alternative: str | None = None,
) -> list[dict[str, Any]]:
    """OpenUI v2 static blocks: safe to consume even without the iframe."""
    blocks: list[dict[str, Any]] = [
        {
            "id": "el_summary",
            "component": "markdown",
            "props": {"text": summary_markdown},
        },
    ]
    if text_alternative:
        blocks.append(
            {
                "id": "el_text_alternative",
                "component": "markdown",
                "props": {"text": text_alternative},
            }
        )
    if points:
        blocks.append(
            {
                "id": "el_steps",
                "component": "steps",
                "props": {"title": "要点", "steps": points[:12]},
            }
        )
    return blocks


def _degradation_state(
    answer: Mapping[str, Any],
    *,
    needed: bool,
    complete: bool,
    diagnostic: str,
) -> tuple[bool, str | None]:
    fallback_reason = answer.get("demoFallbackReason")
    if not isinstance(fallback_reason, str) or not fallback_reason.strip():
        fallback_reason = None
    visual = has_visual_payload(answer)
    degraded = bool(fallback_reason) or (needed and not visual)
    if not complete and not visual and diagnostic.startswith("fallback:"):
        degraded = True
    reason = fallback_reason
    if reason is None and diagnostic != "complete":
        reason = diagnostic
    return degraded, reason


def _sanitize_degraded_answer(answer: dict[str, Any]) -> None:
    summary = answer.get("summaryMarkdown")
    if isinstance(summary, str):
        sanitized = _strip_visual_claims(summary)
        answer["summaryMarkdown"] = sanitized or _DEGRADED_TEXT_FALLBACK
    steps = answer.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, Mapping) and isinstance(step.get("text"), str):
                cleaned = _strip_visual_claims(step["text"])
                step["text"] = cleaned or _DEGRADED_TEXT_FALLBACK


def apply_fallback_fields(
    answer: dict[str, Any],
    *,
    text_alternative: str | None,
    visualization: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Attach unified degradation fields and text-alternative completeness."""
    answer["textAlternative"] = text_alternative
    steps = answer.get("steps")
    points = [
        step.get("text", "")
        for step in (steps if isinstance(steps, list) else [])
        if isinstance(step, Mapping) and isinstance(step.get("text"), str)
    ]
    summary = answer.get("summaryMarkdown")
    summary_text = summary if isinstance(summary, str) else ""
    needed = bool(isinstance(visualization, Mapping) and visualization.get("needed"))
    has_visual = bool(
        has_visual_payload(answer)
        or answer.get("demoFallbackReason")
        or answer.get("demoShape") in DEMO_HTML_SHAPES
    )
    pre_degraded = bool(answer.get("demoFallbackReason")) or (
        needed and not has_visual_payload(answer)
    )
    if pre_degraded:
        _sanitize_degraded_answer(answer)
        if text_alternative is not None:
            text_alternative = _strip_visual_claims(text_alternative) or None
        if text_alternative is None:
            text_alternative = _derive_text_alternative(answer)
        answer["textAlternative"] = text_alternative
    if not needed and not has_visual:
        complete = bool(summary_text.strip() and (points or text_alternative))
        diagnostic = "complete" if complete else "fallback:text_missing"
        report = {
            "complete": complete,
            "recall": 1.0 if complete else 0.0,
            "threshold": FALLBACK_COMPLETENESS_THRESHOLD,
            "requiredConcepts": [],
            "matchedConcepts": [],
            "missingConcepts": [],
            "diagnostic": diagnostic,
            "degraded": not complete,
            "reason": None if complete else diagnostic,
            "textAlternative": text_alternative,
        }
    else:
        report = assess_fallback_completeness(
            _answer_fallback_text(answer), text_alternative=text_alternative
        )
    degraded, reason = _degradation_state(
        answer,
        needed=needed,
        complete=report["complete"],
        diagnostic=report["diagnostic"],
    )
    answer["degraded"] = degraded
    answer["reason"] = reason
    answer["fallbackComplete"] = report["complete"]
    answer["fallbackRecall"] = report["recall"]
    answer["fallbackMissingConcepts"] = report["missingConcepts"]
    answer["fallbackDiagnostic"] = report["diagnostic"]
    if report["diagnostic"] == "fallback:incomplete":
        logger.warning(
            "explainer fallback incomplete (recall=%s missing=%s)",
            report["recall"],
            report["missingConcepts"],
        )
    return answer


__all__ = [
    "FALLBACK_COMPLETENESS_THRESHOLD",
    "MAX_TEXT_ALTERNATIVE_LENGTH",
    "answer_fallback_text",
    "apply_fallback_fields",
    "assess_fallback_completeness",
    "build_fallback_blocks",
    "extract_concepts",
    "has_visual_payload",
    "is_degraded_answer",
    "parse_text_alternative",
]
