"""Read active and historical challenge facts and available practice questions."""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.models.choice_criterion import (
    choice_criterion,
    instrument_from_metadata,
    instrument_metadata,
)
from app.models.question_delivery import learner_text_contract
from app.models.question_types import normalize_question_type
from app.services import note_service, review_session_service
from app.services.hint_state_projection import challenge_hint_state
from app.services.study_thread_challenge_answer import JUDGED_RESULTS
from app.services.study_thread_common import (
    StudyThreadError,
    load_json,
    readable_thread_connection,
    require_id,
    require_thread,
)
from app.services.study_thread_scope import source_status
from app.storage.repositories import get_answer_attempt, list_questions
from app.storage.review_session_repository import get_prompt, list_hints
from app.storage.study_thread_repository import (
    find_challenge_by_prompt,
    get_thread as _get_thread_row,
    list_challenges,
)

NO_RUBRIC_JUDGEMENT: dict[str, Any] = {
    "result": "unknown",
    "source": "not_judged",
    "reason": "no_frozen_rubric",
    "capabilityStatus": "unverified",
}
STRUCTURED_CHALLENGE_ORIGIN_REF = "practice-question:structured:v1"
JUDGEMENT_FIELDS: tuple[str, ...] = (
    "result",
    "source",
    "reason",
    "capabilityStatus",
    "attemptId",
    "weaknessItemId",
    "weaknessEvidence",
    "missingPoints",
    "errorReason",
)


def row_field(row: sqlite3.Row, name: str) -> Any:
    """One column value, or ``None`` for a row read before a later migration."""

    return row[name] if name in row.keys() else None


