"""The first presentable block of an explainer, before the model has finished (#1230).

What this module owns: the rule for "which part of a half-written reply may a
learner already read", and the bounded per-attempt buffer that holds it. What it
does not own: the explanation itself. Parsing, validation and the artifact write
stay in ``interactive_explainer_service`` and ``explainer_publish``; a preview is
never a stored fact, never replaces a revision, and never survives its attempt.

Why a preview exists at all: an explainer is one long JSON reply (the
``EXPLAINER`` budget allows 6000 completion tokens), so the learner watches an
empty pane for the whole generation. The first complete sentence of the body is
useful a minute earlier, and showing it costs no extra model call - it is read
from the same reply the call is already receiving.

Four rules make that safe, and each is why the code looks the way it does:

* **Only closed, expected content is shown.** The block is read from a partial
  JSON document, so everything the scanner cannot prove is dropped: an unfinished
  string, an unfinished key, a value that is not one of the reply's declared
  fields, and anything before the opening brace (a code fence, "好的，下面是…").
  A reply that carries a field the contract never declares (a diagnostic, a
  prompt, a retry counter) is refused outright rather than filtered, because the
  preview path must not become a second allow-list that drifts from the real one.
* **The block only grows.** It is always a prefix of the body the finished reply
  will produce, so a learner never reads one sentence and then a different one.
* **It is plain text.** HTML tags, closed ``script``/``style`` blocks and
  ``[原文 p.X]`` anchors are removed. The anchor is removed because a citation is
  only real once ``artifact_sources`` verified it against the stored material,
  and a preview has no such verification: a fabricated page number shown early is
  exactly the false citation the artifact writer refuses to store.
* **It is bounded.** One attempt keeps at most ``MAX_PREVIEW_CHARS`` of raw reply,
  so a stream that never ends cannot grow process memory without limit.
* **A proven block is never taken back, and never re-read from an unknown start.**
  The retained text is the reply's *head*, not its tail. Dropping characters from
  the front would leave a window whose first brace may be a nested object's, and a
  nested ``{"title": …}`` read as a top-level one would present another field's
  value as the body. Keeping the head makes every scan start where the reply
  starts, so the rule stays the whole document's rule; the cost is that a reply
  longer than :data:`MAX_PREVIEW_CHARS` stops growing its preview at the bound,
  which is what a bound is for.

Lifecycle: :class:`PreviewBuffer` belongs to exactly one attempt. The generation
session creates it, hands :meth:`PreviewBuffer.feed` to the model client as its
fragment sink (:func:`app.services.llm_client.DeepSeekClient`'s ``on_fragment``),
and drops it when the attempt settles. Nothing here is process-global: two windows
generating two chapters share no state, and a restart leaves nothing behind
because nothing was ever written.
"""
from __future__ import annotations

import json
import re

MAX_PREVIEW_CHARS = 4000

SENTENCE_ENDS = "。！？!?…"

ALLOWED_KEYS = frozenset(
    {
        "citations",
        "complexity",
        "demo",
        "scene",
        "steps",
        "summaryMarkdown",
        "svg",
        "textAlternative",
        "title",
        "visualization",
    }
)

_WHITESPACE = " \t\r\n"

_SCRIPT_BLOCK = re.compile(
    r"<(script|style)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL
)
_SCRIPT_OPENED = re.compile(r"<(script|style)\b", re.IGNORECASE)
_TAG = re.compile(r"<[^>]*>")
_CITATION_ANCHOR = re.compile(r"\[原文[^\]]*\]")
_CITATION_TAIL = re.compile(r"\[原文[^\]]*$")
_MARKDOWN_LINK = re.compile(r"\[([^\]\n]*)\]\([^()\n]*\)")
_MARKDOWN_IMAGE = re.compile(r"!\[([^\]\n]*)\]\([^()\n]*\)")
_LINK_TAIL = re.compile(r"\[[^\]\n]*\]\([^()\n]*$")
_DIAGNOSTIC = re.compile(
    r"(?:fallbackRetryReason|demoFallbackReason|fallbackDiagnostic)\s*[:=][^\n]*",
    re.IGNORECASE,
)

