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
  parsing the reply. A field that does not apply prints ``-``. The field order
  is :data:`RECORD_KEYS`, which the reader below also uses — in the same order
  and with the same per-value rules — so a field cannot be written without
  being readable and the reader accepts exactly the lines this module could
  have written, and no others.
* **the logged line is also the durable line.** The record has to survive a
  restart (a desktop stderr ring holds 200 lines in memory and loses them on
  exit), so :func:`record_failure` appends the *same* rendered string — not a
  second shape, not a payload — to
  ``<data root>/diagnostics/provider-call-failures.log``. The sink is one
  append-only file bounded by :data:`MAX_FILE_BYTES` plus one archive
  (:data:`ARCHIVE_SUFFIX`), so on-disk history is capped at twice that; a crash
  or a full disk costs one record and never raises into the failing call. It is
  a **diagnostic artifact, not a fact source**: no SQLite row, no migration, no
  backup entry (``backup_service.FILE_RESOURCE_DIRS`` covers ``documents`` and
  ``wrong_questions`` only). :func:`read_failure_records` reads it back without
  creating, rotating, migrating or repairing anything.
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
import os
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.services import model_budget
from app.services.agent.runtime_adapter import PROVIDER_ERROR_TO_DOMAIN
from app.storage import database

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
#: nobody reads. The reader applies the same cap, so a hand-edited line cannot
#: smuggle a longer value through the read path either.
MAX_FIELD_CHARS = 64

# ---------------------------------------------------------------------------
# The durable sink — the same line, bounded, append-only
# ---------------------------------------------------------------------------

#: Directory under the data root that holds diagnostic artifacts. The data root
#: itself is resolved by :func:`app.storage.database.get_default_data_dir`; this
#: module adds one directory name to it and nothing else.
DIAGNOSTICS_DIRNAME = "diagnostics"
#: File name of the failure record log inside :data:`DIAGNOSTICS_DIRNAME`.
FAILURE_LOG_NAME = "provider-call-failures.log"
#: Suffix of the single retained archive. Rotating replaces it, so the archive
#: count cannot grow with either uptime or the number of failures.
ARCHIVE_SUFFIX = ".1"
#: Size cap for the active file; the append that would pass it rotates first.
MAX_FILE_BYTES = 256 * 1024
#: Records a reader returns when the caller names no limit. Same order of
#: magnitude as the desktop's 200-line ring, so a debugging session reads one
#: screenful rather than the whole file.
DEFAULT_READ_LIMIT = 200

#: The record's keys, in the order :func:`failure_record` prints them. The
#: renderer joins in this order and the reader requires exactly this set: one
#: list, so the two sides cannot drift apart.
RECORD_KEYS = (
    "status",
    "entry",
    "model_id",
    "started_at",
    "ended_at",
    "elapsed_ms",
    "http_status",
    "finish_reason",
    "usage_source",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "reason",
    "position",
    "rule",
)

#: What a reader found, as one closed value. There is no "unknown" state: a
#: reader either read the file, found nothing in it, found nothing written yet,
#: found text it could not read, or could not read the file at all. Modelled on
#: the bundle's ``sourceState``/``no_source`` vocabulary: the state names the
#: situation, and the caller never has to guess from an empty list.
STATE_OK = "ok"
STATE_EMPTY = "empty"
STATE_CORRUPT = "corrupt"
STATE_NO_SOURCE = "no_source"
STATE_UNREADABLE = "unreadable"

FILE_STATES = frozenset(
    {STATE_OK, STATE_EMPTY, STATE_CORRUPT, STATE_NO_SOURCE, STATE_UNREADABLE}
)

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
        "LLMTruncatedError",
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
POSITION_COMMENTARY_REPLY = "commentary.reply"
POSITION_CORRECTION_REPLY = "correction.reply"
POSITION_CORRECTION_CAUSE = "correction.cause"
POSITION_CORRECTION_CORRECTION = "correction.correction"
POSITION_CORRECTION_APPROACH = "correction.approach"
POSITION_CORRECTION_TRANSFER = "correction.transfer"

REPLY_REJECTION_POSITIONS = frozenset(
    {
        POSITION_COMMENTARY_REPLY,
        POSITION_CORRECTION_REPLY,
        POSITION_CORRECTION_CAUSE,
        POSITION_CORRECTION_CORRECTION,
        POSITION_CORRECTION_APPROACH,
        POSITION_CORRECTION_TRANSFER,
    }
)

