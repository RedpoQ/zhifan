"""Read-only source adapters for the three-way hint state contract.

Each function reuses the owner's existing recorded fact: a pack receipt's
``hintUsed``, a challenge response's ``hintUsed``, an Attempt's
``appDeliveryFacts``, a learning observation, a review response or an OpenUI
card observation. Missing fields stay ``unknown``; only an explicit boolean is
turned into ``shown`` or ``not_recorded``. Nothing here writes.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.models.hint_state import (
    HINT_SCOPE_CHALLENGE_SUBMISSION,
    HINT_SCOPE_OPENUI_CARD_SUBMISSION,
    HINT_SCOPE_PRACTICE_PACK_GROUP,
    HINT_SCOPE_REVIEW_RESPONSE,
    HINT_SCOPE_STANDARD_RETRIEVAL_DELIVERY,
    HINT_SCOPE_WORKBENCH_ATTEMPT,
    HINT_SCOPE_WORKBENCH_OBSERVATION,
    HINT_SOURCE_CHALLENGE,
    HINT_SOURCE_OPENUI_CARD,
    HINT_SOURCE_PRACTICE_PACK,
    HINT_SOURCE_REVIEW,
    HINT_SOURCE_STANDARD_RETRIEVAL,
    HINT_SOURCE_WORKBENCH,
    HINT_STATE_NOT_RECORDED,
    HINT_STATE_SHOWN,
    HINT_STATE_UNKNOWN,
    hint_state_from_record,
    hint_state_from_value,
    hint_state_view,
)
from app.services.retrieval_contract import DELIVERY_FACTS
from app.storage.history import learner_observation


def hint_fingerprint_fields(hint_used: bool | None) -> dict[str, object]:
    """Hash fields keeping an omitted hint flag distinct from explicit false."""

    fields: dict[str, object] = {"hintUsed": bool(hint_used)}
    if hint_used is None:
        fields["hintProvided"] = False
    return fields


def practice_pack_hint_state(
    receipt: object,
    *,
    thread_id: str,
    item_id: str,
    pack_id: str | None = None,
) -> dict[str, Any]:
    """Project one pack item receipt scoped to its whole pack group."""

    scope: dict[str, Any] = {
        "kind": HINT_SCOPE_PRACTICE_PACK_GROUP,
        "threadId": thread_id,
        "itemId": item_id,
        "packId": pack_id,
        "groupScoped": True,
        "retroactive": False,
    }
    return hint_state_from_record(
        receipt,
        key="hintUsed",
        source=HINT_SOURCE_PRACTICE_PACK,
        scope=scope,
    )


def challenge_hint_state(
    submission: object,
    *,
    thread_id: str,
    challenge_id: str,
    prompt_id: str,
    response_id: str | None = None,
) -> dict[str, Any]:
    """Project one challenge submission from the response's recorded field."""

    scope = {
        "kind": HINT_SCOPE_CHALLENGE_SUBMISSION,
        "threadId": thread_id,
        "challengeId": challenge_id,
        "promptId": prompt_id,
        "responseId": response_id,
    }
    return hint_state_from_record(
        submission,
        key="hintUsed",
        source=HINT_SOURCE_CHALLENGE,
        scope=scope,
    )


