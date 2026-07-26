"""Learner-safe delivery rules for persisted Question rows.

Options are never safe merely because a row has an ``interaction_mode``.  The
marker below is written only by the current rule generator, and this module
also validates the persisted shape before structured delivery or key judging
is enabled.
"""

from __future__ import annotations

import json
from typing import Any


LEARNER_SAFE_OPTIONS_VERSION = "rule-options-v1"
_SAFE_OPTION_MODES = {"judgment", "single_choice", "multiple_choice"}
_REVEALING_OPTION_TEXT = (
    "干扰项",
    "正确答案",
    "正确选项",
    "不能支持",
    "只需要记住",
    "本题核心概念完全相同",
)


def _json(value: object, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return fallback


def learner_safe_options_evaluation(evaluation: dict[str, Any]) -> dict[str, Any]:
    """Persist the rule-generator provenance required for option delivery."""
    return {
        **evaluation,
        "learnerSafeOptions": {
            "version": LEARNER_SAFE_OPTIONS_VERSION,
            "generator": "rule-v1",
            "neutralDistractors": True,
            "correctPositionPolicy": "shuffled",
        },
    }


def has_learner_safe_options(question_row: Any) -> bool:
    """Return true only for validated v1 rule-generated structured options."""
    interaction_mode = str(question_row["interaction_mode"] or "text")
    if interaction_mode not in _SAFE_OPTION_MODES:
        return False

    evaluation = _json(question_row["evaluation_json"], {})
    marker = evaluation.get("learnerSafeOptions") if isinstance(evaluation, dict) else None
    if not isinstance(marker, dict) or marker != {
        "version": LEARNER_SAFE_OPTIONS_VERSION,
        "generator": "rule-v1",
        "neutralDistractors": True,
        "correctPositionPolicy": "shuffled",
    }:
        return False

    options = _json(question_row["options_json"], [])
    correct_answers = _json(question_row["correct_answers_json"], [])
    if not isinstance(options, list) or not isinstance(correct_answers, list):
        return False
    if interaction_mode == "judgment":
        if len(options) != 2 or {str(option.get("key") or "") for option in options if isinstance(option, dict)} != {"true", "false"}:
            return False
    elif len(options) < 3:
        return False

    option_keys: set[str] = set()
    for option in options:
        if not isinstance(option, dict):
            return False
        key = str(option.get("key") or "").strip()
        text = str(option.get("text") or "").strip()
        if not key or not text or key in option_keys:
            return False
        if any(token in text for token in _REVEALING_OPTION_TEXT):
            return False
        option_keys.add(key)

    normalized_answers = [str(answer).strip() for answer in correct_answers if str(answer).strip()]
    return bool(normalized_answers) and set(normalized_answers).issubset(option_keys)


def learner_delivery(question_row: Any) -> tuple[str, list[dict[str, str]]]:
    """Return the only pre-submit representation the learner may receive."""
    if not has_learner_safe_options(question_row):
        return "text", []
    raw_options = _json(question_row["options_json"], [])
    return (
        str(question_row["interaction_mode"]),
        [
            {"key": str(option["key"]), "text": str(option["text"])}
            for option in raw_options
            if isinstance(option, dict)
        ],
    )