CORRECTION_REPLY_POSITIONS = frozenset(
    {
        POSITION_CORRECTION_REPLY,
        POSITION_CORRECTION_CAUSE,
        POSITION_CORRECTION_CORRECTION,
        POSITION_CORRECTION_APPROACH,
        POSITION_CORRECTION_TRANSFER,
    }
)

POSITIONS = frozenset(
    {
        POSITION_REQUEST,
        POSITION_HTTP,
        POSITION_RESPONSE,
        POSITION_CHOICES,
        POSITION_MESSAGE,
        POSITION_CONTENT,
        *REPLY_REJECTION_POSITIONS,
    }
)

RULE_REPLY_EMPTY = "reply.empty"
RULE_REPLY_TOO_LONG = "reply.too_long"
RULE_CORRECTION_EMPTY = "correction.empty"
RULE_CORRECTION_NOT_JSON = "correction.not_json"
RULE_CORRECTION_STATUS_INVALID = "correction.status_invalid"
RULE_CORRECTION_CAUSE_INVALID = "correction.cause_invalid"
RULE_CORRECTION_TEXT_INVALID = "correction.text_invalid"
RULE_CORRECTION_APPROACH_INVALID = "correction.approach_invalid"
RULE_CORRECTION_APPROACH_MISMATCH = "correction.approach_mismatch"
RULE_TRANSFER_MISSING = "transfer.missing"
RULE_TRANSFER_UNEXPECTED = "transfer.unexpected"
RULE_TRANSFER_NOT_OBJECT = "transfer.not_object"
RULE_TRANSFER_INVALID = "transfer.invalid"
RULE_TRANSFER_SHAPE_INVALID = "transfer.shape_invalid"
RULE_TRANSFER_KIND_INVALID = "transfer.kind_invalid"
RULE_TRANSFER_PROMPT_MISSING = "transfer.prompt_missing"
RULE_TRANSFER_STEM_NOT_INDEPENDENT = "transfer.stem_not_independent"
RULE_TRANSFER_OPTION_MISSING_FIELD = "transfer.option_missing_field"
RULE_TRANSFER_OPTION_KEY_DUPLICATE = "transfer.option_key_duplicate"
RULE_TRANSFER_OPTION_LABEL_DUPLICATE = "transfer.option_label_duplicate"
RULE_TRANSFER_TOO_FEW_OPTIONS = "transfer.too_few_options"
RULE_TRANSFER_TRUE_FALSE_KEYS = "transfer.true_false_keys"
RULE_TRANSFER_TRUE_FALSE_CORRECT_COUNT = "transfer.true_false_correct_count"
RULE_TRANSFER_SINGLE_CHOICE_CORRECT_COUNT = "transfer.single_choice_correct_count"
RULE_TRANSFER_MULTIPLE_CHOICE_CORRECT_COUNT = "transfer.multiple_choice_correct_count"
RULE_TRANSFER_MULTIPLE_CHOICE_NO_WRONG_OPTION = (
    "transfer.multiple_choice_no_wrong_option"
)
RULE_TRANSFER_LABELS_UNBALANCED = "transfer.labels_unbalanced"
RULE_TRANSFER_QUESTION_CONTRACT = "transfer.question_contract"

RULES = frozenset(
    {
        RULE_REPLY_EMPTY,
        RULE_REPLY_TOO_LONG,
        RULE_CORRECTION_EMPTY,
        RULE_CORRECTION_NOT_JSON,
        RULE_CORRECTION_STATUS_INVALID,
        RULE_CORRECTION_CAUSE_INVALID,
        RULE_CORRECTION_TEXT_INVALID,
        RULE_CORRECTION_APPROACH_INVALID,
        RULE_CORRECTION_APPROACH_MISMATCH,
        RULE_TRANSFER_MISSING,
        RULE_TRANSFER_UNEXPECTED,
        RULE_TRANSFER_NOT_OBJECT,
        RULE_TRANSFER_INVALID,
        RULE_TRANSFER_SHAPE_INVALID,
        RULE_TRANSFER_KIND_INVALID,
        RULE_TRANSFER_PROMPT_MISSING,
        RULE_TRANSFER_STEM_NOT_INDEPENDENT,
        RULE_TRANSFER_OPTION_MISSING_FIELD,
        RULE_TRANSFER_OPTION_KEY_DUPLICATE,
        RULE_TRANSFER_OPTION_LABEL_DUPLICATE,
        RULE_TRANSFER_TOO_FEW_OPTIONS,
        RULE_TRANSFER_TRUE_FALSE_KEYS,
        RULE_TRANSFER_TRUE_FALSE_CORRECT_COUNT,
        RULE_TRANSFER_SINGLE_CHOICE_CORRECT_COUNT,
        RULE_TRANSFER_MULTIPLE_CHOICE_CORRECT_COUNT,
        RULE_TRANSFER_MULTIPLE_CHOICE_NO_WRONG_OPTION,
        RULE_TRANSFER_LABELS_UNBALANCED,
        RULE_TRANSFER_QUESTION_CONTRACT,
    }
)