def standard_retrieval_hint_state(
    context: object,
    *,
    question_id: str | None = None,
    attempt_id: str | None = None,
) -> dict[str, Any]:
    """Project an Attempt's frozen app delivery facts for standard retrieval."""

    scope = {
        "kind": HINT_SCOPE_STANDARD_RETRIEVAL_DELIVERY,
        "scope": DELIVERY_FACTS["scope"],
        "questionId": question_id,
        "attemptId": attempt_id,
    }
    if not isinstance(context, Mapping):
        return hint_state_view(
            HINT_STATE_UNKNOWN,
            source=HINT_SOURCE_STANDARD_RETRIEVAL,
            scope=scope,
            reason="attempt_context_missing",
        )
    facts = context.get("appDeliveryFacts")
    valid_facts = (
        isinstance(facts, Mapping)
        and facts.get("version") == DELIVERY_FACTS["version"]
        and facts.get("scope") == DELIVERY_FACTS["scope"]
    )
    if not valid_facts:
        return hint_state_view(
            HINT_STATE_UNKNOWN,
            source=HINT_SOURCE_STANDARD_RETRIEVAL,
            scope=scope,
            reason="delivery_facts_missing",
        )
    exposure = facts.get("answerExposure")
    if exposure == "exposed_before_submission":
        return hint_state_view(
            HINT_STATE_UNKNOWN,
            source=HINT_SOURCE_STANDARD_RETRIEVAL,
            scope=scope,
            reason="answer_exposed_before_submission",
        )
    assistance = facts.get("assistance")
    if assistance == "hint":
        state = HINT_STATE_SHOWN
    elif assistance == "none":
        state = HINT_STATE_NOT_RECORDED
    else:
        return hint_state_view(
            HINT_STATE_UNKNOWN,
            source=HINT_SOURCE_STANDARD_RETRIEVAL,
            scope=scope,
            reason="delivery_assistance_unknown",
        )
    return hint_state_view(
        state, source=HINT_SOURCE_STANDARD_RETRIEVAL, scope=scope
    )


def workbench_hint_state(
    observation: object,
    *,
    activity_id: str | None = None,
    observation_id: str | None = None,
) -> dict[str, Any]:
    """Project a workbench observation record's recorded hint boolean."""

    scope = {
        "kind": HINT_SCOPE_WORKBENCH_OBSERVATION,
        "activityId": activity_id,
        "observationId": observation_id,
    }
    if isinstance(observation, Mapping) and observation.get("hintRecorded") is False:
        return hint_state_view(
            HINT_STATE_UNKNOWN,
            source=HINT_SOURCE_WORKBENCH,
            scope=scope,
            reason="hint_not_provided",
        )
    return hint_state_from_record(
        observation,
        key="hintUsed",
        source=HINT_SOURCE_WORKBENCH,
        scope=scope,
    )


def review_hint_state(
    response: object,
    *,
    session_id: str | None = None,
    prompt_id: str | None = None,
    response_id: str | None = None,
) -> dict[str, Any]:
    """Project one review-session response's recorded hint boolean."""

    scope = {
        "kind": HINT_SCOPE_REVIEW_RESPONSE,
        "sessionId": session_id,
        "promptId": prompt_id,
        "responseId": response_id,
    }
    if isinstance(response, Mapping) and response.get("hintRecorded") is False:
        return hint_state_view(
            HINT_STATE_UNKNOWN,
            source=HINT_SOURCE_REVIEW,
            scope=scope,
            reason="hint_not_provided",
        )
    return hint_state_from_record(
        response,
        key="hintUsed",
        source=HINT_SOURCE_REVIEW,
        scope=scope,
    )


def openui_card_hint_state(
    observation: object,
    *,
    artifact_id: str | None = None,
    revision: int | None = None,
    component_id: str | None = None,
    observation_id: str | None = None,
) -> dict[str, Any]:
    """Project one interactive-card observation's recorded hint boolean."""

    scope = {
        "kind": HINT_SCOPE_OPENUI_CARD_SUBMISSION,
        "artifactId": artifact_id,
        "revision": revision,
        "componentId": component_id,
        "observationId": observation_id,
    }
    if isinstance(observation, Mapping) and observation.get("hintRecorded") is False:
        return hint_state_view(
            HINT_STATE_UNKNOWN,
            source=HINT_SOURCE_OPENUI_CARD,
            scope=scope,
            reason="hint_not_provided",
        )
    return hint_state_from_record(
        observation,
        key="hintUsed",
        source=HINT_SOURCE_OPENUI_CARD,
        scope=scope,
    )


