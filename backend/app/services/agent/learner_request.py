"""Current-turn reading of the learner's own words, shared by prompt and routing.

A learner may quote an earlier statement, report someone else's words, or
change their mind inside one message. Only the clauses that still ask for
something in this turn are current requests; quoted or past-tense reports are
data about an earlier turn, not an instruction for this one.
"""

from __future__ import annotations

from re import Match, Pattern

_QUOTE_EXITS: dict[str, str] = {
    "“": "”",
    "「": "」",
    "『": "』",
    "‘": "’",
    '"': '"',
}
_PUNCTUATION = frozenset("，,。.；;！!？?\n")
_BOUNDARIES = (
    "刚才",
    "刚刚",
    "之前",
    "先前",
    "以前",
    "上次",
    "早先",
    "曾经",
    "现在",
    "如今",
    "目前",
    "而是",
    "但是",
    "不过",
    "可是",
    "然而",
    "算了",
    "改为",
    "改成",
    "换成",
    "但",
)
_PAST_MARKERS = (
    "刚才",
    "刚刚",
    "之前",
    "先前",
    "以前",
    "上次",
    "早先",
    "曾经",
    "方才",
    "上一条",
    "上一句",
    "我说过",
    "刚说过",
    "已说过",
)
_ATTRIBUTIONS = (
    "说",
    "讲",
    "问",
    "写",
    "称",
    "表示",
    "要求",
    "提到",
    "告诉",
    "道",
)
_WITHDRAWALS = ("不算", "作废", "收回", "撤回", "取消", "别当真", "不是这个意思")
_WITHDRAWAL_PREFIXES = ("别按", "不要按", "不是按", "并非按", "别照", "不要照")
_NEGATORS = (
    "并不是",
    "不是",
    "并非",
    "绝非",
    "又不是",
    "没有",
    "没说",
    "不可能",
    "不能",
    "不会",
    "不可",
    "不要",
    "不用",
    "没",
    "别",
    "不",
)
_NEGATION_TAILS = ("说过", "说", "提到", "提", "讲", "要求", "让")
_DOUBLE_NEGATED_PREFIXES = (
    "不能不",
    "不得不",
    "不会不",
    "不可不",
    "不可能不",
    "没有不",
    "不是不",
)


def _boundary_at(text: str, index: int) -> str | None:
    for marker in _BOUNDARIES:
        if not text.startswith(marker, index):
            continue
        if marker == "但" and index > 0 and text[index - 1] in "不非":
            continue
        if marker == "算了" and index > 0 and text[index - 1] == "计":
            continue
        return marker
    return None


def _split_clauses(message: str) -> list[str]:
    clauses: list[str] = []
    buffer: list[str] = []
    quote_exit: str | None = None
    index = 0
    while index < len(message):
        character = message[index]
        if quote_exit is not None:
            buffer.append(character)
            if character == quote_exit:
                quote_exit = None
            index += 1
            continue
        exit_character = _QUOTE_EXITS.get(character)
        if exit_character is not None:
            quote_exit = exit_character
            buffer.append(character)
            index += 1
            continue
        if character in _PUNCTUATION:
            text = "".join(buffer).strip()
            if text:
                clauses.append(text)
            buffer = []
            index += 1
            continue
        marker = _boundary_at(message, index)
        if marker is not None and buffer:
            text = "".join(buffer).strip()
            if text:
                clauses.append(text)
            buffer = []
        if marker is not None:
            buffer.append(marker)
            index += len(marker)
            continue
        buffer.append(character)
        index += 1
    text = "".join(buffer).strip()
    if text:
        clauses.append(text)
    return clauses


def _mask_quoted(clause: str) -> str:
    characters = list(clause)
    index = 0
    while index < len(clause):
        exit_character = _QUOTE_EXITS.get(clause[index])
        if exit_character is None:
            index += 1
            continue
        end = clause.find(exit_character, index + 1)
        if end == -1:
            index += 1
            continue
        prefix = clause[:index].rstrip(" \t:：")
        suffix = clause[end + 1 :]
        reported = prefix.endswith(_ATTRIBUTIONS) or any(
            marker in prefix for marker in _PAST_MARKERS
        )
        withdrawn = prefix.endswith(_WITHDRAWAL_PREFIXES) or any(
            marker in suffix for marker in _WITHDRAWALS
        )
        if reported or withdrawn:
            for position in range(index, end + 1):
                characters[position] = " "
        index = end + 1
    return "".join(characters)


def current_clauses(message: str) -> tuple[str, ...]:
    clauses: list[str] = []
    for raw in _split_clauses(message or ""):
        if any(marker in raw for marker in _PAST_MARKERS):
            continue
        cleaned = _mask_quoted(raw).strip()
        if cleaned:
            clauses.append(cleaned)
    return tuple(clauses)


def current_request(message: str) -> str:
    return "，".join(current_clauses(message))


def _is_negated(text: str, start: int) -> bool:
    prefix = text[:start].rstrip(" \t　")
    if prefix.endswith(_DOUBLE_NEGATED_PREFIXES):
        return False
    if prefix.endswith(_NEGATORS):
        return True
    for tail in _NEGATION_TAILS:
        if not prefix.endswith(tail):
            continue
        stripped = prefix[: -len(tail)].rstrip(" \t　")
        if stripped.endswith(_DOUBLE_NEGATED_PREFIXES):
            return False
        if stripped.endswith(_NEGATORS):
            return True
    return False


def has_unnegated(pattern: Pattern[str], text: str) -> bool:
    return any(
        not _is_negated(text, match.start())
        for match in pattern.finditer(text)
    )


def search_unnegated(pattern: Pattern[str], text: str) -> Match[str] | None:
    for match in pattern.finditer(text):
        if not _is_negated(text, match.start()):
            return match
    return None


__all__ = [
    "current_clauses",
    "current_request",
    "has_unnegated",
    "search_unnegated",
]