# ---------------------------------------------------------------------------
# Renderers — the only ways a value reaches the line
# ---------------------------------------------------------------------------


def _one_token(value: str) -> bool:
    """Whether ``value`` can be one field of the line on both sides of the sink.

    Two ways a value inside an allowed domain still cannot be printed:

    * it holds whitespace — the reader splits the line on spaces, so such a
      value splits into tokens neither side can attribute, and a line holding
      it is a line the reader must reject (a stored model id with a space in
      it would otherwise make every record of that model permanently
      unreadable);
    * it holds a character UTF-8 cannot encode, i.e. a lone surrogate — the
      payload is written as UTF-8, so such a value would raise on the write
      path, which is not allowed to raise.

    Both print :data:`OUT_OF_DOMAIN` instead: the value is dropped, the line
    stays one line, and the record stays readable.
    """

    if any(char.isspace() for char in value):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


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
    * a value inside ``allowed`` prints itself, truncated to ``max_len``, when
      the result is one printable token (see :func:`_one_token`) — otherwise it
      prints :data:`OUT_OF_DOMAIN` too. Being in the domain makes a value
      allowed, not writable: truncating or substituting characters would put a
      line in the file that the logged line does not match.
    """
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return UNKNOWN
    try:
        matched = raw in allowed
    except TypeError:  # an unhashable value is outside every domain
        matched = False
    if not matched:
        return OUT_OF_DOMAIN
    printed = str(raw)[:max_len] or UNKNOWN
    return printed if _one_token(printed) else OUT_OF_DOMAIN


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
    rule: str | None = None,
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
    rendered = {
        "status": _safe_value("error", allowed=STATUSES),
        "entry": _safe_value(entry, allowed=ENTRIES),
        "model_id": _safe_value(model_id, allowed=known_model_ids),
        "started_at": _timestamp(started_at),
        "ended_at": _timestamp(ended_at),
        "elapsed_ms": _count(elapsed_ms),
        "http_status": _safe_value(http_status, allowed=HTTP_STATUS_CODES),
        "finish_reason": _safe_value(finish_reason, allowed=FINISH_REASONS),
        "usage_source": _safe_value(
            "provider" if tokens else "unknown", allowed=USAGE_SOURCES
        ),
        "prompt_tokens": _count(tokens.get("prompt_tokens")),
        "completion_tokens": _count(tokens.get("completion_tokens")),
        "total_tokens": _count(tokens.get("total_tokens")),
        "reason": _safe_value(reason, allowed=REASONS),
        "position": _safe_value(position, allowed=POSITIONS),
        "rule": _safe_value(rule, allowed=RULES),
    }
    # KeyError here is the intended failure mode of adding a key to
    # ``RECORD_KEYS`` without rendering it above; the other direction is silent
    # — a key added to ``rendered`` alone is never joined and simply never
    # prints.
    return " ".join([FAILURE_EVENT, *(f"{key}={rendered[key]}" for key in RECORD_KEYS)])


def failure_log_path() -> Path:
    """Where the durable records live, derived from the data root on each call.

    The data root has one resolution point,
    :func:`app.storage.database.get_default_data_dir`, and it is read here at the
    point of use: a process that moves the root (the backend test session does)
    writes and reads one place. Nothing in this module is bound at import.
    """

    return Path(database.get_default_data_dir()) / DIAGNOSTICS_DIRNAME / FAILURE_LOG_NAME


def _archive_path(target: Path) -> Path:
    return target.with_name(target.name + ARCHIVE_SUFFIX)


#: Serializes append and rotate inside this process. Across processes the write
#: is one ``O_APPEND`` call for a line far below the atomic-append size, so two
#: writers interleave lines rather than characters; rotation is best effort then.
_WRITE_LOCK = threading.Lock()


def _append_line(line: str) -> None:
    """Append one rendered record, or drop it.

    Never raises. A diagnostics write is not allowed to change the outcome of
    the call being recorded, and it is not allowed to add a second line shape to
    the record stream — so a failure here is silent rather than reported through
    the same logger (the record stream stays greppable by one shape). What was
    lost is visible the next time somebody reads the file.

    Encoding is inside the ``try`` on purpose: the renderer refuses the values
    that would fail to encode, and this is the second line of defence, so a
    future field cannot turn a diagnostics write into the caller's exception.
    Rotation is best effort between processes: if another process replaces the
    file between the size check and ``os.replace``, the ``FileNotFoundError``
    drops this one record while the file it would have rotated stays intact.
    """

    try:
        payload = (line + "\n").encode("utf-8")
        target = failure_log_path()
        with _WRITE_LOCK:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and target.stat().st_size + len(payload) > MAX_FILE_BYTES:
                # One archive: the previous one is replaced, so the bound is
                # MAX_FILE_BYTES * 2 for the life of the installation.
                os.replace(target, _archive_path(target))
            with target.open("ab") as handle:
                handle.write(payload)
    except (OSError, RuntimeError, UnicodeError):
        return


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
    rule: str | None = None,
    finish_reason: str | None = None,
    usage: dict[str, int] | None = None,
    http_status: int | None = None,
) -> str:
    """Log one failed direct call at WARNING, persist the same line, return it."""

    line = failure_record(
        entry=entry,
        model_id=model_id,
        known_model_ids=known_model_ids,
        started_at=started_at,
        ended_at=ended_at,
        elapsed_ms=elapsed_ms,
        reason=reason,
        position=position,
        rule=rule,
        finish_reason=finish_reason,
        usage=usage,
        http_status=http_status,
    )
    logger.warning("%s", line)
    _append_line(line)
    return line


# ---------------------------------------------------------------------------
# The read side — same shape, no writes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FailureLog:
    """What a reader found, in the closed vocabulary of :data:`FILE_STATES`.

    ``records`` are the parsed records, oldest first, at most ``limit`` of them.
    ``skipped_lines`` counts lines that are not a record this module could have
    written: a foreign line, a hand-edited one, or a tail torn by a crash. It is
    reported rather than hidden, because "the file has 3 lines and 2 are
    unreadable" is different information from "the file has 1 line".
    """

    state: str
    records: tuple[dict[str, str], ...]
    skipped_lines: int

    @property
    def ok(self) -> bool:
        return self.state == STATE_OK


def _parse_record_line(line: str) -> dict[str, str] | None:
    """The record this line holds, or ``None`` for a line this module did not write.

    Not a second privacy gate: the writer already refused every value outside a
    closed domain, so the reader only re-checks the shape it owns — the event
    name, then exactly :data:`RECORD_KEYS` once each **and in that order**, with
    values that pass the writer's own :func:`_one_token` and fit in
    :data:`MAX_FIELD_CHARS`. Anything else is a line it cannot attribute, and it
    says so through ``skipped_lines`` instead of guessing at a field order.
    """

    tokens = line.split(" ")
    if (
        not tokens
        or tokens[0] != FAILURE_EVENT
        or len(tokens) != len(RECORD_KEYS) + 1
    ):
        return None
    fields: dict[str, str] = {}
    for key, token in zip(RECORD_KEYS, tokens[1:]):
        name, separator, value = token.partition("=")
        if (
            not separator
            or name != key
            or not value
            or len(value) > MAX_FIELD_CHARS
            or not _one_token(value)
        ):
            return None
        fields[key] = value
    return fields


def read_failure_records(limit: int = DEFAULT_READ_LIMIT) -> FailureLog:
    """Read the retained failures, oldest first.

    Pure read: it never creates the directory or the file, never rotates, never
    repairs a torn line and never migrates the shape. A record written by a
    previous process is exactly what this returns — that is the whole point of
    the sink, and the reason the writer appends the rendered line instead of a
    second serialization of the same facts (one record, one shape, one owner).

    Both the archive and the active file are read, archive first, so the window
    a caller sees is the window the retention policy keeps.
    """

    limit = max(0, int(limit))
    target = failure_log_path()
    paths = [_archive_path(target), target]
    existing = [path for path in paths if path.exists()]
    if not existing:
        return FailureLog(state=STATE_NO_SOURCE, records=(), skipped_lines=0)

    parsed: list[dict[str, str]] = []
    skipped = 0
    total_bytes = 0
    try:
        for path in existing:
            with path.open("rb") as handle:
                raw = handle.read()
            total_bytes += len(raw)
            for line in raw.decode("utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                record = _parse_record_line(line)
                if record is None:
                    skipped += 1
                else:
                    parsed.append(record)
    except OSError:
        return FailureLog(state=STATE_UNREADABLE, records=(), skipped_lines=0)

    kept = tuple(parsed[-limit:]) if limit else ()
    if total_bytes == 0:
        return FailureLog(state=STATE_EMPTY, records=kept, skipped_lines=skipped)
    if not parsed:
        return FailureLog(state=STATE_CORRUPT, records=kept, skipped_lines=skipped)
    return FailureLog(state=STATE_OK, records=kept, skipped_lines=skipped)


__all__ = [
    "ARCHIVE_SUFFIX",
    "CLIENT_ERROR_NAMES",
    "DEFAULT_READ_LIMIT",
    "DIAGNOSTICS_DIRNAME",
    "ENTRIES",
    "FAILURE_EVENT",
    "FAILURE_LOG_NAME",
    "FILE_STATES",
    "FINISH_REASONS",
    "HTTP_STATUS_CODES",
    "MAX_FIELD_CHARS",
    "MAX_FILE_BYTES",
    "CORRECTION_REPLY_POSITIONS",
    "OUT_OF_DOMAIN",
    "POSITIONS",
    "POSITION_CHOICES",
    "POSITION_COMMENTARY_REPLY",
    "POSITION_CONTENT",
    "POSITION_CORRECTION_APPROACH",
    "POSITION_CORRECTION_CAUSE",
    "POSITION_CORRECTION_CORRECTION",
    "POSITION_CORRECTION_REPLY",
    "POSITION_CORRECTION_TRANSFER",
    "POSITION_HTTP",
    "POSITION_MESSAGE",
    "POSITION_REQUEST",
    "POSITION_RESPONSE",
    "REASONS",
    "REPLY_REJECTION_POSITIONS",
    "RECORD_KEYS",
    "RULES",
    "RULE_CORRECTION_APPROACH_INVALID",
    "RULE_CORRECTION_APPROACH_MISMATCH",
    "RULE_CORRECTION_CAUSE_INVALID",
    "RULE_CORRECTION_EMPTY",
    "RULE_CORRECTION_NOT_JSON",
    "RULE_CORRECTION_STATUS_INVALID",
    "RULE_CORRECTION_TEXT_INVALID",
    "RULE_REPLY_EMPTY",
    "RULE_REPLY_TOO_LONG",
    "RULE_TRANSFER_INVALID",
    "RULE_TRANSFER_KIND_INVALID",
    "RULE_TRANSFER_LABELS_UNBALANCED",
    "RULE_TRANSFER_MISSING",
    "RULE_TRANSFER_MULTIPLE_CHOICE_CORRECT_COUNT",
    "RULE_TRANSFER_MULTIPLE_CHOICE_NO_WRONG_OPTION",
    "RULE_TRANSFER_NOT_OBJECT",
    "RULE_TRANSFER_OPTION_KEY_DUPLICATE",
    "RULE_TRANSFER_OPTION_LABEL_DUPLICATE",
    "RULE_TRANSFER_OPTION_MISSING_FIELD",
    "RULE_TRANSFER_PROMPT_MISSING",
    "RULE_TRANSFER_QUESTION_CONTRACT",
    "RULE_TRANSFER_SHAPE_INVALID",
    "RULE_TRANSFER_SINGLE_CHOICE_CORRECT_COUNT",
    "RULE_TRANSFER_STEM_NOT_INDEPENDENT",
    "RULE_TRANSFER_TOO_FEW_OPTIONS",
    "RULE_TRANSFER_TRUE_FALSE_CORRECT_COUNT",
    "RULE_TRANSFER_TRUE_FALSE_KEYS",
    "RULE_TRANSFER_UNEXPECTED",
    "STATE_CORRUPT",
    "STATE_EMPTY",
    "STATE_NO_SOURCE",
    "STATE_OK",
    "STATE_UNREADABLE",
    "STATUSES",
    "UNKNOWN",
    "USAGE_SOURCES",
    "FailureLog",
    "failure_log_path",
    "failure_record",
    "read_failure_records",
    "record_failure",
]