def openui_card_observation_hint_state(
    row: Any,
    *,
    artifact_id: str | None,
    revision: int | None,
    component_id: str | None,
    observation_id: str | None,
) -> dict[str, Any]:
    """Project an observation row without turning its unrecorded flag false."""

    recorded = bool(_row_field(row, "hint_recorded"))
    scope = {
        "kind": HINT_SCOPE_OPENUI_CARD_SUBMISSION,
        "artifactId": artifact_id,
        "revision": revision,
        "componentId": component_id,
        "observationId": observation_id,
    }
    if not recorded:
        return hint_state_view(
            HINT_STATE_UNKNOWN,
            source=HINT_SOURCE_OPENUI_CARD,
            scope=scope,
            reason="hint_not_provided",
        )
    return hint_state_from_value(
        bool(row["hint_used"]),
        source=HINT_SOURCE_OPENUI_CARD,
        scope=scope,
    )


def attempt_context_hint_state(
    context: object,
    *,
    question_id: str | None = None,
    attempt_id: str | None = None,
) -> dict[str, Any]:
    """Project one standard answer Attempt's recorded hint fact or delivery facts."""

    if isinstance(context, Mapping) and "appDeliveryFacts" in context:
        return standard_retrieval_hint_state(
            context, question_id=question_id, attempt_id=attempt_id
        )
    scope = {
        "kind": HINT_SCOPE_WORKBENCH_ATTEMPT,
        "questionId": question_id,
        "attemptId": attempt_id,
    }
    if isinstance(context, Mapping) and "hintUsed" in context:
        return hint_state_from_value(
            context["hintUsed"],
            source=HINT_SOURCE_WORKBENCH,
            scope=scope,
        )
    return hint_state_view(
        HINT_STATE_UNKNOWN,
        source=HINT_SOURCE_WORKBENCH,
        scope=scope,
        reason="field_missing",
    )


def hint_obs(
    context: Any,
    question_id: str | None,
    attempt_id: str | None,
) -> dict[str, Any]:
    """The learner observation allowlist plus the Attempt's three-way hint state."""

    observation = learner_observation(context)
    observation["hintState"] = attempt_context_hint_state(
        context, question_id=question_id, attempt_id=attempt_id
    )
    return observation


def _row_field(row: Any, key: str) -> Any:
    try:
        return row[key]
    except (IndexError, KeyError, TypeError):
        return None


def observation_hint_state(row: Any) -> dict[str, object]:
    """Project a learning observation row, keeping an omitted flag unknown."""

    recorded = bool(_row_field(row, "hint_recorded"))
    scope = {
        "kind": HINT_SCOPE_WORKBENCH_OBSERVATION,
        "activityId": str(row["activity_id"]),
        "observationId": str(row["id"]),
    }
    if not recorded:
        return {
            "hintUsed": None,
            "hintState": hint_state_view(
                HINT_STATE_UNKNOWN,
                source=HINT_SOURCE_WORKBENCH,
                scope=scope,
                reason="hint_not_provided",
            ),
        }
    return {
        "hintUsed": bool(row["hint_used"]),
        "hintState": hint_state_from_value(
            bool(row["hint_used"]),
            source=HINT_SOURCE_WORKBENCH,
            scope=scope,
        ),
    }


def review_response_hint_fields(row: Any) -> dict[str, object]:
    """Project a review response row's boolean plus its three-way state."""

    recorded = bool(_row_field(row, "hint_recorded"))
    view = review_hint_state(
        {"hintUsed": bool(row["hint_used"]), "hintRecorded": recorded},
        session_id=str(row["session_id"]),
        prompt_id=row["prompt_id"],
        response_id=str(row["id"]),
    )
    return {
        "hintUsed": bool(row["hint_used"]) if recorded else None,
        "hintState": view,
    }


__all__ = [
    "attempt_context_hint_state",
    "challenge_hint_state",
    "hint_fingerprint_fields",
    "hint_obs",
    "openui_card_observation_hint_state",
    "observation_hint_state",
    "openui_card_hint_state",
    "practice_pack_hint_state",
    "review_hint_state",
    "review_response_hint_fields",
    "standard_retrieval_hint_state",
    "workbench_hint_state",
]
