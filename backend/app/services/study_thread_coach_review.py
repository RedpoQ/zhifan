"""Read back one saved answer and plan the coach review that follows it (#351).

The command's whole job before any write is *evidence*: prove that the answer the
client points at is this thread's own, read the facts that were saved with it, and
decide the one next step the coach will offer. Everything here is a read, and the
order is the contract:

1. the thread exists and its revision is the one the client acted on
   (``thread_revision_stale``) — a review of an older thread would describe a
   different task than the one on screen;
2. the submission belongs to this thread. ``practice_pack_item`` is resolved
   through the thread's own submission receipt (the itemId is scoped by thread by
   construction); ``openui_observation`` is resolved through the observation and
   the card it came from, and the card's run must belong to the thread's bound
   conversation. Anything else is ``submission_not_in_thread`` (404);
3. the facts travel with the review: prompt, options, the answer given, the
   verdict saved with it and whether a hint was used. A source with a committed
   verdict is ``judged``. A source whose verdict is *owed* (an OpenUI observation
   with no judgeable text, an unjudgeable prompt, a refused judgement) is reported
   as ``pending_judgement`` — never as a verdict we would have to invent. A source
   whose question type declares that nothing compares the answer (``open
   discussion``) is ``not_judged_by_design``: no verdict will ever arrive, so it
   must not read like one that is still coming;
4. the recommendation is chosen here, on the server, from the thread's own
   judgeable questions in the source unit, excluding the question just answered.
   No candidate means the honest next step is ``explain_step``: explain one step
   of the original answer.

Nothing in this module writes. The run is created by the caller after every check
above passed, so a refused review leaves the saved answer exactly as it was.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.models.choice_criterion import (
    choice_instrument,
    display_verdict_texts,
    instrument_metadata,
)
from app.models.hint_state import HINT_STATE_SHOWN, hint_state_flag
from app.models.question_types import counts_toward_review
from app.services import study_thread_challenge_projection as challenge_projection
from app.services.agent import coach_review
from app.services.artifact_followup_service import has_linked_openui_response
from app.services.artifact_service import OPENUI_SUBMISSION_METHOD
from app.services.hint_state_projection import (
    openui_card_hint_state,
    practice_pack_hint_state,
)
from app.services.study_thread_challenge_answer import JUDGED_RESULTS
from app.services.study_thread_common import (
    StudyThreadError,
    load_json,
    readable_thread_connection,
    require_id,
    require_revision,
    require_thread,
    revision_conflict,
)
from app.services.study_thread_review_rendering import (
    MAX_ANSWER_CHARS,
    MAX_EXPLANATION_CHARS,
    MAX_OPTIONS_CHARS,
    MAX_PROMPT_CHARS,
    clip,
    excerpt,
    render_facts,
    render_options,
    verdict_line,
)
from app.storage.activity_repository import get_observation
from app.storage.agent_repository import get_run as get_agent_run
from app.storage.artifact_repository import get_archived_revision, get_artifact
from app.storage.repositories import (
    get_answer_attempt,
    get_answer_attempt_idempotency,
    get_question,
)
from app.storage.study_thread_repository import list_practice_pack_submission_receipts

REASON_THREAD_REVISION_STALE = "thread_revision_stale"
REASON_SUBMISSION_NOT_IN_THREAD = "submission_not_in_thread"

REVIEW_REQUEST = (
    "请基于我这次已保存的作答给点评：先指出具体错在哪一步以及错因类型"
    "（漏了哪个前提、混淆了哪条边界、用错了哪条规则），再给出纠正；"
    "把已记录的原始作答、系统判定与你的教学归因分开表述，"
    "不要把判分规则直接说成学习者的认知缺陷；"
    "如果我答错了，再说明下面那道新情境的迁移题在检验什么；"
    "同一个点连续两次答错时，换一种讲法，不要原样重复上一次的说法。"
)

#: What the coach is told about a card whose question is an open discussion prompt.
#: The card is *bound* (its question is stored and named), so "no verdict" here is
#: a declared property of the question type, not a missing binding that would read
#: as a defect to fix. Nothing is scheduled for review, and the review must not
#: pretend a judgement was expected and lost.
OPEN_DISCUSSION_VERDICT_NOTE = (
    "这是一道开放讨论题：它没有判定标准，本来就不计入复习，只按作答内容讨论。"
)

_PRACTICE_ITEM = coach_review.SOURCE_PRACTICE_ITEM
_OPENUI = coach_review.SOURCE_OPENUI_OBSERVATION


@dataclass(frozen=True, slots=True)
class CoachReviewPlan:
    """Everything the coach-review command hands to run creation.

    ``marker`` is the trusted run context (``coachReview``); ``submission_text``
    is the data section the prompt renders; ``request`` is the message the learner
    sees and the question the model answers.
    """

    thread_id: str
    thread_revision: int
    conversation_id: str | None
    source_kind: str
    review_basis: str
    submission_text: str
    request: str
    marker: dict[str, object]


def plan_review(
    thread_id: str,
    *,
    thread_revision: int,
    submission_ref: Mapping[str, Any] | None,
    recommendation_id: str,
    db_path: Path | str,
) -> CoachReviewPlan:
    """Read the source answer and decide the next step. Writes nothing."""

    identifier = require_id(thread_id, what="学习线程标识")
    expected = require_revision(thread_revision, field="threadRevision")
    recommendation = require_id(recommendation_id, what="建议标识")
    source_kind, source_ref = _require_submission_ref(submission_ref)

    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, identifier)
        if int(thread["revision"]) != expected:
            stale = revision_conflict(thread)
            stale.details["reason"] = REASON_THREAD_REVISION_STALE
            raise stale
        facts = (
            _practice_item_facts(conn, thread, source_ref)
            if source_kind == _PRACTICE_ITEM
            else _observation_facts(conn, thread, source_ref)
        )
        recommendation_payload = _choose_recommendation(
            conn,
            thread,
            facts=facts,
            recommendation_id=recommendation,
            source_kind=source_kind,
            db_path=db_path,
        )
    marker = {
        "recommendationId": recommendation,
        "threadId": str(thread["id"]),
        "threadRevision": int(thread["revision"]),
        "reviewBasis": facts["reviewBasis"],
        "sourceKind": source_kind,
        "submissionText": facts["submissionText"],
        **recommendation_payload,
    }
    return CoachReviewPlan(
        thread_id=str(thread["id"]),
        thread_revision=int(thread["revision"]),
        conversation_id=thread["conversation_id"],
        source_kind=source_kind,
        review_basis=str(facts["reviewBasis"]),
        submission_text=str(facts["submissionText"]),
        request=REVIEW_REQUEST,
        marker=marker,
    )


# ---------------------------------------------------------------------------
# Source shapes
# ---------------------------------------------------------------------------


def _require_submission_ref(
    submission_ref: Mapping[str, Any] | None,
) -> tuple[str, dict[str, str]]:
    """The client's reference, normalised, or a stated refusal.

    Only the two documented shapes are accepted. A reference is identifiers and
    nothing else: text (a prompt, an answer, a verdict) never travels this way.
    """

    if not isinstance(submission_ref, Mapping):
        raise StudyThreadError(
            "INVALID_STUDY_THREAD_INPUT", "缺少作答引用。", 422
        )
    kind = submission_ref.get("kind")
    if kind == _PRACTICE_ITEM:
        return _PRACTICE_ITEM, {
            "itemId": require_id(submission_ref.get("itemId"), what="题包题目标识")
        }
    if kind == _OPENUI:
        return _OPENUI, {
            "observationId": require_id(
                submission_ref.get("observationId"), what="观察记录标识"
            ),
            "artifactId": require_id(submission_ref.get("artifactId"), what="交互内容标识"),
        }
    raise StudyThreadError(
        "INVALID_STUDY_THREAD_INPUT",
        "不支持的作答来源，只接受题包题目或 OpenUI 观察记录。",
        422,
    )


def _not_in_thread(what: str) -> StudyThreadError:
    return StudyThreadError(
        "RESOURCE_NOT_FOUND",
        f"{what}不属于当前学习线程，无法在这个线程里点评。",
        404,
        details={"reason": REASON_SUBMISSION_NOT_IN_THREAD},
    )


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------

SHORT_ANSWER_NOT_JUDGED_VERDICT = (
    "这道简答题没有自动判定：应用只保存了你的作答，没有比较它，也没有通过与未通过。"
)


def _practice_item_facts(
    conn: sqlite3.Connection, thread: sqlite3.Row, source_ref: Mapping[str, str]
) -> dict[str, Any]:
    """The saved submission receipt of one pack item, as it was judged.

    The receipt is scoped by ``thread_id``, so an item id from another thread
    simply has no receipt here — which is exactly the refusal we want, without a
    second ownership rule to keep in step.

    A closed item was judged at submit time; a short answer was not. The receipt
    carries both facts (``judged`` and the item's own ``answerText``), and the
    question type agrees (``open_discussion`` is the declared "nothing compares
    this"). Reading the receipt as a verdict anyway would invent a pass for the
    one kind whose whole point is that no verdict exists.
    """

    item_id = source_ref["itemId"]
    rows = list_practice_pack_submission_receipts(
        conn, thread_id=str(thread["id"]), item_ids=[item_id]
    )
    if not rows:
        raise _not_in_thread("这次题包作答")
    payload: dict[str, Any] = {}
    for row in rows:
        # Newest receipt wins: a re-generated pack version may reuse the id shape,
        # and the receipt is append-only.
        candidate = load_json(row["result_json"], None)
        if isinstance(candidate, dict) and candidate.get("itemId") == item_id:
            payload = candidate
    if not payload:
        raise _not_in_thread("这次题包作答")

    question = get_question(conn, str(payload.get("questionId") or ""))
    if question is None:
        raise _not_in_thread("这次题包作答")
    instrument = choice_instrument(question)
    options = (
        instrument_metadata(instrument)["options"] if instrument is not None else []
    )
    judged = bool(payload.get("judged", True)) and counts_toward_review(
        str(question["type"] or "")
    )
    answer_text = str(
        payload.get("answerText")
        or payload.get("selectedLabel")
        or payload.get("selectedKey")
        or ""
    )
    if judged:
        verdict = verdict_line(
            result=str(payload.get("result") or ""),
            correct_label=str(payload.get("correctLabel") or ""),
            explanation=str(payload.get("correctExplanation") or ""),
        )
    else:
        reference = str(payload.get("expectedAnswer") or "").strip()
        verdict = SHORT_ANSWER_NOT_JUDGED_VERDICT + (
            f"参考要点：{clip(reference, MAX_EXPLANATION_CHARS)}" if reference else ""
        )
    review_basis = (
        coach_review.BASIS_JUDGED
        if judged
        else coach_review.BASIS_NOT_JUDGED_BY_DESIGN
    )
    hint_state = practice_pack_hint_state(
        payload,
        thread_id=str(thread["id"]),
        item_id=item_id,
        pack_id=str(payload.get("packId") or "") or None,
    )
    submission_text = render_facts(
        thread=thread,
        source_label="普通题包",
        prompt=str(question["stem"] or ""),
        options=render_options(options),
        answer=answer_text,
        verdict=verdict,
        hint_used=hint_state_flag(hint_state),
        review_basis=review_basis,
        hint_state=hint_state,
    )
    return {
        "reviewBasis": review_basis,
        "submissionText": submission_text,
        "questionId": str(payload.get("questionId") or ""),
        "promptExcerpt": excerpt(str(question["stem"] or "")),
        "answerExcerpt": excerpt(answer_text),
        "result": str(payload.get("result") or ""),
        "hintUsed": hint_state_flag(hint_state),
        "hintState": hint_state,
        "artifactTitle": None,
        "componentId": None,
    }


# ---------------------------------------------------------------------------
# OpenUI observation (judged, pending, or not judged by design)
# ---------------------------------------------------------------------------


def read_referenced_submission(
    thread_id: str, observation_id: str, artifact_id: str, *, db_path: Path | str
) -> dict[str, object]:
    """Read this saved answer for an ordinary question; never plan a recommendation."""
    with readable_thread_connection(db_path) as conn:
        ref = {"observationId": observation_id, "artifactId": artifact_id}
        facts = _observation_facts(conn, require_thread(conn, thread_id), ref, exact_reference=True)
    return {
        "observationId": observation_id, "artifactId": artifact_id,
        "observedRevision": facts["observedRevision"], "componentId": facts["componentId"],
        "text": facts["submissionText"],
    }


def _observation_facts(
    conn: sqlite3.Connection, thread: sqlite3.Row, source_ref: Mapping[str, str], *, exact_reference: bool = False
) -> dict[str, Any]:
    """One saved OpenUI submission, verified against the thread's own card.

    Membership is decided by the card, not by the observation: the observation
    names an artifact, and the artifact's run names the conversation. A thread
    review can only point at a card produced in the thread's own conversation.

    The verdict is read, not inferred: an OpenUI submission is judged by
    ``answer_service`` through ``artifact_followup_service``, keyed
    ``openui:<artifactId>:r<revision>:<componentId>``. When that Attempt exists and
    its stored payload names this exact card, revision and component, the review
    basis is ``judged`` and the review quotes that verdict.

    Without such a verdict the basis says *which* absence this is. A question
    whose type declares that nothing compares its answer (``open_discussion``) is
    ``not_judged_by_design``: it never had a verdict to wait for. Anything else
    (no judgeable text, an unjudgeable prompt, a refused judgement, an unbound
    card) is ``pending_judgement``: a verdict was expected and is not there.
    """

    observation_id = source_ref["observationId"]
    artifact_id = source_ref["artifactId"]
    observation = get_observation(conn, observation_id)
    if observation is None:
        raise _not_in_thread("这次 OpenUI 作答")
    if (
        str(observation["resource_kind"]) != "openui"
        or str(observation["resource_id"]) != artifact_id
        or str(observation["method"]) != OPENUI_SUBMISSION_METHOD
    ):
        raise _not_in_thread("这次 OpenUI 作答")

    revision = _observed_revision(observation)
    if exact_reference and not revision:
        raise _not_in_thread("这次 OpenUI 作答")
    artifact = _artifact_at_revision(conn, artifact_id, revision)
    if artifact is None or not _artifact_in_thread(conn, artifact, thread):
        raise _not_in_thread("这次 OpenUI 作答")

    details = load_json(observation["details_json"], {})
    component_id = (
        str(details.get("componentId") or "")
        if isinstance(details, Mapping)
        else ""
    )
    if exact_reference and not has_linked_openui_response(conn, artifact_id, revision, component_id, observation):
        raise _not_in_thread("这次 OpenUI 作答")
    question_id = str(artifact.get("practice_question_id") or "")
    question = None if not question_id else get_question(conn, question_id)
    # One rule, read in two places: the same predicate the review follow-up uses to
    # decide whether an answer can be scheduled decides whether a missing verdict
    # is owed (``pending_judgement``) or was never part of the design.
    open_discussion = question is not None and not counts_toward_review(
        str(question["type"] or "")
    )
    verdict = _openui_verdict(
        conn,
        artifact_id=artifact_id,
        revision=revision,
        component_id=component_id,
        question_id=question_id,
    )
    basis = (
        coach_review.BASIS_JUDGED
        if verdict is not None
        else (
            coach_review.BASIS_NOT_JUDGED_BY_DESIGN
            if open_discussion
            else coach_review.BASIS_PENDING_JUDGEMENT
        )
    )
    body = str(observation["body"] or "")
    instrument = choice_instrument(question) if question is not None else None
    card_prompt, card_options, card_material = _component_view(
        artifact, component_id, include_material=not question_id and revision > 0, require_component=exact_reference
    )
    prompt_text = (
        str(question["stem"] or "")
        if question is not None
        else (card_prompt or f"（卡片组件 {component_id or '未知'}，题面未保存）")
    )
    options_text = (
        render_options(instrument_metadata(instrument)["options"])
        if instrument is not None
        else render_options(card_options)
    )
    hint_state = openui_card_hint_state(
        {"hintUsed": bool(observation["hint_used"])},
        artifact_id=artifact_id,
        revision=revision,
        component_id=component_id,
        observation_id=observation_id,
    )
    submission_text = render_facts(
        thread=None if exact_reference else thread,
        source_label=f"OpenUI 交互内容《{str(artifact['title'] or '').strip()}》",
        prompt=prompt_text,
        card_material=card_material,
        options=options_text,
        answer=body,
        verdict=(
            verdict_line(
                result=str(verdict["result"]),
                correct_label="",
                explanation=str(verdict.get("detail") or ""),
            )
            if verdict is not None
            else (
                OPEN_DISCUSSION_VERDICT_NOTE
                if open_discussion
                else "只有观察记录，没有随作答保存的正式判定；点评只能依据作答内容与提示记录。"
            )
        ),
        hint_used=hint_state_flag(hint_state),
        review_basis=basis,
        hint_state=hint_state,
    )
    return {
        "reviewBasis": basis,
        "submissionText": submission_text,
        "questionId": question_id,
        "promptExcerpt": excerpt(prompt_text),
        "answerExcerpt": excerpt(body),
        "result": "" if verdict is None else str(verdict["result"]),
        "hintUsed": hint_state_flag(hint_state),
        "hintState": hint_state,
        "artifactTitle": str(artifact["title"] or ""),
        "componentId": component_id,
        "observedRevision": revision,
    }


def _observed_revision(observation: sqlite3.Row) -> int:
    """The card revision this submission was made against (``0`` when unstated)."""

    raw = observation["observed_revision"]
    try:
        value = int(str(raw))
    except (TypeError, ValueError):
        return 0
    return max(value, 0)


def _artifact_at_revision(
    conn: sqlite3.Connection, artifact_id: str, revision: int
) -> Mapping[str, Any] | None:
    """The card as it was when the learner answered — never a newer one.

    A submission belongs to the revision the learner actually saw. If that revision
    is gone, falling back to the current one would review the answer against a
    question the learner never had, so it is reported as unreadable instead.
    """

    artifact = get_artifact(conn, artifact_id)
    if artifact is None:
        return None
    if revision <= 0 or int(artifact["revision"]) == revision:
        return artifact
    return get_archived_revision(conn, artifact_id, revision)


def _openui_verdict(
    conn: sqlite3.Connection,
    *,
    artifact_id: str,
    revision: int,
    component_id: str,
    question_id: str,
) -> dict[str, Any] | None:
    """The committed verdict of this exact submission, or ``None``.

    The idempotency key is the submission identity the card's own judge wrote, so
    the read cannot pick up another component's or another revision's Attempt. The
    Attempt's payload is checked against the card before its verdict is quoted: a
    verdict that does not name this artifact, revision and component is not this
    submission's.
    """

    if not question_id or not component_id or revision <= 0:
        return None
    key = f"openui:{artifact_id}:r{revision}:{component_id}"
    row = get_answer_attempt_idempotency(
        conn, question_id=question_id, idempotency_key=key
    )
    if row is None:
        return None
    attempt = get_answer_attempt(conn, str(row["attempt_id"]))
    if attempt is None:
        return None
    payload = load_json(attempt["answer_payload_json"], {})
    if not isinstance(payload, Mapping):
        return None
    if (
        str(payload.get("artifactId") or "") != artifact_id
        or str(payload.get("componentId") or "") != component_id
        or str(payload.get("revision") or "") != str(revision)
        or str(payload.get("source") or "") != "openui"
    ):
        return None
    result = str(attempt["result"] or "")
    if result not in JUDGED_RESULTS:
        # ``unknown`` is the answer service's explicit "nothing was measured".
        return None
    missing = load_json(attempt["missing_points_json"], []) or []
    question = get_question(conn, question_id)
    points, error_reason = display_verdict_texts(
        question,
        missing_points=missing,
        error_reason=attempt["error_reason"],
    )
    detail = "；".join(str(item) for item in points if str(item).strip())
    if not detail and error_reason:
        detail = error_reason
    return {"result": result, "detail": detail, "attemptId": str(attempt["id"])}


def _component_view(
    artifact: Mapping[str, Any], component_id: str, *, include_material: bool, require_component: bool = False
) -> tuple[str | None, list[dict[str, str]], str | None]:
    """Read the referenced control, without treating card prose as a formal question."""
    raw = artifact.get("document_json")
    document = load_json(raw, None) if isinstance(raw, str) else raw
    nodes = document if isinstance(document, list) else None
    if nodes is None and isinstance(document, Mapping):
        candidate = document.get("nodes")
        nodes = candidate if isinstance(candidate, list) else None
    for node in nodes or ():
        if not component_id or not isinstance(node, Mapping) or node.get("id") != component_id:
            continue
        props = node.get("props")
        if not isinstance(props, Mapping):
            break
        prompt = props.get("prompt") or props.get("label") or props.get("title")
        options: list[dict[str, str]] = []
        raw_options = props.get("options")
        if isinstance(raw_options, list):
            for index, entry in enumerate(raw_options, start=1):
                if isinstance(entry, str) and entry.strip():
                    options.append({"key": str(index), "text": entry.strip()})
                elif isinstance(entry, Mapping):
                    text = entry.get("label") or entry.get("text")
                    if isinstance(text, str) and text.strip():
                        options.append(
                            {
                                "key": str(entry.get("key") or index),
                                "text": text.strip(),
                            }
                        )
        return (
            prompt.strip() if isinstance(prompt, str) and prompt.strip() else None,
            options,
            _card_material(nodes, node) if include_material else None,
        )
    if require_component:
        raise _not_in_thread("这次 OpenUI 作答")
    return None, [], None


def _card_material(nodes: list, target: Mapping[str, Any]) -> str | None:
    # Exact two-block exercise: visible prose, then its only answer control.
    # Do not guess which display, hint or question belongs to a larger exercise.
    if (
        len(nodes) != 2 or nodes[1] is not target
        or target.get("component") not in ("choice", "shortAnswer")
    ):
        return None
    display = nodes[0]
    if not isinstance(display, Mapping) or display.get("component") != "markdown":
        return None
    props = display.get("props")
    material = props.get("text") if isinstance(props, Mapping) else None
    if not isinstance(material, str) or not material.strip():
        return None
    # Keep SQL comments, code indentation and table rows intact. A prefix alone
    # can change the exercise, so report an omitted block rather than cropping it.
    if len(material) <= MAX_PROMPT_CHARS:
        quoted = "\n".join("> " + line for line in material.splitlines())
        if len(quoted) <= MAX_PROMPT_CHARS:
            return quoted
    return "（超出长度上限，本次未提供）"


def _artifact_in_thread(
    conn: sqlite3.Connection, artifact: Mapping[str, Any], thread: sqlite3.Row
) -> bool:
    """Does this card belong to the thread's own conversation?"""

    run_id = artifact.get("run_id")
    conversation_id = thread["conversation_id"]
    if not isinstance(run_id, str) or not run_id.strip() or conversation_id is None:
        return False
    run = get_agent_run(conn, run_id)
    if run is None:
        return False
    return str(run["conversation_id"]) == str(conversation_id)


# ---------------------------------------------------------------------------
# The next step
# ---------------------------------------------------------------------------


def _choose_recommendation(
    conn: sqlite3.Connection,
    thread: sqlite3.Row,
    *,
    facts: Mapping[str, Any],
    recommendation_id: str,
    source_kind: str,
    db_path: Path | str,
) -> dict[str, object]:
    """One next step, chosen from the thread's own facts.

    A practice recommendation needs a question this thread may bind: in the
    source unit, judgeable, with a stem, and not the question just answered. When
    there is none, the honest next step is to explain one step of the original
    answer — the learner always has that available.
    """

    candidate = _candidate_question(thread, facts=facts, db_path=db_path)
    if candidate is not None:
        return {
            "recommendationKind": coach_review.KIND_PRACTICE_QUESTION,
            "title": "再做一道同一单元的确认题",
            "reason": _practice_reason(facts),
            "practiceQuestionId": candidate,
            "explainPrompt": None,
        }
    return {
        "recommendationKind": coach_review.KIND_EXPLAIN_STEP,
        "title": "解释这一步的理由",
        "reason": (
            "这个单元暂时没有可换的判定题，先把原题的这一步讲清楚："
            "说明你当时为什么这样答，哪一步最有把握、哪一步最不确定。"
        ),
        "practiceQuestionId": None,
        "explainPrompt": _explain_prompt(facts, source_kind=source_kind),
    }


def _candidate_question(
    thread: sqlite3.Row, *, facts: Mapping[str, Any], db_path: Path | str
) -> str | None:
    """The first question this thread may bind that is not the one just answered."""

    listing = challenge_projection.list_practice_questions(
        str(thread["id"]), db_path=db_path
    )
    if listing.get("sourceStatus") != "ready":
        return None
    answered = str(facts.get("questionId") or "")
    for item in listing.get("questions") or ():
        question_id = str(item.get("questionId") or "")
        if not question_id or question_id == answered:
            continue
        if not item.get("judgeable"):
            continue
        if not str(item.get("stem") or "").strip():
            continue
        return question_id
    return None


def _practice_reason(facts: Mapping[str, Any]) -> str:
    if facts.get("reviewBasis") == coach_review.BASIS_NOT_JUDGED_BY_DESIGN:
        return (
            "这次是按题型不判定的题（开放讨论题或简答题），不计入复习。"
            "换一道同一单元的判定题，把刚才用到的判断独立走一遍。"
        )
    if facts.get("reviewBasis") == coach_review.BASIS_PENDING_JUDGEMENT:
        return (
            "这次提交只有观察记录、没有正式判定。换一道同一单元的标准题，"
            "用一次可判定的作答确认这一步。"
        )
    if facts.get("result") == "wrong":
        return (
            "这次作答没有通过判定。先看上面的错因与纠正，再用这道同一单元的新情境"
            "迁移题确认刚才那一步是否真的会了。"
        )
    if (facts.get("hintState") or {}).get("state") == HINT_STATE_SHOWN:
        return "这次用了提示才完成。换一道同一单元的标准题，不借提示再确认一次。"
    return "这次作答已经通过判定。换一道同一单元的标准题，确认这项判断能独立复现。"


def _explain_prompt(facts: Mapping[str, Any], *, source_kind: str) -> str:
    prompt = str(facts.get("promptExcerpt") or "").strip()
    answer = str(facts.get("answerExcerpt") or "").strip()
    if source_kind == _OPENUI:
        if answer:
            return (
                f"请解释你在这次提交里给出「{answer}」的推理过程："
                "哪一步是确定的，哪一步最不确定？"
            )
        return "请解释你这次提交的推理过程：哪一步是确定的，哪一步最不确定？"
    if prompt and answer:
        return (
            f"请解释你在「{prompt}」这道题里选择「{answer}」的理由，"
            "并说明这一步为什么成立或不成立。"
        )
    if prompt:
        return f"请解释你在「{prompt}」这道题里最不确定的那一步，以及你是怎么判断的。"
    return "请解释这道题里你最不确定的那一步，以及你是怎么判断的。"


def submission_text_for_prompt(marker: Mapping[str, object] | None) -> str | None:
    """The data section a run's prompt renders, read from its own marker."""

    if not isinstance(marker, Mapping):
        return None
    value = marker.get("submissionText")
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


__all__ = [
    "MAX_ANSWER_CHARS",
    "MAX_OPTIONS_CHARS",
    "MAX_PROMPT_CHARS",
    "REASON_SUBMISSION_NOT_IN_THREAD",
    "REASON_THREAD_REVISION_STALE",
    "REVIEW_REQUEST",
    "CoachReviewPlan",
    "plan_review",
    "read_referenced_submission",
    "submission_text_for_prompt",
]
