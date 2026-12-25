"""What one practice-pack submission writes and what its receipt says.

Split out of ``study_thread_practice_pack`` because these are different jobs, and
because the pack service had no room left for them: it was already at 763 lines
against G11's 800-line ceiling *before* this change, so the split is what created
the headroom. G11 never failed here and did not force this split.

* the **item-level facts** — which options the learner selected, which ones the
  frozen pack calls correct, and what text the attempt recorded — exist for every
  kind, including the kinds that carry no option set;
* the **side effects** a submitted pack item has outside its own tables — one
  learning observation and one FSRS schedule — and the receipt that reports them.

The transaction, the receipt store and the "already submitted" guard stay in
``study_thread_practice_pack``. Nothing here opens or commits a transaction: every
function writes through the caller's connection, so a failure anywhere rolls the
whole submission back.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from app.models.hint_state import HINT_STATE_SHOWN
from app.services import activity_service, fsrs_card_service, release_projection_service
from app.services.hint_state_projection import practice_pack_hint_state
from app.services.study_thread_common import APPLIED, StudyThreadError, load_json
from app.services.study_thread_pack_exposure import hint_exposed_for_pack
from app.services.study_thread_pack_items import PACK_KIND_SHORT_ANSWER
from app.storage.study_thread_repository import (
    list_practice_pack_submission_receipts,
)


def correct_pack_options(item: Mapping[str, Any]) -> list[dict[str, Any]]:
    correct = [option for option in item.get("options") or [] if option["isCorrect"]]
    if not correct:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "题包题目缺少正确答案。", 404)
    return correct


def submission_facts(
    item: Mapping[str, Any],
    *,
    selected_keys: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The selected and correct options of a closed item, checked, or empty.

    A short-answer item has no option set: it returns two empty lists and the
    receipt states its text plus the frozen reference instead.
    """
    if str(item["kind"]) == PACK_KIND_SHORT_ANSWER:
        return [], []
    option_map = {str(option["key"]): option for option in item.get("options") or []}
    if not selected_keys:
        raise StudyThreadError("INVALID_RESPONSE", "题包题目必须提交所选选项。", 422)
    if len(set(selected_keys)) != len(selected_keys):
        raise StudyThreadError("INVALID_RESPONSE", "所选选项不能重复。", 422)
    if any(key not in option_map for key in selected_keys):
        raise StudyThreadError(
            "INVALID_RESPONSE", "所选选项不属于这道题声明的选项。", 422
        )
    return [option_map[key] for key in selected_keys], correct_pack_options(item)


def answered_text(
    item: Mapping[str, Any], *, selected: list[dict[str, Any]], text: str
) -> str:
    """What the learner produced, in the shape its own control collects.

    A closed item's answer is its selected labels (in the pack's own order); a
    short answer is the text the learner typed. One field, so the observation and
    the receipt never disagree about it.
    """
    if str(item["kind"]) == PACK_KIND_SHORT_ANSWER:
        return text
    keys = {str(option["key"]) for option in selected}
    return "\n".join(
        str(option["label"])
        for option in item.get("options") or []
        if str(option["key"]) in keys
    )


