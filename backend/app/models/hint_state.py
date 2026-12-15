"""Three-way hint presence contract shared by every learning surface.

A boolean "hint used" cannot tell an explicit negative record from a record
that never carried the field. The stable states are ``shown`` (a hint was
displayed before the submission), ``not_recorded`` (the surface explicitly
recorded that no hint was used) and ``unknown`` (the source has no recorded
value, such as a legacy row missing the field). Every view also names its
source and scope and states the limits of an in-app hint record.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final, Literal

HintStateName = Literal["shown", "not_recorded", "unknown"]

HINT_STATE_SHOWN: Final[HintStateName] = "shown"
HINT_STATE_NOT_RECORDED: Final[HintStateName] = "not_recorded"
HINT_STATE_UNKNOWN: Final[HintStateName] = "unknown"
HINT_STATES: Final[frozenset[str]] = frozenset(
    {HINT_STATE_SHOWN, HINT_STATE_NOT_RECORDED, HINT_STATE_UNKNOWN}
)
HINT_STATE_LABELS: Final[dict[str, str]] = {
    HINT_STATE_SHOWN: "已展示",
    HINT_STATE_NOT_RECORDED: "明确未记录",
    HINT_STATE_UNKNOWN: "未知",
}

HINT_SOURCE_PRACTICE_PACK: Final = "practice_pack"
HINT_SOURCE_CHALLENGE: Final = "challenge"
HINT_SOURCE_STANDARD_RETRIEVAL: Final = "standard_retrieval"
HINT_SOURCE_WORKBENCH: Final = "workbench"
HINT_SOURCE_REVIEW: Final = "review"
HINT_SOURCE_OPENUI_CARD: Final = "openui_card"
HINT_SOURCES: Final[frozenset[str]] = frozenset(
    {
        HINT_SOURCE_PRACTICE_PACK,
        HINT_SOURCE_CHALLENGE,
        HINT_SOURCE_STANDARD_RETRIEVAL,
        HINT_SOURCE_WORKBENCH,
        HINT_SOURCE_REVIEW,
        HINT_SOURCE_OPENUI_CARD,
    }
)

HINT_SCOPE_PRACTICE_PACK_GROUP: Final = "practice_pack_group"
HINT_SCOPE_CHALLENGE_SUBMISSION: Final = "challenge_submission"
HINT_SCOPE_STANDARD_RETRIEVAL_DELIVERY: Final = "standard_retrieval_delivery"
HINT_SCOPE_WORKBENCH_OBSERVATION: Final = "workbench_observation"
HINT_SCOPE_WORKBENCH_ATTEMPT: Final = "workbench_attempt"
HINT_SCOPE_REVIEW_RESPONSE: Final = "review_response"
HINT_SCOPE_OPENUI_CARD_SUBMISSION: Final = "openui_card_submission"

HINT_LIMITATIONS: Final[tuple[str, ...]] = (
    "in_app_record_only",
    "not_independence_proof",
)


def hint_state_view(
    state: str,
    *,
    source: str,
    scope: Mapping[str, Any],
    reason: str | None = None,
) -> dict[str, Any]:
    """Build one wire view carrying state, label, source, scope and limits."""

    if state not in HINT_STATES:
        state = HINT_STATE_UNKNOWN
    view: dict[str, Any] = {
        "state": state,
        "label": HINT_STATE_LABELS[state],
        "source": source,
        "scope": dict(scope),
        "limitations": list(HINT_LIMITATIONS),
    }
    if reason is not None:
        view["reason"] = reason
    return view


def hint_state_flag(view: object) -> bool | None:
    """The historical boolean only when the view's state was recorded."""

    if not isinstance(view, Mapping):
        return None
    state = view.get("state")
    if state == HINT_STATE_SHOWN:
        return True
    if state == HINT_STATE_NOT_RECORDED:
        return False
    return None


def hint_state_from_value(
    value: object,
    *,
    source: str,
    scope: Mapping[str, Any],
) -> dict[str, Any]:
    """Project one recorded value; only a real bool is a recorded fact."""

    if value is True:
        return hint_state_view(HINT_STATE_SHOWN, source=source, scope=scope)
    if value is False:
        return hint_state_view(HINT_STATE_NOT_RECORDED, source=source, scope=scope)
    return hint_state_view(
        HINT_STATE_UNKNOWN, source=source, scope=scope, reason="value_not_recorded"
    )


def hint_state_from_record(
    record: object,
    *,
    key: str,
    source: str,
    scope: Mapping[str, Any],
) -> dict[str, Any]:
    """Read a stored record without turning a missing field into ``false``."""

    if not isinstance(record, Mapping):
        return hint_state_view(
            HINT_STATE_UNKNOWN, source=source, scope=scope, reason="record_missing"
        )
    if key not in record:
        return hint_state_view(
            HINT_STATE_UNKNOWN, source=source, scope=scope, reason="field_missing"
        )
    return hint_state_from_value(record[key], source=source, scope=scope)


__all__ = [
    "HINT_LIMITATIONS",
    "HINT_SCOPE_CHALLENGE_SUBMISSION",
    "HINT_SCOPE_OPENUI_CARD_SUBMISSION",
    "HINT_SCOPE_PRACTICE_PACK_GROUP",
    "HINT_SCOPE_REVIEW_RESPONSE",
    "HINT_SCOPE_STANDARD_RETRIEVAL_DELIVERY",
    "HINT_SCOPE_WORKBENCH_ATTEMPT",
    "HINT_SCOPE_WORKBENCH_OBSERVATION",
    "HINT_SOURCES",
    "HINT_SOURCE_CHALLENGE",
    "HINT_SOURCE_OPENUI_CARD",
    "HINT_SOURCE_PRACTICE_PACK",
    "HINT_SOURCE_REVIEW",
    "HINT_SOURCE_STANDARD_RETRIEVAL",
    "HINT_SOURCE_WORKBENCH",
    "HINT_STATES",
    "HINT_STATE_LABELS",
    "HINT_STATE_NOT_RECORDED",
    "HINT_STATE_SHOWN",
    "HINT_STATE_UNKNOWN",
    "HintStateName",
    "hint_state_flag",
    "hint_state_from_record",
    "hint_state_from_value",
    "hint_state_view",
]
