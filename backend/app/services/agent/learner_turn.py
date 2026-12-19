"""Read the scope of a learner's current utterance without classifying intent.

Quoted old speech, explicit old-speech clauses, earlier contrast clauses and
negated mentions are not current instructions. This module only narrows the text
that existing control owners may inspect; it never calls a model and never
chooses a teaching method by itself.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

_QUOTED = re.compile(r'"[^"\n]*"|“[^”\n]*”|「[^」\n]*」|『[^』\n]*』')
_OLD_SPEECH = re.compile(
    r"(?:(?:刚才|之前|先前|此前)(?:我)?(?:说|讲|提|要求)(?:过)?|"
    r"(?:i|we)\s+(?:said|told\s+you|asked|mentioned)"
    r"(?:\s+(?:earlier|before))?)"
    r"(?:(?!(?:现在|但是|但|不过|可是|算了|其实|改主意|"
    r"actually|never\s+mind|on\s+second\s+thought|but\b|now\b))"
    r"[^，。！？,!?；;\n])*[，,；;]?",
    re.IGNORECASE,
)
_CONTRAST = re.compile(
    r"但是|不过|可是|算了|改主意(?:了)?|其实|但|"
    r"改成|改为|换成|不要了|"
    r"actually|never\s+mind|on\s+second\s+thought|"
    r"change(?:d)?\s+my\s+mind|scratch\s+that",
    re.IGNORECASE,
)
_CLAUSE_BREAKS = "，。！？,!?；;：:\n"
_NEGATION = re.compile(
    r"(?:不|没|未|勿|(?<!特)别|并非|"
    r"(?<![a-z])(?:not|never|without|no|can\s?not)\b|"
    r"(?:[a-z]+n'?t)\b)",
    re.IGNORECASE,
)


def current_utterance(message: str) -> str:
    """Return the part of the current turn that can carry a live instruction."""

    text = _QUOTED.sub(" ", message or "")
    text = _OLD_SPEECH.sub(" ", text)
    contrasts = list(_CONTRAST.finditer(text))
    if contrasts:
        tail = text[contrasts[-1].end():].strip()
        if tail:
            text = tail
    return text.strip()


def _negated(text: str, start: int) -> bool:
    prefix = text[:start]
    cut = max((prefix.rfind(char) for char in _CLAUSE_BREAKS), default=-1)
    clause = prefix[cut + 1:]
    return bool(_NEGATION.search(clause))


def find_active(pattern: re.Pattern[str], message: str) -> re.Match[str] | None:
    scope = current_utterance(message)
    for match in pattern.finditer(scope):
        if not _negated(scope, match.start()):
            return match
    return None


def search_active(pattern: re.Pattern[str], message: str) -> bool:
    return find_active(pattern, message) is not None


def contains_active_marker(message: str, markers: Sequence[str]) -> bool:
    scope = current_utterance(message).lower()
    for marker in markers:
        needle = marker.lower()
        start = 0
        while True:
            index = scope.find(needle, start)
            if index < 0:
                break
            if not _negated(scope, index):
                return True
            start = index + 1
    return False


__all__ = [
    "contains_active_marker",
    "current_utterance",
    "find_active",
    "search_active",
]