_ESCAPES = {
    '"': '"',
    "'": "'",
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}

_HEX = frozenset("0123456789abcdefABCDEF")


def _read_string(text: str, start: int) -> tuple[str, int, bool]:
    """Decode the JSON string at ``start``; report whether its quote was closed.

    An unfinished string still answers with everything it managed to decode, and
    says so - that is what lets a sentence completed inside a still-open
    ``summaryMarkdown`` reach the learner. A dangling escape or a half-written
    ``\\uXXXX`` stops the decode at the last trustworthy character instead of
    guessing the rest.
    """
    index = start + 1
    limit = len(text)
    pieces: list[str] = []
    while index < limit:
        char = text[index]
        if char == "\\":
            if index + 1 >= limit:
                return "".join(pieces), index, False
            escape = text[index + 1]
            if escape == "u":
                digits = text[index + 2 : index + 6]
                if len(digits) < 4 or any(digit not in _HEX for digit in digits):
                    return "".join(pieces), index, False
                pieces.append(chr(int(digits, 16)))
                index += 6
                continue
            mapped = _ESCAPES.get(escape)
            if mapped is None:
                return "".join(pieces), index, False
            pieces.append(mapped)
            index += 2
            continue
        if char == '"':
            return "".join(pieces), index + 1, True
        pieces.append(char)
        index += 1
    return "".join(pieces), limit, False


def _skip_value(text: str, start: int) -> tuple[int, bool]:
    """Skip one non-string value; report whether it ended inside this document."""
    depth = 0
    index = start
    limit = len(text)
    while index < limit:
        char = text[index]
        if char == '"':
            _value, index, closed = _read_string(text, index)
            if not closed:
                return limit, False
            continue
        if char in "{[":
            depth += 1
        elif char in "}]":
            if depth == 0:
                return index, True
            depth -= 1
        elif char == "," and depth == 0:
            return index, True
        index += 1
    return limit, False


def _scan_fields(text: str) -> tuple[dict[str, tuple[str, bool]], bool] | None:
    """The complete top-level fields of a partial JSON object, and its closure.

    Only the top level is walked: nested structures are skipped, because the
    preview reads two scalar fields and a nested value it does not understand is
    none of its business. ``None`` means the document is not an object at all.
    """
    fields: dict[str, tuple[str, bool]] = {}
    index = 1
    limit = len(text)
    while index < limit:
        while index < limit and text[index] in _WHITESPACE + ",":
            index += 1
        if index >= limit:
            break
        if text[index] == "}":
            return fields, True
        if text[index] != '"':
            return None
        key, index, key_closed = _read_string(text, index)
        if not key_closed:
            break
        while index < limit and text[index] in _WHITESPACE:
            index += 1
        if index >= limit or text[index] != ":":
            break
        index += 1
        while index < limit and text[index] in _WHITESPACE:
            index += 1
        if index >= limit:
            break
        if text[index] == '"':
            value, index, value_closed = _read_string(text, index)
            fields[key] = (value, value_closed)
            if not value_closed:
                break
        else:
            index, ended = _skip_value(text, index)
            fields.setdefault(key, ("", True))
            if not ended:
                break
    return fields, False


def _parses(text: str) -> bool:
    try:
        json.loads(text)
    except (TypeError, ValueError):
        return False
    return True


def plain_text(value: str) -> str:
    """``value`` reduced to reader-facing plain text.

    Removed: ``script``/``style`` blocks (and anything after an unclosed one), any
    other tag, unverified ``[原文 p.X]`` anchors, markdown link *targets* (the
    label stays, the URL does not), and internal diagnostic markers such as
    ``fallbackRetryReason: …``. What is left is what a learner may read: text that
    makes no claim the artifact writer has not verified. A link target is dropped
    for the same reason an anchoring page number is: the preview has verified
    nothing, so a URL taken from a still-open reply would be a fabricated
    reference.
    """
    without_blocks = _SCRIPT_BLOCK.sub("", value)
    opened = _SCRIPT_OPENED.search(without_blocks)
    if opened is not None:
        without_blocks = without_blocks[: opened.start()]
    without_tags = _TAG.sub("", without_blocks)
    without_images = _MARKDOWN_IMAGE.sub(r"\1", without_tags)
    without_links = _MARKDOWN_LINK.sub(r"\1", without_images)
    without_open_link = _LINK_TAIL.sub("", without_links)
    without_diagnostics = _DIAGNOSTIC.sub("", without_open_link)
    without_tail = _CITATION_TAIL.sub("", without_diagnostics)
    return _CITATION_ANCHOR.sub("", without_tail)