def record_observation_in_tx(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    item: Mapping[str, Any] | None = None,
    pack_id: str | None = None,
    selected_label: str,
    hint_used: bool | None,
    idempotency_key: str,
    timestamp: str,
    method: str = "practice_pack_submission",
    extra_details: Mapping[str, Any] | None = None,
) -> str | None:
    """Write one learning observation in the caller's transaction.

    Reuses the activity owner's in-connection entries so the observation, the
    Attempt/weakness and the FSRS schedule commit atomically with the receipt.
    A pack-level observation names the pack as its practice resource; an
    item-level observation names the item's Question and carries its details.
    """
    activity_id = f"activity-pack-{thread_id}"
    if item is None:
        if not pack_id:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "题包缺少标识。", 404)
        resource: dict[str, Any] = {"kind": "practice", "id": str(pack_id)}
        details: dict[str, Any] = {"packId": str(pack_id)}
    else:
        resource = {"kind": "practice", "id": str(item["questionId"])}
        details = {
            "itemId": str(item["itemId"]),
            "questionId": str(item["questionId"]),
            "kind": str(item["kind"]),
            "prompt": str(item["prompt"])[:400],
        }
        if pack_id is not None:
            details["packId"] = pack_id
    if activity_service.get_activity_in_tx(conn, activity_id) is None:
        activity_service.start_activity_in_connection(
            conn,
            activity_kind="practice",
            title="随堂题包练习",
            resources=[resource],
            activity_id=activity_id,
            timestamp=timestamp,
        )
    if isinstance(extra_details, Mapping):
        for key, value in extra_details.items():
            if key not in details:
                details[str(key)] = value
    write = activity_service.record_observation_in_connection(
        conn,
        activity_id=activity_id,
        resource=resource,
        source_type="app_observed",
        method=method,
        dedupe_key=f"pack:{idempotency_key}",
        occurred_at=timestamp,
        hint_used=hint_used,
        body=selected_label,
        details=details,
        timestamp=timestamp,
    )
    return str(write.observation.get("id") or "")


def pack_group_hint_shown(
    conn: sqlite3.Connection, thread_id: str, pack: Mapping[str, Any]
) -> bool:
    """Whether this pack already exposed its hint, by observation or receipt."""
    pack_id = str(pack.get("packId") or "") or None
    if hint_exposed_for_pack(conn, thread_id, pack_id):
        return True
    item_ids = [str(item["itemId"]) for item in pack.get("items") or []]
    for row in list_practice_pack_submission_receipts(
        conn, thread_id=thread_id, item_ids=item_ids
    ):
        result = load_json(row["result_json"], None)
        if not isinstance(result, dict):
            continue
        state = practice_pack_hint_state(
            result,
            thread_id=thread_id,
            item_id=str(result.get("itemId") or ""),
            pack_id=pack_id,
        )
        if state["state"] == HINT_STATE_SHOWN:
            return True
    return False


def submission_observation_details(
    *,
    pack: Mapping[str, Any],
    unit_id: str | None,
    objective_version_id: str | None,
    result: str,
    hint_used: bool | None,
    judged: bool,
) -> dict[str, Any]:
    """The facts a full pack-submission observation states beside its item."""
    return {
        "packId": str(pack.get("packId") or "") or None,
        "result": result,
        "judged": judged,
        "independentMastery": bool(
            judged
            and result == "correct"
            and hint_used is not True
            and _practice_card_id(
                unit_id=unit_id,
                objective_version_id=objective_version_id,
            )
            is not None
        ),
    }


def _practice_card_id(
    *, unit_id: str | None, objective_version_id: str | None
) -> str | None:
    """The release card this target owns, or ``None`` for ordinary practice.

    A Unit and a sealed Objective version each own a card (#577, #718). The
    explainer target (#782) owns none: it is ordinary practice over the thread's
    own explanation, so it is not mastery evidence and must not invent a release
    identity an evidence ledger would have to answer for.
    """

    if unit_id is None and objective_version_id is None:
        return None
    return release_projection_service.practice_card_id(
        learning_unit_id=unit_id, objective_version_id=objective_version_id
    )


