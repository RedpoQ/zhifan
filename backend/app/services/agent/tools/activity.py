"""``activity.record_external``: store one user-reported external record.

This module owns one handler and one declaration. What it must not do is claim
verification: the learner's words go into ``raw_text`` unchanged, the parsed
number into ``parsed`` and the calendar day into ``occurred_on``; whether the
record counts as evidence is the domain's answer (``user_report`` /
``not_verified``), and this layer says nothing beyond what it stored.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from app.services import activity_service
from app.services.agent.tools.spec import (
    ToolContext,
    ToolGroup,
    ToolResult,
    ToolRisk,
    ToolSpec,
    dispatch_key,
    refuse_argument,
    require_argument,
)

#: ``occurredAt`` is a calendar day, not an instant (contracts §7.5). Only the
#: shape is checked here; whether that day exists is the domain's job.
#:
#: This stays in the handler because the gate cannot express it: ``SCHEMA_KEYWORDS``
#: has no ``pattern``, and an ``enum`` of every day would be a second calendar.
#: The unit test pins that the refusal detail carries no ``rule``, which is how the
#: split stays visible.
_CALENDAR_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _activity_record_external(
    context: ToolContext, arguments: Mapping[str, object]
) -> ToolResult:
    """Store one user-reported external learning record (contracts §7.5)."""
    verbatim = require_argument(arguments, "verbatim")
    occurred_at = require_argument(arguments, "occurredAt")
    if not _CALENDAR_DAY.fullmatch(occurred_at):
        raise refuse_argument(
            "occurredAt",
            "argument 'occurredAt' must be a calendar day (YYYY-MM-DD)",
            "Send 'occurredAt' as YYYY-MM-DD (for example 2026-11-04) and retry.",
        )
    duration = arguments.get("durationMinutes")
    # Declared as an integer with ``minimum: 1`` and enforced by the execution
    # gate; re-deriving that rule here was a second statement of it (§5).
    parsed: dict[str, object] = {} if duration is None else {"durationMinutes": duration}
    write = activity_service.record_external_learning(
        raw_text=verbatim,
        dedupe_key=dispatch_key(context, "activity.record_external"),
        db_path=context.db_path,
        parsed=parsed,
        occurred_on=occurred_at,
    )
    activity = write.activity
    record = write.record
    activity_id = str(activity["id"])
    record_id = str(record["id"])
    return ToolResult(
        payload={"status": write.status, "activity": activity, "record": record},
        resource_ids=(activity_id, record_id),
        # An activity carries no revision counter: the record is identified by
        # its id and dedupe key, so there is no number to report. Reporting one
        # would be a fabricated revision (§7.1 rule 3).
        revisions={},
    )


SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="activity.record_external",
        group=ToolGroup.ACTIVITY,
        risk=ToolRisk.WRITE,
        description="Record learning done outside the app, attributed to user_report.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["verbatim", "occurredAt"],
            "properties": {
                "verbatim": {"type": "string"},
                "occurredAt": {"type": "string"},
                "durationMinutes": {"type": "integer", "minimum": 1},
            },
        },
        handler=_activity_record_external,
        requires_grant=True,
    ),
)

__all__ = ["SPECS"]