def _up_to_last_sentence(text: str) -> str:
    """The text through its last finished sentence; empty when none finished."""
    end = max(text.rfind(char) for char in SENTENCE_ENDS)
    if end < 0:
        return ""
    return text[: end + 1].strip()


def presentable_block(raw: str) -> dict[str, object] | None:
    """The block of a partial reply a learner may read now, or ``None``.

    ``None`` is the answer for "nothing is provably presentable yet", which
    includes every malformed prefix: a caller shows nothing and asks again after
    the next fragment. ``complete`` is true only for a whole reply that really
    parses, so a caller can use this rule to recognise the finished answer too.

    The title is shown only once its own string closed. A still-open title is a
    fragment of the model's next word, and printing it above a finished body reads
    as a heading this reply does not have, so it is left out rather than
    half-shown.
    """
    text = (raw or "").lstrip("\ufeff" + _WHITESPACE)
    if not text.startswith("{"):
        return None
    scanned = _scan_fields(text)
    if scanned is None:
        return None
    fields, closed = scanned
    if set(fields) - ALLOWED_KEYS:
        return None
    summary = fields.get("summaryMarkdown")
    if summary is None:
        return None
    body = _up_to_last_sentence(plain_text(summary[0]))
    if not body:
        return None
    title = fields.get("title")
    title_text = ""
    if title is not None and title[1]:
        title_text = plain_text(title[0]).strip()
    return {
        "title": title_text,
        "text": body,
        "complete": bool(closed) and _parses(text),
    }


class PreviewBuffer:
    """One attempt's raw reply and the block a learner may already read."""

    __slots__ = ("_raw", "_block", "_whole_document")

    def __init__(self) -> None:
        self._raw = ""
        self._block: dict[str, object] | None = None

    def feed(self, fragment: str) -> None:
        """Append one fragment and re-read the block if there is room for it.

        The reader always sees a *complete* block from :meth:`read`, never a
        half-written one: an incomplete fragment simply leaves the previous
        answer standing.

        Room is the whole point: :attr:`_raw` keeps the reply's head, so it is
        never shortened from the front. A fragment that would overflow the bound
        is not kept, and the block read so far stands. Trimming the tail instead
        would turn a nested object's brace into an apparent document start, which
        is how a nested string ends up presented as the body.
        """
        if not fragment or len(self._raw) >= MAX_PREVIEW_CHARS:
            return
        room = MAX_PREVIEW_CHARS - len(self._raw)
        self._raw += fragment[:room]
        candidate = presentable_block(self._raw)
        if candidate is not None:
            self._block = candidate

    def reset(self) -> None:
        """Forget everything; the next fragment starts a different reply.

        The explainer retries inside one session (a refused reply, a missing text
        alternative), so a buffer outlives the model call that filled it. Without
        this, the second reply would be read on top of the first one's prefix, and
        the block shown would belong to neither.
        """
        self._raw = ""
        self._block = None

    def read(self) -> dict[str, object] | None:
        return self._block

    def wire(self) -> dict[str, str] | None:
        """The shape a client reads: the title and the readable text, nothing else.

        Whether the attempt has finished is the session row's answer, so it is not
        repeated here - two sources for it would disagree the first time one was
        edited.
        """
        block = self._block
        if block is None:
            return None
        return {"title": str(block["title"]), "text": str(block["text"])}

    def raw(self) -> str:
        return self._raw


__all__ = [
    "ALLOWED_KEYS",
    "MAX_PREVIEW_CHARS",
    "PreviewBuffer",
    "plain_text",
    "presentable_block",
]
