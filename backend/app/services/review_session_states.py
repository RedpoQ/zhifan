"""Which review-session or schedule states a caller may select when listing (#395, #119).

The rule this module owns is one sentence long: a state selection is applied by
the query **before** the window (``limit``), so 20 newer ``completed`` sessions
(or ``reviewed`` schedules) cannot hide an older ``prepared`` session (or a due
``scheduled`` check). That is why the selection is a validated value passed into
storage rather than a filter applied to the returned rows.

Keeping it here, rather than inline in ``review_session_service``, leaves that
module's registered size ceiling alone while still making the selection
impossible to spell as "no filter by accident": an empty or unknown selection is
refused, never silently widened to every state.
"""
from __future__ import annotations

from collections.abc import Sequence

from app.services.review_session_errors import ReviewSessionError
from app.storage.migrations.m0006_review_sessions import SCHEDULE_STATES, SESSION_STATES


def select_states(states: Sequence[str] | None) -> tuple[str, ...] | None:
    """Validate one state selection; ``None`` means "every state" (legacy list).

    An empty selection is refused instead of reading as "no filter": a caller
    that asked for a subset and got the whole table would believe its filter
    applied when it did not.
    """
    if states is None:
        return None
    requested = tuple(dict.fromkeys(states))
    if not requested:
        raise ReviewSessionError("INVALID_SESSION_STATE", "复习会话状态筛选不能为空。")
    for state in requested:
        if state not in SESSION_STATES:
            raise ReviewSessionError("INVALID_SESSION_STATE", "不支持的复习会话状态。")
    return requested


def select_schedule_states(states: Sequence[str] | None) -> tuple[str, ...] | None:
    """Validate one check-schedule selection; ``None`` means "every state".

    Same contract as :func:`select_states`, for ``review_schedules.state``: a
    desk that asks for ``scheduled`` must not receive ``reviewed`` rows, and an
    empty selection is refused instead of reading as "no filter".
    """
    if states is None:
        return None
    requested = tuple(dict.fromkeys(states))
    if not requested:
        raise ReviewSessionError("INVALID_SCHEDULE_STATE", "检查状态筛选不能为空。")
    for state in requested:
        if state not in SCHEDULE_STATES:
            raise ReviewSessionError("INVALID_SCHEDULE_STATE", "不支持的检查状态。")
    return requested
