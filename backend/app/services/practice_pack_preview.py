"""The first answerable question of a practice pack, before the pack publishes (#1231).

What this module owns: the rule for "which part of a half-written pack reply may a
learner already read", and the bounded per-attempt buffer that holds it. What it
does not own: the pack, its items or their admission rules. The model call, the
rule feedback retry and the publish transaction stay in
``study_thread_practice_pack``; the per-item contract stays in
``study_thread_pack_items``, which this module asks rather than restates.

Why a preview exists: a pack is one JSON reply for two to four questions with an
explanation on every option, so the pane waits the whole generation before it can
show anything. The first question is complete a good while before the last one,
and reading it costs no extra model call - it is the same reply the call is
already receiving.

Four rules make that safe:

* **A question is shown only once it is a whole item.** The reader takes the first
  *complete* object of the reply's ``items`` array and hands it to
  :func:`app.services.study_thread_pack_items.preview_pack_item`, the same
  admission rule the pack applies. A half-written item, an unsupported kind, a
  stem that carries choice wording or an option set that is not judgeable
  therefore previews nothing: a question the pack would refuse is a question the
  learner should never start reading.
* **It carries no answer.** The preview is the delivered item minus identity -
  ``kind``, the stem, and each option's ``key``/``label``. ``isCorrect``, every
  option ``explanation``, ``noteTakeaway`` (a verdict in prose), a short answer's
  ``answer`` and the pack's ``hint`` never enter it. The hint is withheld for the
  same reason it is not free: showing it outside a recorded exposure would spend
  a nudge that the submission receipt says was not used.
* **It is not an item.** The block has no ``itemId``/``questionId``, so there is
  nothing to submit: a preview cannot create an Attempt, a weakness or an FSRS
  card. Only the published pack carries identity.
* **It is bounded.** One attempt keeps at most :data:`MAX_PREVIEW_CHARS` of raw
  reply, so a stream that never ends cannot grow process memory without limit.

Lifecycle: :class:`PracticePackPreview` belongs to exactly one attempt. The pack
generation session creates it, hands :meth:`PracticePackPreview.feed` to the model
client as its fragment sink (``app.services.live_reply``), and drops it when the
attempt settles. A retry inside the attempt resets it, so the second question of a
retry is never glued to the first reply's question. Nothing here is
process-global or durable: two panes generating two packs share no state, a
restart leaves nothing behind, and a refresh has nothing to restore.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from app.services.study_thread_pack_items import preview_pack_item

MAX_PREVIEW_CHARS = 6000

_WHITESPACE = " \t\r\n"

_PACK_LIST_KEYS = ("items", "questions")


def _skip_whitespace(text: str, index: int) -> int:
    limit = len(text)
    while index < limit and text[index] in _WHITESPACE:
        index += 1
    return index


def _string_end(text: str, index: int) -> int | None:
    """The index just past the closing quote, or ``None`` when it never closed."""
    limit = len(text)
    index += 1
    while index < limit:
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == '"':
            return index + 1
        index += 1
    return None


def _value_end(text: str, index: int) -> int | None:
    """The index just past the JSON value at ``index``, or ``None`` if unfinished."""
    limit = len(text)
    if index >= limit:
        return None
    char = text[index]
    if char == '"':
        return _string_end(text, index)
    if char in "{[":
        depth = 0
        while index < limit:
            current = text[index]
            if current == '"':
                end = _string_end(text, index)
                if end is None:
                    return None
                index = end
                continue
            if current in "{[":
                depth += 1
            elif current in "}]":
                depth -= 1
                if depth == 0:
                    return index + 1
            index += 1
        return None
    while index < limit and text[index] not in ",}]":
        index += 1
    return index


def _top_level_fields(text: str) -> dict[str, int]:
    """Each *closed* top-level key of the object, mapped to its value's index.

    Only the top level is walked, so a nested ``items`` (inside an option label,
    say) cannot be mistaken for the pack's own list. An unfinished key or value
    simply ends the walk: a reader that cannot prove a structure does not guess.
    """
    fields: dict[str, int] = {}
    if not text.startswith("{"):
        return fields
    index = _skip_whitespace(text, 1)
    limit = len(text)
    while index < limit:
        if text[index] == "}":
            break
        if text[index] != '"':
            break
        key_end = _string_end(text, index)
        if key_end is None:
            break
        key = text[index + 1 : key_end - 1]
        index = _skip_whitespace(text, key_end)
        if index >= limit or text[index] != ":":
            break
        value_start = _skip_whitespace(text, index + 1)
        fields[key] = value_start
        value_end = _value_end(text, value_start)
        if value_end is None:
            break
        index = _skip_whitespace(text, value_end)
        if index >= limit or text[index] == "}":
            break
        if text[index] != ",":
            break
        index = _skip_whitespace(text, index + 1)
    return fields


def _first_item(text: str, start: int) -> Mapping[str, Any] | None:
    """The first element of the reply's item array, when it is a whole object."""
    if start >= len(text) or text[start] != "[":
        return None
    index = _skip_whitespace(text, start + 1)
    if index >= len(text) or text[index] != "{":
        return None
    end = _value_end(text, index)
    if end is None:
        return None
    try:
        item = json.loads(text[index:end])
    except (TypeError, ValueError):
        return None
    return item if isinstance(item, Mapping) else None


