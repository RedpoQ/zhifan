from __future__ import annotations

MAX_LEARNING_TITLE_LENGTH = 80
REFUSAL_TITLE_PREFIXES = (
    "资料中没有足够依据",
    "资料中没有",
    "不是来自你的资料",
    "无法据此",
    "未绑定资料",
)


def is_usable_learning_title(title: str | None) -> bool:
    if not isinstance(title, str):
        return False
    value = " ".join(title.split()).strip(" \t\r\n。！？!?：:")
    return bool(value) and not value.startswith(REFUSAL_TITLE_PREFIXES)


def display_learning_title(title: object, problem_statement: object) -> str | None:
    if title is None:
        return None
    candidate = title if isinstance(title, str) else ""
    if is_usable_learning_title(candidate):
        return (
            " ".join(candidate.split()).strip(" \t\r\n。！？!?：:")
            [:MAX_LEARNING_TITLE_LENGTH]
        )
    if not isinstance(problem_statement, str):
        return None
    fallback = problem_statement.strip().splitlines()[0].strip()
    return fallback[:40] or None
