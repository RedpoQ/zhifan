"""DSH protocol events -> the frozen AgentEvent contract.

One owner for the wire-to-domain translation: text deltas, tool call/result
messages, usage accounting and the ``turn/end`` reason. Nothing here touches a
process or a session, so the mapping can be read (and tested) as a pure function
of one notification.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.services.agent.provider_failures import (
    ProviderFailure,
    classify_provider_error,
    extract_http_status,
)
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RuntimeEventDraft,
)

# Session event types this adapter turns into the frozen AgentEvent types. Every
# other DSH event (turn/step/system/request/title bookkeeping) is deliberately
# dropped: the event stream in the UI is the six contract types, not DSH's log.
TEXT_CHUNK_TYPES = frozenset({"text", "delta", "text_delta", "content"})
ARTIFACT_EVENT_PREFIX = "artifact/"


# ---------------------------------------------------------------------------
# Session event mapping (pure)
# ---------------------------------------------------------------------------


def _text_of(chunk: Mapping[str, Any]) -> str | None:
    for key in ("text", "delta", "content"):
        value = chunk.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _token_count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def usage_totals(usage: Mapping[str, Any]) -> dict[str, int]:
    """``TokenUsage`` (dsh-session contract) → the three canonical measurements.

    Contract shape: ``{inputTokens, outputTokens, totalTokens?, cacheReadTokens?,
    cacheWriteTokens?, reasoningTokens?}``.

    * ``prompt`` = inputTokens + cacheReadTokens + cacheWriteTokens: a cached
      token was still part of the prompt the provider processed. Note that the
      *price* of cached tokens is usually much lower — that discount is not
      modelled here, so a cost estimate built on this number can be slightly
      high. It never silently reports a smaller prompt than the provider saw.
    * ``completion`` = outputTokens (reasoningTokens are part of what the
      provider charged for, and providers that report them separately still
      include them in ``outputTokens`` on this gateway).
    * ``total`` = totalTokens when reported, otherwise prompt + completion.

    A metric with no measured component is left out rather than reported as 0,
    so the accounting layer keeps its "unknown is not zero" rule.
    """

    def count(name: str) -> int | None:
        return _token_count(usage.get(name))

    prompt_parts = [
        value
        for value in (
            count("inputTokens"),
            count("cacheReadTokens"),
            count("cacheWriteTokens"),
        )
        if value is not None
    ]
    prompt = sum(prompt_parts) if prompt_parts else None
    completion = count("outputTokens")
    total = count("totalTokens")
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    measured: dict[str, int] = {}
    if prompt is not None:
        measured["prompt_tokens"] = prompt
    if completion is not None:
        measured["completion_tokens"] = completion
    if total is not None:
        measured["total_tokens"] = total
    return measured


def tool_result_text(content: object) -> object:
    """Recover the model-facing text of one tool result message.

    A live DSH answers a tool call with a first-class tool-role message whose
    ``content`` is a block list; the text blocks are what the model saw, so they
    are joined exactly as DSH's own projection does (``resultText``). Content
    that carries no text block (an image, a rejected call) keeps its structure
    instead of collapsing into ``null``, so an auditor can still see it.
    """

    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return content
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                parts.append(text)
    if parts or not content:
        return "".join(parts)
    return content


def map_session_event(
    event: Mapping[str, Any],
    tool_names: Mapping[str, str] | None = None,
) -> tuple[RuntimeEventDraft, ...]:
    """Map one DSH session event to zero or more frozen AgentEvent types.

    Only the six contract event types leave this function. DSH's bookkeeping
    events (turn/step/system/request/title/inbox) are intentionally dropped: they
    are a runtime log, not a user-facing event stream.

    ``tool_names`` carries the run's ``callId -> tool name`` facts, because DSH's
    ``tool/result`` message identifies the call but never repeats its name.
    """

    event_type = event.get("type")
    data = event.get("data")
    if not isinstance(event_type, str):
        return ()
    payload: dict[str, Any] = data if isinstance(data, dict) else {}

    if event_type == "assistant/attempt":
        drafts: list[RuntimeEventDraft] = []
        stream = payload.get("stream")
        if isinstance(stream, list):
            for entry in stream:
                if not isinstance(entry, dict):
                    continue
                chunk = entry.get("chunk")
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("type") not in TEXT_CHUNK_TYPES:
                    continue
                text = _text_of(chunk)
                if text:
                    drafts.append(RuntimeEventDraft(type=EventType.TEXT_DELTA, payload={"text": text}))
        return tuple(drafts)

    if event_type == "assistant/message":
        # The one place a real session reports usage: the committed assistant
        # message carries ``usage: TokenUsage`` next to its content. There is no
        # separate usage event — an adapter that waits for one waits forever —
        # and the ``usage`` chunk inside ``assistant/attempt``'s stream repeats
        # the same numbers, so accounting here keeps one row per settled step.
        if event.get("surfaceOp") not in (None, "append"):
            # A rewrite supersedes an earlier message; the replacement carries
            # the numbers that count (same rule as ``tool/result``).
            return ()
        if payload.get("interrupted") is True:
            # The step never settled, so its numbers are not a complete
            # measurement of it. The settled message that follows reports them.
            return ()
        usage = payload.get("usage")
        if isinstance(usage, dict):
            measured = usage_totals(usage)
            if measured:
                return (RuntimeEventDraft(type=EventType.USAGE, payload=measured),)
        return ()

    if event_type == "tool/call":
        return (
            RuntimeEventDraft(
                type=EventType.TOOL_PROPOSED,
                payload={
                    "callId": payload.get("callId") or payload.get("id"),
                    "tool": payload.get("name") or payload.get("tool") or payload.get("toolName"),
                    "arguments": payload.get("args") or payload.get("arguments") or payload.get("input") or {},
                },
            ),
        )

    if event_type == "tool/result":
        # Live DSH shape (dsh-session): ``data.message`` is a tool-role message
        # carrying ``toolCallId``/``content``/``isError``; there is no top-level
        # ``callId``/``name``/``result``. A rewritten result (``surfaceOp`` other
        # than ``append``) supersedes an earlier one rather than adding a new
        # answer, which is how DSH's own projection treats it.
        if event.get("surfaceOp") not in (None, "append"):
            return ()
        message = payload.get("message")
        owner = message if isinstance(message, dict) else payload
        call_id = (
            owner.get("toolCallId")
            or payload.get("toolCallId")
            or owner.get("callId")
            or payload.get("callId")
        )
        tool = (
            owner.get("name") or payload.get("name") or payload.get("tool") or payload.get("toolName")
        )
        if tool is None and tool_names and call_id is not None:
            tool = tool_names.get(str(call_id))
        is_error = owner.get("isError")
        if is_error is None:
            is_error = payload.get("isError")
        return (
            RuntimeEventDraft(
                type=EventType.TOOL_RESULT,
                payload={
                    "callId": call_id,
                    "tool": tool,
                    "ok": not bool(is_error) and not bool(payload.get("error")),
                    "result": tool_result_text(owner.get("content")),
                },
            ),
        )

    lowered = event_type.lower()
    if lowered.startswith(ARTIFACT_EVENT_PREFIX):
        return (RuntimeEventDraft(type=EventType.ARTIFACT_READY, payload=dict(payload)),)

    return ()


def assistant_text(event: Mapping[str, Any]) -> str | None:
    """Extract the committed assistant text from an ``assistant/message`` event."""

    if event.get("type") != "assistant/message":
        return None
    data = event.get("data")
    if not isinstance(data, dict):
        return None
    message = data.get("message")
    owner = message if isinstance(message, dict) else data
    content = owner.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return None
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
    return "".join(parts)


@dataclass(frozen=True, slots=True)
class TurnEnd:
    """The parsed ``turn/end`` reason."""

    kind: str
    provider_code: str | None
    message: str | None
    http_status: int | None

    def failure(self, *, model_id: str | None = None) -> ProviderFailure:
        return classify_provider_error(
            provider_code=self.provider_code,
            message=self.message,
            http_status=self.http_status,
            model_id=model_id,
        )


def turn_finish_reason(event: Mapping[str, Any]) -> TurnEnd | None:
    """Return the parsed ``turn/end`` reason, including any HTTP status."""

    if event.get("type") != "turn/end":
        return None
    data = event.get("data")
    reason = data.get("reason") if isinstance(data, dict) else None
    if not isinstance(reason, dict):
        return None
    kind = reason.get("kind")
    if not isinstance(kind, str):
        return None
    error = reason.get("error")
    provider_code = message = None
    http_status = None
    if isinstance(error, dict):
        raw_code = error.get("code")
        provider_code = str(raw_code) if isinstance(raw_code, (str, int)) else None
        raw_message = error.get("message")
        message = str(raw_message) if raw_message is not None else None
        http_status = extract_http_status(error)
    return TurnEnd(
        kind=kind,
        provider_code=provider_code,
        message=message,
        http_status=http_status,
    )

FINISH_REASON_MAP: Mapping[str, FinishReason] = {
    "completed": FinishReason.COMPLETED,
    "max-tokens": FinishReason.MAX_TOKENS,
    "max_tokens": FinishReason.MAX_TOKENS,
    "error": FinishReason.ERROR,
    "aborted": FinishReason.CANCELLED,
    "cancelled": FinishReason.CANCELLED,
    "interrupted": FinishReason.INTERRUPTED,
}




# ---------------------------------------------------------------------------
# One decode per notification
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EventDecode:
    """Everything one ``session.event`` means, decoded once.

    The session used to dispatch the same notification three times (events,
    committed text, turn end). Decoding it once keeps those three answers
    derived from the same read of the wire.
    """

    drafts: tuple[RuntimeEventDraft, ...] = ()
    #: The committed assistant text, when the event carries one.
    text: str | None = None
    #: The parsed ``turn/end`` reason, when this event ends the turn.
    turn_end: TurnEnd | None = None


def decode_session_event(
    event: Mapping[str, Any],
    tool_names: Mapping[str, str] | None = None,
) -> EventDecode:
    return EventDecode(
        drafts=map_session_event(event, tool_names),
        text=assistant_text(event),
        turn_end=turn_finish_reason(event),
    )


__all__ = [
    "ARTIFACT_EVENT_PREFIX",
    "FINISH_REASON_MAP",
    "TEXT_CHUNK_TYPES",
    "EventDecode",
    "TurnEnd",
    "assistant_text",
    "decode_session_event",
    "map_session_event",
    "tool_result_text",
    "turn_finish_reason",
    "usage_totals",
]
