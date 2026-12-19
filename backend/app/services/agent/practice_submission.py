"""Parse the user-confirmed practice submission markers (#1002) into facts (#1003).

The #1002 note panel sends only the selected step and the explicitly filled
expected/actual result, with a server-verified note revision in the learning
context stamp. This module reads those markers and the confirmed revision; it
never decides a diagnosis, writes a learning fact or executes code.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from app.services.agent.teaching_decision_types import PracticeAttemptFact

_MARKER = re.compile(r"^【\s*([^】]+?)\s*】\s*[:：]?\s*(.*)$")
_MARKER_FIELDS = {
    "选中的一步": "step",
    "代码": "code",
    "预期结果": "expected",
    "实际结果": "actual",
    "输出": "output",
    "版本": "version",
    "提示历史": "hint_history",
}
_PRACTICE_MESSAGE = re.compile(
    r"分类|文件|目录|文件夹|扩展名|同一目录|同一文件夹|"
    r"\.txt|\.pdf|\.jpg|classification|same\s+(?:directory|folder)",
    re.I,
)
_HINT_LIKE = re.compile(
    r"提示|引导观察|先观察|实际扩展名|hint|nudge",
    re.I,
)
_RECAP_OR_TRANSFER = re.compile(
    r"复盘|回顾|我做过什么|获得过什么帮助|换(?:个|一个)?场景|"
    r"迁移验证|验证迁移|照片归档|新任务",
    re.I,
)


def _blocks(text: str) -> dict[str, str]:
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for raw_line in (text or "").splitlines():
        match = _MARKER.match(raw_line.strip())
        if match is not None:
            marker, remainder = match.group(1).strip(), match.group(2).strip()
            field = _MARKER_FIELDS.get(marker)
            if field is not None:
                current = field
                blocks.setdefault(current, [])
                if remainder:
                    blocks[current].append(remainder)
                continue
            current = None
            continue
        if current is not None:
            blocks[current].append(raw_line)
    return {key: "\n".join(lines).strip() for key, lines in blocks.items()}


def parse_practice_submission(text: str | None) -> PracticeAttemptFact | None:
    """One structured #1002 submission block from a user message or checkpoint."""

    if not isinstance(text, str) or not text.strip():
        return None
    blocks = _blocks(text)
    if not blocks:
        return None
    code = blocks.get("code") or blocks.get("step") or None
    expected = blocks.get("expected") or None
    output = blocks.get("output") or blocks.get("actual") or None
    version = blocks.get("version") or None
    if all(value is None for value in (code, expected, output, version)):
        return None
    return PracticeAttemptFact(
        version=version,
        code=code,
        expected=expected,
        output=output,
    )


def parse_practice_hint_history(text: str | None) -> tuple[str, ...]:
    if not isinstance(text, str) or not text.strip():
        return ()
    blocks = _blocks(text)
    hint = blocks.get("hint_history")
    return (hint,) if hint else ()


def confirmed_practice_version(
    learning_context: Mapping[str, object] | None,
) -> tuple[str | None, str]:
    """The server-confirmed version of a run: note revision, else thread revision."""

    context = learning_context if isinstance(learning_context, Mapping) else {}
    stamp = context.get("stamp")
    if isinstance(stamp, Mapping):
        note_revision = stamp.get("noteRevision")
        if (
            isinstance(note_revision, int)
            and not isinstance(note_revision, bool)
            and note_revision >= 1
        ):
            return str(note_revision), "笔记修订"
        thread_revision = stamp.get("threadRevision")
        if (
            isinstance(thread_revision, int)
            and not isinstance(thread_revision, bool)
            and thread_revision >= 1
        ):
            return str(thread_revision), "线程修订"
    thread = context.get("thread")
    if isinstance(thread, Mapping):
        note = thread.get("note")
        if isinstance(note, Mapping):
            revision = note.get("revision")
            if (
                isinstance(revision, int)
                and not isinstance(revision, bool)
                and revision >= 1
            ):
                return str(revision), "笔记修订"
        revision = thread.get("revision")
        if (
            isinstance(revision, int)
            and not isinstance(revision, bool)
            and revision >= 1
        ):
            return str(revision), "线程修订"
    return None, "版本"


