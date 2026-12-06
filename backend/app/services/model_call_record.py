"""One structured record per failed direct model call (#524 F2).

Why this module exists: a direct call (question generation, commentary,
explainer, probe, document Q&A) that failed used to leave nothing behind. Its
``finish_reason``, elapsed time and ``usage`` lived in process memory, while
``provider_calls`` only ever held Agent-run rows — so the 502 the learner saw
("模型这次没有返回可用的题目") was the whole diagnosis, and telling a truncated
reply from a refused one meant re-running the call by hand.

Rules this module keeps:

* **one line, one shape.** Every failure prints the same fields in the same
  order, whether the call died preparing the request, at the provider, or while
  parsing the reply. A field that does not apply prints ``-``.
* **the vocabulary is ``provider_calls``'.** ``status`` / ``model_id`` /
  ``started_at`` / ``ended_at`` / ``prompt_tokens`` / ``completion_tokens`` /
  ``total_tokens`` / ``usage_source`` are that table's own column names, so one
  grep reads both sources. ``entry`` is the action from
  :mod:`app.services.model_budget`.
* **no new table.** ``provider_calls`` cannot take these rows: its ``run_id`` is
  a foreign key to ``agent_runs``, and a direct call has no run. Inventing a run
  per call would make the run history lie.
* **nothing secret, nothing long.** Most values here are not ours: the action
  name, the model id, the error class, the parse position, ``finish_reason``
  and ``http_status`` all arrive from outside this process. Every one of them
  leaves through :func:`_safe_value`, which either matches a closed value
  domain or keeps only shape characters, so a prompt, a reply body, a URL
  query or a credential has no path into the record and no value can break the
  single line. One renderer, one rule: a new field cannot reopen the hole.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime

logger = logging.getLogger(__name__)

#: Event name of one failed provider attempt.
FAILURE_EVENT = "provider_call"

#: Printed where a field does not apply (missing, ``NULL`` or blank), so the
#: shape never changes.
UNKNOWN = "-"

#: Printed where a field has a closed value domain and the value fell outside
#: it. The value itself is dropped: it is exactly the case where the outside
#: world sent something this module does not understand.
OUT_OF_DOMAIN = "other"

#: Longest text one field may print, so no value can push the line into a size
#: nobody reads.
MAX_FIELD_CHARS = 64

#: ``http_status``' domain: RFC 9110 §15 statuses are three-digit codes, so
#: 100-599 is the whole of it. Anything else is a caller bug or an injection.
HTTP_STATUS_CODES = frozenset(range(100, 600))

#: ``finish_reason``' domain: the chat-completions vocabulary this client
#: speaks (OpenAI-compatible, as served by DeepSeek and the gateways in front
#: of it) — ``stop`` / ``length`` / ``content_filter`` / ``tool_calls`` — plus
#: ``function_call`` from the legacy completions shape providers still return.
#: The adapter stores the provider's string without judging it
#: (``llm_client.last_response_metadata``), so this set is the only place that
#: decides what may be printed.
FINISH_REASONS = frozenset(
    {"stop", "length", "content_filter", "tool_calls", "function_call"}
)

#: Everything a plain field may keep, and nothing else: the identifiers of
#: ``provider_calls`` need letters, digits and ``._:-``. Three additions, each
#: ours and each unable to carry a secret or end the line: ``[`` ``]`` for the
#: JSON-path ``position`` (``choices[0].message.content``) and ``+`` for the
#: UTC offset of the ISO-8601 timestamps. Whitespace, quotes, ``=``, ``\\`` and
#: control characters are not in the set.
_SHAPE = re.compile(r"[^A-Za-z0-9._:\[\]+-]+")


def _safe_value(
    raw: object,
    *,
    allowed: frozenset[object] | None = None,
    max_len: int = MAX_FIELD_CHARS,
) -> str:
    """Render one field so an outside value cannot change the line's shape.

    Every field of :func:`failure_record` leaves through here, which keeps the
    rule in one place instead of one guard per field:

    * ``allowed`` given — the value either equals a member of that closed
      domain and prints, or prints :data:`OUT_OF_DOMAIN`. The raw value never
      reaches the line, so a domain field cannot leak text it never had;
    * no ``allowed`` — the value keeps only shape characters
      (:data:`_SHAPE`) and is truncated to ``max_len``;
    * missing or blank in either mode prints :data:`UNKNOWN`.

    No output contains whitespace or a quote, so ``k=v`` pairs stay one line
    and one ``grep`` term.
    """
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return UNKNOWN
    if allowed is not None:
        try:
            matched = raw in allowed
        except TypeError:  # an unhashable value is outside every domain
            matched = False
        if not matched:
            return OUT_OF_DOMAIN
        text = str(raw)
    else:
        text = _SHAPE.sub("_", str(raw)).strip("_")
    return text[:max_len] or UNKNOWN


def failure_record(
    *,
    entry: str,
    model_id: str,
    started_at: datetime,
    ended_at: datetime,
    elapsed_ms: int,
    reason: str,
    position: str,
    finish_reason: str | None = None,
    usage: dict[str, int] | None = None,
    http_status: int | None = None,
) -> str:
    """The record line. Pure, so a test can assert it without a log handler.

    Every value below is rendered by :func:`_safe_value`, including the
    constants: one rule, no field exempt, so adding a field means adding a
    domain, not remembering a guard.
    """

    tokens = usage or {}
    return " ".join(
        (
            FAILURE_EVENT,
            f"status={_safe_value('error')}",
            f"entry={_safe_value(entry)}",
            f"model_id={_safe_value(model_id)}",
            f"started_at={_safe_value(started_at.isoformat(timespec='milliseconds'))}",
            f"ended_at={_safe_value(ended_at.isoformat(timespec='milliseconds'))}",
            f"elapsed_ms={_safe_value(elapsed_ms)}",
            f"http_status={_safe_value(http_status, allowed=HTTP_STATUS_CODES)}",
            f"finish_reason={_safe_value(finish_reason, allowed=FINISH_REASONS)}",
            f"usage_source={_safe_value('provider' if tokens else 'unknown')}",
            f"prompt_tokens={_safe_value(tokens.get('prompt_tokens'))}",
            f"completion_tokens={_safe_value(tokens.get('completion_tokens'))}",
            f"total_tokens={_safe_value(tokens.get('total_tokens'))}",
            f"reason={_safe_value(reason)}",
            f"position={_safe_value(position)}",
        )
    )


def record_failure(
    *,
    entry: str,
    model_id: str,
    started_at: datetime,
    ended_at: datetime,
    elapsed_ms: int,
    reason: str,
    position: str,
    finish_reason: str | None = None,
    usage: dict[str, int] | None = None,
    http_status: int | None = None,
) -> str:
    """Log one failed direct call at WARNING and return the line that was logged."""

    line = failure_record(
        entry=entry,
        model_id=model_id,
        started_at=started_at,
        ended_at=ended_at,
        elapsed_ms=elapsed_ms,
        reason=reason,
        position=position,
        finish_reason=finish_reason,
        usage=usage,
        http_status=http_status,
    )
    logger.warning("%s", line)
    return line


__all__ = [
    "FAILURE_EVENT",
    "FINISH_REASONS",
    "HTTP_STATUS_CODES",
    "MAX_FIELD_CHARS",
    "OUT_OF_DOMAIN",
    "UNKNOWN",
    "failure_record",
    "record_failure",
]