def challenge_is_answerable(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Whether this challenge really is a question the learner may answer.

    Three shapes say yes: a bound question (a stored Question row is its standard),
    a manual prompt the learner wrote, and a model prompt whose row states the
    structured contract it was generated under (#782). A model challenge written
    by the build that stored whatever non-empty string the model returned has no
    such marker, so it is not a question: its text is as likely a refusal
    sentence as a prompt, and showing it as pending is the invented state this
    answers. Nothing here reads the prompt's prose - a keyword list would make the
    verdict depend on wording rather than on what the writer declared.

    The marker lives in the review prompt row's existing ``origin_ref`` column
    (what produced this prompt), so no schema, table or state had to be invented.
    """

    if row_field(row, "practice_question_id") is not None:
        return True
    if str(row["mode"]) != "model":
        return True
    prompt = get_prompt(conn, str(row["prompt_id"]))
    if prompt is None:
        return False
    return str(row_field(prompt, "origin_ref") or "") == STRUCTURED_CHALLENGE_ORIGIN_REF


def challenge_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    prompt = get_prompt(conn, str(row["prompt_id"]))
    instrument = instrument_from_metadata(
        load_json(row_field(row, "practice_instrument_json"), None)
    )
    return {
        "id": row["id"],
        "threadId": row["thread_id"],
        "reviewSessionId": row["review_session_id"],
        "promptId": row["prompt_id"],
        "promptBody": None if prompt is None else prompt["body"],
        "interaction": None if prompt is None else prompt["interaction"],
        "origin": None if prompt is None else prompt["origin"],
        "mode": row["mode"],
        "state": row["state"],
        "targetSource": load_json(row["target_source_json"], None),
        "answerable": challenge_is_answerable(conn, row),
        # The frozen pre-answer binding: which stored question this challenge
        # exercises and the option set the learner was shown. Options only - the
        # correct keys never leave the server before the answer is saved.
        "practiceQuestionId": row_field(row, "practice_question_id"),
        "practiceChoice": (
            None if instrument is None else instrument_metadata(instrument)
        ),
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _judgement_for(challenge: sqlite3.Row) -> dict[str, Any]:
    """The formal judgement this saved challenge can honestly carry.

    One function for the submit receipt, ``GET …/challenges/{id}``, the bundle's
    ``latestSubmission`` and the HTML/OpenUI export: they all read the verdict
    that was written *with* the answer instead of re-judging it. A challenge with
    no bound question (or a row saved before the binding existed) keeps the
    honest ``not_judged`` / ``no_frozen_rubric`` answer - the model never writes a
    formal standard.
    """

    stored = load_json(row_field(challenge, "judgement_json"), None)
    if not isinstance(stored, dict):
        return dict(NO_RUBRIC_JUDGEMENT)
    judgement = {field: stored.get(field) for field in JUDGEMENT_FIELDS}
    if judgement["result"] not in JUDGED_RESULTS and judgement["result"] != "unknown":
        return dict(NO_RUBRIC_JUDGEMENT)
    if judgement["source"] not in ("app_judged", "not_judged"):
        return dict(NO_RUBRIC_JUDGEMENT)
    if judgement["source"] == "not_judged" and judgement["result"] != "unknown":
        return dict(NO_RUBRIC_JUDGEMENT)
    if not isinstance(judgement["missingPoints"], list):
        judgement["missingPoints"] = []
    if judgement["source"] == "not_judged":
        judgement["capabilityStatus"] = "unverified"
    elif not judgement["capabilityStatus"]:
        judgement["capabilityStatus"] = (
            "verified" if judgement["result"] in JUDGED_RESULTS else "unverified"
        )
    return judgement


def saved_submission(
    conn: sqlite3.Connection, thread: sqlite3.Row, challenge: sqlite3.Row
) -> dict[str, Any] | None:
    """One saved answer with the facts recorded *with* it (the shared snapshot).

    This is the single projection the submit receipt, ``GET …/challenges/{id}``,
    the bundle's ``latestSubmission`` and the optional model commentary all read.
    ``hintUsed`` is the fact stored on the answer row (hints seen *before* it was
    saved), not "hints that exist now"; the current hint list travels separately.
    """

    prompt_id = str(challenge["prompt_id"])
    prompt = get_prompt(conn, prompt_id)
    session = review_session_service.get_session_in_tx(
        conn, str(challenge["review_session_id"]), include_records=True
    )
    responses = [
        row
        for row in session.get("records", {}).get("responses", [])
        if row["promptId"] == prompt_id
    ]
    if not responses:
        return None
    # Concurrency accepts only the first formal submission; that is the answer.
    response = responses[0]
    hints = [
        {
            "id": row["id"],
            "body": row["body"],
            "level": row["level"],
            "revealedAt": row["revealed_at"],
        }
        for row in list_hints(conn, str(challenge["review_session_id"]))
        if row["prompt_id"] == prompt_id
    ]
    interaction = None if prompt is None else prompt["interaction"]
    judgement = _judgement_for(challenge)
    hint_state = challenge_hint_state(
        response,
        thread_id=str(thread["id"]),
        challenge_id=str(challenge["id"]),
        prompt_id=prompt_id,
        response_id=str(response["id"]),
    )
    # 选项集与所选 key 都取自「冻结绑定 + 同一条作答」：页面事实、OpenUI 卡片和
    # 单页 HTML 导出读同一份投影，不在任何一侧重新推导选项。
    frozen_choice = instrument_from_metadata(
        load_json(row_field(challenge, "practice_instrument_json"), None)
    )
    return {
        "threadId": thread["id"],
        "challengeId": challenge["id"],
        "reviewSessionId": challenge["review_session_id"],
        "promptId": prompt_id,
        "promptBody": None if prompt is None else prompt["body"],
        "interaction": interaction,
        "challengeState": challenge["state"],
        "submittedAt": response["occurredAt"],
        "response": response,
        "answerText": response["body"],
        "responseId": response["id"],
        "hintUsed": response.get("hintUsed", None),
        "hintState": hint_state,
        "hints": hints,
        "formalJudgement": judgement,
        "practiceChoice": (
            None if frozen_choice is None else instrument_metadata(frozen_choice)
        ),
        "selectedOptionKeys": _recorded_option_keys(conn, judgement),
        # Only commentary attached to *this* saved answer; a stale feedback on an
        # earlier answer of the same prompt can never be shown as this one's.
        "feedbacks": list(response.get("feedbacks") or ()),
    }


def _recorded_option_keys(
    conn: sqlite3.Connection, judgement: Mapping[str, Any]
) -> list[str] | None:
    """The option keys recorded *with* this answer, or ``None`` for free text.

    The keys live in the Attempt payload written by the Answer owner; the
    judgement only carries its id. A row saved before the binding existed has no
    attempt (or no keys) and stays ``None`` rather than guessing from the text.
    """

    attempt_id = judgement.get("attemptId")
    if not isinstance(attempt_id, str) or not attempt_id.strip():
        return None
    attempt = get_answer_attempt(conn, attempt_id.strip())
    if attempt is None:
        return None
    payload = load_json(row_field(attempt, "answer_payload_json"), None)
    if not isinstance(payload, Mapping):
        return None
    raw = payload.get("selectedOptionKeys")
    if not isinstance(raw, list):
        return None
    keys = [item.strip() for item in raw if isinstance(item, str) and item.strip()]
    return keys or None


def latest_submission(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> dict[str, Any] | None:
    """The thread's most recent saved answer, so a reload restores the snapshot."""

    for challenge in list_challenges(conn, str(thread["id"])):
        snapshot = saved_submission(conn, thread, challenge)
        if snapshot is not None:
            return snapshot
    return None


def get_challenge_submission(
    thread_id: str, prompt_id: str, *, db_path: Path | str
) -> dict[str, Any]:
    """Read-only copy of one saved challenge answer: the shared answer snapshot.

    ``submit`` returns the same shape, ``GET …/challenges/{prompt_id}`` serves it
    again, the bundle carries the newest one as ``latestSubmission`` and the model
    commentary is written against its ``responseId``. That is what lets the
    workspace UI, the OpenUI card and the exported HTML read one snapshot instead
    of three re-derivations. It never writes and never calls a model.
    """
    identifier = require_id(thread_id, what="学习线程标识")
    prompt = require_id(prompt_id, what="题目标识")
    with readable_thread_connection(db_path) as conn:
        thread = _get_thread_row(conn, identifier)
        if thread is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "学习线程不存在。", 404)
        challenge = find_challenge_by_prompt(conn, identifier, prompt)
        if challenge is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "该线程没有这道演练题。", 404)
        snapshot = saved_submission(conn, thread, challenge)
        if snapshot is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "这道题还没有已保存的作答。", 404)
        note = (
            None
            if thread["note_id"] is None
            else note_service.get_note_in_tx(conn, str(thread["note_id"]))
        )
        snapshot["workspaceContext"] = {
            "threadRevision": int(thread["revision"]),
            "noteId": None if note is None else note["id"],
            "noteRevision": None if note is None else note["revision"],
            "sourceRef": load_json(thread["source_json"], None),
        }
        return snapshot


