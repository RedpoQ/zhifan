"""The learner-visible text contract for persisted Question rows."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

CHOICE_LANGUAGE_TERMS: tuple[str, ...] = (
    "请选择",
    "下列",
    "选项",
    "哪一项",
    "选择",
    "哪些说法",
)
CHOICE_LANGUAGE_BAN = "/".join(CHOICE_LANGUAGE_TERMS)
INDEPENDENT_STEM_MESSAGE = (
    f"题面必须自包含，不能包含“{CHOICE_LANGUAGE_BAN}”等选择措辞。"
)
_CHOICE_LANGUAGE = re.compile(
    "|".join(re.escape(term) for term in CHOICE_LANGUAGE_TERMS)
)
_DANGLING_REFERENCE = re.compile(
    r"^(?:它|其|该|这个说法|这种说法|上述|前述|以下内容|此说法)"
)
_JUDGMENT_PROMPT = re.compile(
    r'^命题：\s*(?P<proposition>.+?)。\s*请只输入[“"]正确[”"]或[“"]错误[”"]。?$',
)
_PROPOSITION_PREDICATE = re.compile(
    r"是|指|属于|称为|来自|源于|基于|通过|用于|包含|包括|"
    r"需要|要求|可以|能够|应该|必须|"
    r"会(?:提高|降低|帮助|促进|导致|影响|改善|增加|减少|独立作答|形成|产生|出现|改变)|"
    r"由.+构成|与.+(?:相同|不同|相关|无关)"
)
_OPAQUE_ANSWER = re.compile(
    r"^(?:true|false|null|none|[A-Z]|[A-Za-z]+[-_:]?\d+|chunk[-_:].+|source[-_:].+)$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class LearnerTextContract:
    """The exact visible stem and text answer used by every learner path."""

    stem: str
    standard_answer: str
    interaction_mode: str = "text"


class LearnerTextContractError(ValueError):
    """A persisted question that cannot be shown as it will be judged.

    ``field`` names the *part* of the row that broke the contract (``stem`` or
    ``answer``), so a caller that speaks to a model can turn it into the argument
    path at fault (#762). The vocabulary stays contract-level on purpose: this
    module does not know whether the row came from a tool call, the review queue
    or an imported pack.
    """

    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


def _json(value: object, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return fallback


def _string_list(value: object) -> list[str]:
    parsed = _json(value, [])
    if not isinstance(parsed, list):
        return []
    return [str(item).strip() for item in parsed if str(item).strip()]


def is_independent_text_stem(*, question_type: str, stem: str) -> bool:
    """Whether the persisted stem can be shown unchanged without hidden choices."""

    normalized = stem.strip()
    if not normalized or _CHOICE_LANGUAGE.search(normalized):
        return False
    if question_type != "judgment" and _DANGLING_REFERENCE.match(normalized):
        return False
    return True


def judgment_proposition(stem: str) -> str | None:
    """Return a complete proposition from the exact binary judgment prompt."""

    match = _JUDGMENT_PROMPT.fullmatch(stem.strip())
    if match is None:
        return None
    proposition = match.group("proposition").strip()
    if (
        len(proposition) < 6
        or len(proposition) > 180
        or _DANGLING_REFERENCE.match(proposition)
        or proposition.endswith(("？", "?", "：", ":"))
        or not _PROPOSITION_PREDICATE.search(proposition)
    ):
        return None
    return proposition


def is_self_contained_text_judgment(question_row: object) -> bool:
    """Whether a persisted judgment is visibly complete and binary."""

    return (
        str(question_row["type"] or "").strip() == "judgment"
        and str(question_row["answer"] or "").strip() in {"正确", "错误"}
        and judgment_proposition(str(question_row["stem"] or "")) is not None
    )


def _standard_text_answer(question_row: object) -> str | None:
    answer = str(question_row["answer"] or "").strip()
    correct_answers = _string_list(question_row["correct_answers_json"])
    options = _json(question_row["options_json"], [])
    option_text: dict[str, str] = {}
    if isinstance(options, list):
        option_text = {
            str(option.get("key") or "").strip(): str(option.get("text") or "").strip()
            for option in options
            if isinstance(option, dict)
            and str(option.get("key") or "").strip()
            and str(option.get("text") or "").strip()
        }

    resolved = [option_text[key] for key in correct_answers if option_text.get(key)]
    if correct_answers and any(key in option_text for key in correct_answers):
        # A persisted option-key answer is usable only when every expected key
        # has its matching learner-visible text.  Never fall back to the keys.
        if len(resolved) != len(correct_answers):
            return None
        standard_answer = "\n".join(resolved)
    elif answer in option_text:
        standard_answer = option_text[answer]
    else:
        standard_answer = answer

    answer_parts = [part.strip() for part in standard_answer.splitlines() if part.strip()]
    if (
        not standard_answer
        or _OPAQUE_ANSWER.fullmatch(standard_answer)
        or (answer_parts and all(_OPAQUE_ANSWER.fullmatch(part) for part in answer_parts))
    ):
        return None
    return standard_answer


def _contract_and_refusal(
    question_row: object,
) -> tuple[LearnerTextContract | None, str | None]:
    """The contract, or which part of the row cannot carry one.

    The two halves are decided together because they are one decision: a row that
    fails gets the part at fault, a row that passes gets the contract. Splitting
    them would leave two copies of the same branch order.
    """

    question_type = str(question_row["type"] or "").strip()
    stem = str(question_row["stem"] or "").strip()
    criterion = _json(question_row['evaluation_json'], {})
    if isinstance(criterion, dict) and criterion.get('identity') == 'source_bound_recall_v1':
        answer = str(question_row['answer'] or '')
        if stem and answer.strip():
            return LearnerTextContract(stem=stem, standard_answer=answer), None
        return None, ("answer" if stem else "stem")
    if question_type == "judgment":
        if not is_self_contained_text_judgment(question_row):
            return None, ("stem" if judgment_proposition(stem) is None else "answer")
    elif not is_independent_text_stem(question_type=question_type, stem=stem):
        return None, "stem"

    standard_answer = _standard_text_answer(question_row)
    if standard_answer is None:
        return None, "answer"
    return LearnerTextContract(stem=stem, standard_answer=standard_answer), None


def learner_text_contract(question_row: object) -> LearnerTextContract | None:
    """Build the one contract shared by delivery, ordinary answer and E2."""

    return _contract_and_refusal(question_row)[0]


def require_learner_text_contract(question_row: object) -> LearnerTextContract:
    contract, refusal = _contract_and_refusal(question_row)
    if contract is None:
        raise LearnerTextContractError(
            "检查题的可见题干与标准文本答案无法建立一致契约。", field=refusal
        )
    return contract


def learner_delivery(question_row: object) -> tuple[str, list[dict[str, str]]]:
    """Return the only pre-submit interaction representation the learner may receive."""
    return require_learner_text_contract(question_row).interaction_mode, []


def learner_delivery_stem(
    question_row: object,
) -> str:
    """Return the persisted stem unchanged once the contract is proven."""

    return require_learner_text_contract(question_row).stem