def _append_unique(
    attempts: list[PracticeAttemptFact],
    seen: set[tuple[str | None, str | None, str | None, str | None]],
    attempt: PracticeAttemptFact | None,
) -> None:
    if attempt is None:
        return
    key = (attempt.version, attempt.code, attempt.expected, attempt.output)
    if key in seen:
        return
    seen.add(key)
    attempts.append(attempt)


def _checkpoint_order(raw: object) -> list[Mapping[str, object]]:
    if not isinstance(raw, (list, tuple)):
        return []
    entries = [entry for entry in raw if isinstance(entry, Mapping)]
    if all(isinstance(entry.get("sequence"), int) for entry in entries):
        return sorted(entries, key=lambda entry: int(entry.get("sequence") or 0))
    return list(reversed(entries))


def practice_attempts_from_sources(
    *,
    learning_context: Mapping[str, object] | None,
    learner_message: str,
    history: Sequence[Mapping[str, str]] | None,
) -> tuple[PracticeAttemptFact, ...]:
    """Submissions already sent in this thread/history plus the current message."""

    context = learning_context if isinstance(learning_context, Mapping) else {}
    thread = context.get("thread")
    attempts: list[PracticeAttemptFact] = []
    seen: set[tuple[str | None, str | None, str | None, str | None]] = set()
    if isinstance(thread, Mapping):
        for checkpoint in _checkpoint_order(thread.get("checkpoints")):
            for key in ("learnerQuote", "evidenceQuote"):
                value = checkpoint.get(key)
                if isinstance(value, str):
                    _append_unique(
                        attempts, seen, parse_practice_submission(value)
                    )
    for item in history or ():
        if not isinstance(item, Mapping):
            continue
        if str(item.get("role") or "user") != "user":
            continue
        content = item.get("content")
        if isinstance(content, str):
            _append_unique(attempts, seen, parse_practice_submission(content))
    current = parse_practice_submission(learner_message)
    if (
        current is None
        and _PRACTICE_MESSAGE.search(learner_message or "")
        and not _RECAP_OR_TRANSFER.search(learner_message or "")
    ):
        current = PracticeAttemptFact(
            version=None, code=None, expected=None, output=None
        )
    _append_unique(attempts, seen, current)
    return tuple(attempts)


def practice_hint_history_from_sources(
    *,
    learning_context: Mapping[str, object] | None,
    learner_message: str,
    history: Sequence[Mapping[str, str]] | None,
) -> tuple[str, ...]:
    """Hint-like prior assistant replies plus explicit hint-history markers."""

    labels: list[str] = []
    context = learning_context if isinstance(learning_context, Mapping) else {}
    thread = context.get("thread")
    if isinstance(thread, Mapping):
        for checkpoint in _checkpoint_order(thread.get("checkpoints")):
            quote = checkpoint.get("learnerQuote")
            if isinstance(quote, str):
                labels.extend(parse_practice_hint_history(quote))
    for item in history or ():
        if not isinstance(item, Mapping):
            continue
        if str(item.get("role") or "") != "assistant":
            continue
        content = item.get("content")
        if isinstance(content, str) and _HINT_LIKE.search(content):
            snippet = " ".join(content.split())[:120]
            labels.append(f"此前助手提示（未核实）：{snippet}")
    labels.extend(parse_practice_hint_history(learner_message))
    deduped: list[str] = []
    for label in labels:
        if label and label not in deduped:
            deduped.append(label)
    return tuple(deduped)


__all__ = [
    "confirmed_practice_version",
    "parse_practice_hint_history",
    "parse_practice_submission",
    "practice_attempts_from_sources",
    "practice_hint_history_from_sources",
]
