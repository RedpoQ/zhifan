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
* **every text field prints an allowed value or ``other``.** Shape filtering
  looked strong and was not: a credential is spelled exactly like a model id
  (``sk-legacy-desktop-key-not-real`` is letters, digits and dashes), so "keep
  only shape characters" let the whole string through and only guaranteed that
  the line stayed one line. Every text field therefore leaves through
  :func:`_safe_value`, whose ``allowed`` argument is *required* — there is no
  shape-filter mode left to fall back to. Four of those fields are our values,
  never the provider's, and each names the module that owns it: ``entry`` is a
  :mod:`app.services.model_budget` action, ``reason`` a client error class or a
  ``PROVIDER_ERROR_TO_DOMAIN`` code, ``position`` one of our parser's own stop
  points, ``model_id`` a model id the caller's configuration declares.
  ``status`` / ``usage_source`` / ``finish_reason`` / ``http_status`` were
  already closed domains and stay as they are.
* **the clock and the counters are typed, not set-valued.** ``started_at`` /
  ``ended_at`` / ``elapsed_ms`` / the token counters are produced here, so their
  domain is the Python type that produces them: :func:`_timestamp` prints only a
  ``datetime`` and :func:`_count` only a non-negative ``int``. These are the only
  fields without a value set, and they are type-closed: the token counters do
  arrive from the provider's ``usage`` object, but a string there prints ``-``,
  so no upstream *text* has a path into the record and no value can break the
  single line. One renderer, one rule: a new field cannot reopen the hole —
  adding one means naming its domain.