def schedule_answer_in_tx(
    conn: sqlite3.Connection,
    *,
    unit_id: str | None,
    objective_version_id: str | None,
    attempt_id: str,
    hint_used: bool,
    replayed: bool,
) -> dict[str, Any]:
    """Schedule this submission on the card its review target owns (#577).

    The pack answers through the release owner, exactly like the standard answer
    path and the study-thread challenge: the same Question therefore writes the
    same card wherever it is answered, and the result/hint -> rating rule (#393)
    is that owner's ``practice_rating``, not a second copy. The card id comes from
    ``release_projection_service.practice_card_id``; this module spells none.

    Two targets, one owner (#718). A Unit pack answers a Question that names that
    Unit, so the release owner resolves the card from the Question itself. An
    Objective pack answers a Question that names no Unit *and no version* — it is a
    practice instrument for the thread's target, not that version's sealed
    Instrument, so its Attempts stay out of the version's Evidence ledger. The
    submission therefore states the Objective target it practises, and the release
    owner schedules that card; the identity and rating rules stay its own.
    """
    card_id = _practice_card_id(
        unit_id=unit_id, objective_version_id=objective_version_id
    )
    if card_id is None:
        return {"cardId": None, "dueAt": None, "state": None, "scheduled": False}
    if objective_version_id is not None:
        release_projection_service.record_objective_practice_in_connection(
            conn,
            attempt_id,
            objective_version_id=objective_version_id,
            hint_used=hint_used,
            replayed=replayed,
        )
    else:
        release_projection_service.record_answer_for_release_in_connection(
            conn,
            attempt_id,
            hint_used=hint_used,
            review_card_id=None,
            replayed=replayed,
        )
    card = fsrs_card_service.get_card_in_connection(conn, card_id)
    if card is None:
        return {"cardId": card_id, "dueAt": None, "state": None, "scheduled": False}
    return {
        "cardId": card_id,
        "dueAt": card.get("due_at"),
        "state": card.get("state"),
        "scheduled": True,
    }


def submission_receipt(
    *,
    item: Mapping[str, Any],
    thread_id: str | None = None,
    pack_id: str | None = None,
    unit_id: str | None,
    objective_version_id: str | None,
    selected: list[dict[str, Any]],
    correct: list[dict[str, Any]],
    answer_text: str,
    result: str,
    hint_used: bool | None,
    weakness_item_id: str | None,
    weakness_evidence: object,
    observation_id: str | None,
    attempt_id: str | None = None,
    review: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """The committed receipt of one item submission.

    A short answer keeps its frozen reference here and nowhere else: before the
    submission the delivered pack carries no ``answer``, and the reference is
    what lets the learner check what they wrote. ``judged`` states the fact the
    ``result`` alone would blur - the text was stored, nothing compared it.

    The scalar ``selectedKey``/``correctKey`` pair is the receipt's projection for
    a single selection; ``selectedKeys``/``correctKeys`` are the full fact. They
    agree for judgment and single choice, and the arrays are what a multiple
    choice item or a short answer reads.
    """
    is_short_answer = str(item["kind"]) == PACK_KIND_SHORT_ANSWER
    return {
        "status": APPLIED,
        "itemId": str(item["itemId"]),
        "packId": pack_id,
        "questionId": str(item["questionId"]),
        "unitId": unit_id,
        "objectiveVersionId": objective_version_id,
        "cardId": _practice_card_id(
            unit_id=unit_id, objective_version_id=objective_version_id
        ),
        "result": result,
        "selectedKey": "\n".join(str(o["key"]) for o in selected),
        "selectedLabel": "\n".join(str(o["label"]) for o in selected),
        "selectedKeys": [str(o["key"]) for o in selected],
        "selectedLabels": [str(o["label"]) for o in selected],
        "correctKey": (
            str(item["answer"])
            if is_short_answer
            else "\n".join(str(o["key"]) for o in correct)
        ),
        "correctLabel": (
            str(item["answer"])
            if is_short_answer
            else "\n".join(str(o["label"]) for o in correct)
        ),
        "correctKeys": [str(o["key"]) for o in correct],
        "correctLabels": [str(o["label"]) for o in correct],
        "correctExplanation": (
            str(item["answer"])
            if is_short_answer
            else "\n".join(str(o["explanation"]) for o in correct)
        ),
        "answerText": answer_text if is_short_answer else "",
        "expectedAnswer": str(item["answer"]) if is_short_answer else "",
        "judged": not is_short_answer,
        "hintUsed": hint_used,
        "hintState": practice_pack_hint_state(
            {"hintUsed": hint_used},
            thread_id=thread_id or "",
            item_id=str(item["itemId"]),
            pack_id=pack_id,
        ),
        "weaknessItemId": weakness_item_id,
        "weaknessEvidence": weakness_evidence,
        "observationId": observation_id,
        "attemptId": attempt_id,
        "noteTakeaway": item.get("noteTakeaway"),
        "wrongOrHint": (result == "wrong" or hint_used is True)
        and not is_short_answer,
        "review": review,
    }