def list_practice_questions(thread_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """The stored standards this thread may bind, read-only.

    A thread can only bind a question from the learning unit it was opened
    against, so the list is scoped by the thread's own source pointer. Each row
    ships pre-answer facts only - the stem, the interaction mode and the declared
    options - never a correct key. ``judgeable`` says honestly whether a formal
    verdict exists at all; a question without a usable criterion is still listed
    (the learner may want the prompt) but can only be recorded, not scored.
    """

    identifier = require_id(thread_id, what="学习线程标识")
    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, identifier)
        source = load_json(thread["source_json"], None)
        unit_id = None if source is None else source.get("learningUnitId")
        if unit_id is None:
            return {
                "threadId": identifier,
                "threadRevision": int(thread["revision"]),
                "learningUnitId": None,
                "sourceStatus": "none",
                "reason": "thread_has_no_source_unit",
                "questions": [],
            }
        status, detail = source_status(conn, source)
        if status != "ready":
            return {
                "threadId": identifier,
                "threadRevision": int(thread["revision"]),
                "learningUnitId": str(unit_id),
                "sourceStatus": status,
                "reason": status,
                "detail": detail,
                "questions": [],
            }
        rows = list_questions(conn, str(unit_id))

    questions: list[dict[str, Any]] = []
    for row in rows:
        criterion = choice_criterion(row)
        instrument = None if criterion is None else criterion.instrument
        contract = learner_text_contract(row)
        judgeable = instrument is not None or contract is not None
        questions.append(
            {
                "questionId": row["id"],
                "stem": str(row["stem"] or ""),
                "questionType": normalize_question_type(row["type"]),
                "interactionMode": (
                    instrument.interaction_mode if instrument is not None else "text"
                ),
                "options": (
                    []
                    if instrument is None
                    else instrument_metadata(instrument)["options"]
                ),
                "judgeable": judgeable,
                "reason": None if judgeable else "no_frozen_rubric",
            }
        )
    return {
        "threadId": identifier,
        "threadRevision": int(thread["revision"]),
        "learningUnitId": str(unit_id),
        "sourceStatus": status,
        "reason": None,
        "questions": questions,
    }