def presentable_question(raw: str) -> dict[str, Any] | None:
    """The first question of a partial pack reply a learner may read now, or ``None``.

    ``None`` is the answer for "nothing is provably presentable yet", which covers
    every unfinished, fenced or malformed prefix: the caller shows nothing and asks
    again after the next fragment.

    Both keys of :data:`_PACK_LIST_KEYS` are read because the pack parser accepts
    either spelling of the reply's top-level list (``parse_structured_pack`` reads
    ``questions`` too); knowing only one of them would show nothing for a reply the
    pack itself accepts.
    """
    text = (raw or "").lstrip("\ufeff" + _WHITESPACE)
    if not text.startswith("{"):
        return None
    fields = _top_level_fields(text)
    for key in _PACK_LIST_KEYS:
        if key not in fields:
            continue
        item = _first_item(text, fields[key])
        return None if item is None else preview_pack_item(item)
    return None


class PracticePackPreview:
    """One attempt's raw reply head and the first question a learner may read."""

    __slots__ = ("_raw", "_block")

    def __init__(self) -> None:
        self._raw = ""
        self._block: dict[str, Any] | None = None

    def feed(self, fragment: str) -> None:
        """Append one fragment and read the first question out of the reply head.

        The block is read once and then kept: an item the admission rule accepted
        is a complete question, so a later fragment cannot correct it - it can only
        belong to the next question, which this buffer does not show. Keeping the
        reply's *head* (never trimming it from the front) is what lets every scan
        start at the document's own opening brace; a reply longer than
        :data:`MAX_PREVIEW_CHARS` simply stops growing its preview at the bound.
        """
        if self._block is not None or not fragment:
            return
        if len(self._raw) >= MAX_PREVIEW_CHARS:
            return
        room = MAX_PREVIEW_CHARS - len(self._raw)
        self._raw += fragment[:room]
        self._block = presentable_question(self._raw)

    def reset(self) -> None:
        """Forget everything; the next fragment starts a different reply.

        The pack retries once with rule feedback inside one attempt, so a buffer
        outlives the model call that filled it. Without this, the retry would be
        read on top of the refused reply's prefix and the block shown would belong
        to an item nobody will publish.
        """
        self._raw = ""
        self._block = None

    def wire(self) -> dict[str, Any] | None:
        """The shape a client reads: the question and its option labels, nothing else.

        Whether the attempt has finished is the session row's answer, so it is not
        repeated here - two sources for it would disagree the first time one was
        edited.
        """
        return self._block

    def read(self) -> dict[str, Any] | None:
        return self._block

    def raw(self) -> str:
        return self._raw


__all__ = [
    "MAX_PREVIEW_CHARS",
    "PracticePackPreview",
    "presentable_question",
]