"""

from __future__ import annotations

import logging
from datetime import datetime

from app.services import model_budget
from app.services.agent.runtime_adapter import PROVIDER_ERROR_TO_DOMAIN

logger = logging.getLogger(__name__)

#: Event name of one failed provider attempt.
FAILURE_EVENT = "provider_call"

#: Printed where a field does not apply (missing, ``NULL`` or blank), so the
#: shape never changes.
UNKNOWN = "-"

#: Printed where a field has a closed value domain and the value fell outside
#: it. The value itself is dropped: it is exactly the case where something this
#: module does not recognise arrived.
OUT_OF_DOMAIN = "other"

#: Longest text one field may print, so no value can push the line into a size
#: nobody reads.
MAX_FIELD_CHARS = 64

# ---------------------------------------------------------------------------
# Closed value domains — one per text field
# ---------------------------------------------------------------------------

#: ``status``' domain: this module records failures only, so the word is the
#: domain and nothing variable can reach it.
STATUSES = frozenset({"error"})

#: ``usage_source``' domain: ``provider`` when the reply carried a usage object,
#: ``unknown`` when it did not. Both are chosen here.
USAGE_SOURCES = frozenset({"provider", "unknown"})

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

#: ``entry``' domain: the actions declared by :mod:`app.services.model_budget`,
#: read from that table rather than copied, so a new action is printable the day
#: it is declared and a mis-typed entry is not.
ENTRIES = frozenset(budget.action for budget in model_budget.ACTIONS)

#: ``reason``' domain, part one: the names of the client's own error classes —
#: what ``type(exc).__name__`` yields in :mod:`app.services.llm_client`. The
#: names cannot be read from that module while this one is being imported (it
#: imports this one), so they are listed here and
#: ``tests/test_model_call_failure_record.py`` asserts the list still matches
#: every ``LLMClientError`` subclass: adding an error class fails the suite
#: instead of silently degrading its records to ``other``.
CLIENT_ERROR_NAMES = frozenset(
    {
        "LLMClientError",
        "LLMConfigurationError",
        "LLMRequestError",
        "LLMTimeoutError",
        "LLMResponseError",
    }
)

#: ``reason``' domain: our two closed vocabularies — the client's error class
#: names and the provider failure codes
#: (:data:`app.services.agent.runtime_adapter.PROVIDER_ERROR_TO_DOMAIN`, read
#: from its owner). Neither is a provider string.
REASONS = CLIENT_ERROR_NAMES | frozenset(PROVIDER_ERROR_TO_DOMAIN.values())

#: ``position``' domain, as named constants because
#: :mod:`app.services.llm_client` and
#: :mod:`app.services.agent.provider_probe` report them. These are *our* stop
#: points — the stage the transport died at and the path in the reply the parser
#: stopped at — computed here, never echoed from the provider's body. Callers
#: import these constants instead of repeating the strings.
POSITION_REQUEST = "request"
POSITION_HTTP = "http"
POSITION_RESPONSE = "response"
POSITION_CHOICES = "choices"
POSITION_MESSAGE = "choices[0].message"
POSITION_CONTENT = "choices[0].message.content"

POSITIONS = frozenset(
    {
        POSITION_REQUEST,
        POSITION_HTTP,
        POSITION_RESPONSE,
        POSITION_CHOICES,
        POSITION_MESSAGE,
        POSITION_CONTENT,
    }
)


# ---------------------------------------------------------------------------
# Renderers — the only ways a value reaches the line
# ---------------------------------------------------------------------------


def _safe_value(
    raw: object,
    *,
    allowed: frozenset[object],
    max_len: int = MAX_FIELD_CHARS,
) -> str:
    """Render one text field from a closed domain.

    ``allowed`` is required and has no default: a field cannot be added without
    naming the set its value must belong to, and there is no shape-filter mode
    to fall back to.

    * missing or blank prints :data:`UNKNOWN`;
    * a value outside ``allowed`` prints :data:`OUT_OF_DOMAIN` — the raw value
      never reaches the line, so a domain field cannot leak text it never had;
    * a value inside ``allowed`` prints itself, truncated to ``max_len``.
    """
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return UNKNOWN
    try:
        matched = raw in allowed
    except TypeError:  # an unhashable value is outside every domain
        matched = False
    if not matched:
        return OUT_OF_DOMAIN
    return str(raw)[:max_len] or UNKNOWN


def _timestamp(raw: object) -> str:
    """Render a time this process measured; the domain is the type.

    A ``datetime`` prints its UTC-aware ISO-8601 form; anything else (including
    a string the provider happened to send) prints :data:`UNKNOWN` rather than
    raising or being echoed.
    """
    if not isinstance(raw, datetime):
        return UNKNOWN
    return raw.isoformat(timespec="milliseconds")[:MAX_FIELD_CHARS] or UNKNOWN


def _count(raw: object) -> str:
    """Render a number this process counted; the domain is the type.

    Only a non-negative ``int`` prints. ``bool`` is excluded on purpose
    (``True`` is not a token count), and so is every other type — the ``usage``
    object comes from the provider, so a string in it must not reach the line.
    """
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return UNKNOWN
    return str(raw)


# ---------------------------------------------------------------------------
# The record
# ---------------------------------------------------------------------------


def failure_record(
    *,
    entry: str,
    model_id: str | None,
    known_model_ids: frozenset[str],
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

    ``known_model_ids`` is the closed domain for ``model_id``: the model ids the
    *caller's configuration* declares — ``config.models`` for a provider, the
    one model an environment-configured client was built with. A model id is a
    configuration value, so the set that decides it has to come from the
    configuration; a universal "looks like a model id" test does not exist and,
    as the review of this round showed, a shape test accepts credentials.
    """

    tokens = usage or {}
    return " ".join(
        (
            FAILURE_EVENT,
            f"status={_safe_value('error', allowed=STATUSES)}",
            f"entry={_safe_value(entry, allowed=ENTRIES)}",
            f"model_id={_safe_value(model_id, allowed=known_model_ids)}",
            f"started_at={_timestamp(started_at)}",
            f"ended_at={_timestamp(ended_at)}",
            f"elapsed_ms={_count(elapsed_ms)}",
            f"http_status={_safe_value(http_status, allowed=HTTP_STATUS_CODES)}",
            f"finish_reason={_safe_value(finish_reason, allowed=FINISH_REASONS)}",
            f"usage_source={_safe_value('provider' if tokens else 'unknown', allowed=USAGE_SOURCES)}",
            f"prompt_tokens={_count(tokens.get('prompt_tokens'))}",
            f"completion_tokens={_count(tokens.get('completion_tokens'))}",
            f"total_tokens={_count(tokens.get('total_tokens'))}",
            f"reason={_safe_value(reason, allowed=REASONS)}",
            f"position={_safe_value(position, allowed=POSITIONS)}",
        )
    )


def record_failure(
    *,
    entry: str,
    model_id: str | None,
    known_model_ids: frozenset[str],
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
        known_model_ids=known_model_ids,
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
    "CLIENT_ERROR_NAMES",
    "ENTRIES",
    "FAILURE_EVENT",
    "FINISH_REASONS",
    "HTTP_STATUS_CODES",
    "MAX_FIELD_CHARS",
    "OUT_OF_DOMAIN",
    "POSITIONS",
    "POSITION_CHOICES",
    "POSITION_CONTENT",
    "POSITION_HTTP",
    "POSITION_MESSAGE",
    "POSITION_REQUEST",
    "POSITION_RESPONSE",
    "REASONS",
    "STATUSES",
    "UNKNOWN",
    "USAGE_SOURCES",
    "failure_record",
    "record_failure",
]
