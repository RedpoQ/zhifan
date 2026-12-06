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
* **nothing secret, nothing long.** Every value is an identifier or a number, so
  a prompt, a reply body, a URL query or a credential has no path into the
  record.
"""

from __future__ import annotations

import logging
from datetime import datetime

logger = logging.getLogger(__name__)

#: Event name of one failed provider attempt.
FAILURE_EVENT = "provider_call"

#: Printed where a field does not apply, so the shape never changes.
UNKNOWN = "-"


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
    """The record line. Pure, so a test can assert it without a log handler."""

    tokens = usage or {}
    http = UNKNOWN if http_status is None else str(http_status)
    return " ".join(
        (
            FAILURE_EVENT,
            "status=error",
            f"entry={entry}",
            f"model_id={model_id}",
            f"started_at={started_at.isoformat(timespec='milliseconds')}",
            f"ended_at={ended_at.isoformat(timespec='milliseconds')}",
            f"elapsed_ms={elapsed_ms}",
            f"http_status={http}",
            f"finish_reason={finish_reason or UNKNOWN}",
            f"usage_source={'provider' if tokens else 'unknown'}",
            f"prompt_tokens={tokens.get('prompt_tokens', UNKNOWN)}",
            f"completion_tokens={tokens.get('completion_tokens', UNKNOWN)}",
            f"total_tokens={tokens.get('total_tokens', UNKNOWN)}",
            f"reason={reason}",
            f"position={position}",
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


__all__ = ["FAILURE_EVENT", "UNKNOWN", "failure_record", "record_failure"]
