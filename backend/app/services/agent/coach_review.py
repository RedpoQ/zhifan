"""The coach-review command marker a run carries, and the recommendation it leaves.

Two facts live here and nowhere else:

* the **run-context marker** (``coachReview``): what the server decided before the
  run started — which thread and revision the review is about, whether the saved
  answer has a formal judgement, and the one next step the coach offers. It is
  built by ``app.services.study_thread_coach_review`` from the thread owner's own
  reads and from the saved submission; a client cannot inject it (the coach-review
  endpoint is the only writer of a run context that contains it, and the plain run
  endpoint copies only the field names it knows).
* the **assistant-message ref** (``kind: coach_recommendation``): the same
  recommendation, projected into the message the run commits. It is attached only
  when the run reached ``completed`` — an interrupted, cancelled or failed review
  never claims a next step the learner was never shown.

This module is pure (no IO, no database, no model). The recommendation's *status*
(``available`` / ``accepted`` / ``expired``) is decided by the study-thread owner
from its committed acceptance receipt, and acceptance itself is a study-thread
command; neither is guessed here.
"""

from __future__ import annotations

from collections.abc import Mapping

from app.services.agent.agent_store import RUN_INPUT_REF_KIND, run_id_from_refs

#: Run-context key. Reserved: a run carrying it is a coach review.
COACH_REVIEW_CONTEXT_KEY = "coachReview"
#: Ref kind written into the assistant message.
RECOMMENDATION_REF_KIND = "coach_recommendation"
#: Ref kind written into the user message of one explain-step delivery.
#:
#: Accepting an ``explain_step`` recommendation commits a receipt, not a send.
#: The send is a separate command, and this ref is the persistent fact that it
#: happened: it names the recommendation and the thread, and the message it sits
#: on is the run command's own ``agent_run_input`` ref, which names the run.
#: A retry therefore finds the run instead of starting a second one.
EXPLAIN_RUN_REF_KIND = "coach_recommendation_explain_run"

#: Recommendation kinds, exactly the client contract's two.
KIND_PRACTICE_QUESTION = "practice_question"
KIND_EXPLAIN_STEP = "explain_step"
RECOMMENDATION_KINDS: frozenset[str] = frozenset(
    {KIND_PRACTICE_QUESTION, KIND_EXPLAIN_STEP}
)

#: Why a review can, cannot yet, or will never quote a verdict.
#:
#: The three are distinct claims and none may stand in for another:
#:
#: ``judged`` - a committed verdict exists and the review quotes it.
#: ``pending_judgement`` - a verdict was *expected* and is not available: the
#:   source has only an observation record, the prompt could not be judged, or the
#:   judgement was refused. Something is still owed, so a reader may wait for it,
#:   or offer a step that confirms the part that was not confirmed.
#: ``not_judged_by_design`` - the question type declares that nothing compares the
#:   answer (``app.models.question_types.OPEN_DISCUSSION``). No verdict will ever
#:   arrive, so waiting is meaningless and there is no unconfirmed step to offer.
BASIS_JUDGED = "judged"
BASIS_PENDING_JUDGEMENT = "pending_judgement"
BASIS_NOT_JUDGED_BY_DESIGN = "not_judged_by_design"
REVIEW_BASES: frozenset[str] = frozenset(
    {BASIS_JUDGED, BASIS_PENDING_JUDGEMENT, BASIS_NOT_JUDGED_BY_DESIGN}
)

#: Source kinds a review may point at.
SOURCE_PRACTICE_ITEM = "practice_pack_item"
SOURCE_OPENUI_OBSERVATION = "openui_observation"
SOURCE_KINDS: frozenset[str] = frozenset(
    {SOURCE_PRACTICE_ITEM, SOURCE_OPENUI_OBSERVATION}
)

MAX_TITLE_LENGTH = 160
MAX_REASON_LENGTH = 600
MAX_EXPLAIN_PROMPT_LENGTH = 600

#: The recommendation fields, in the order they are projected. Deliberately no
#: submission text: the transcript keeps the recommendation, not a second copy of
#: the answer it was written about.
_REF_FIELDS = (
    "recommendationId",
    "threadId",
    "threadRevision",
    "recommendationKind",
    "title",
    "reason",
    "practiceQuestionId",
    "explainPrompt",
)


def _text(value: object, *, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > limit:
        return None
    return text


def _recommendation_core(
    raw: Mapping[str, object],
) -> dict[str, object] | None:
    """The validated recommendation fields shared by the marker and the ref."""

    recommendation_id = _text(raw.get("recommendationId"), limit=200)
    thread_id = _text(raw.get("threadId"), limit=200)
    revision = raw.get("threadRevision")
    kind = raw.get("recommendationKind")
    title = _text(raw.get("title"), limit=MAX_TITLE_LENGTH)
    reason = _text(raw.get("reason"), limit=MAX_REASON_LENGTH)
    if (
        recommendation_id is None
        or thread_id is None
        or isinstance(revision, bool)
        or not isinstance(revision, int)
        or revision < 1
        or kind not in RECOMMENDATION_KINDS
        or title is None
        or reason is None
    ):
        return None
    question_id = _text(raw.get("practiceQuestionId"), limit=200)
    explain_prompt = _text(raw.get("explainPrompt"), limit=MAX_EXPLAIN_PROMPT_LENGTH)
    # Each kind carries exactly the target it needs; a mismatch is a broken
    # record, not something to repair by guessing.
    if kind == KIND_PRACTICE_QUESTION:
        if question_id is None or explain_prompt is not None:
            return None
    elif explain_prompt is None or question_id is not None:
        return None
    return {
        "recommendationId": recommendation_id,
        "threadId": thread_id,
        "threadRevision": revision,
        "recommendationKind": kind,
        "title": title,
        "reason": reason,
        "practiceQuestionId": question_id,
        "explainPrompt": explain_prompt,
    }


def coach_review_marker(
    context: Mapping[str, object] | None,
) -> dict[str, object] | None:
    """The validated ``coachReview`` marker of one run, or ``None``.

    A malformed marker is ``None`` rather than an exception: the message builder
    runs inside the run's terminal commit, where a raise would cost the whole
    transcript. The honest outcome of a marker we cannot read is "no
    recommendation", never a half-built one.
    """

    if not isinstance(context, Mapping):
        return None
    raw = context.get(COACH_REVIEW_CONTEXT_KEY)
    if not isinstance(raw, Mapping):
        return None
    core = _recommendation_core(raw)
    basis = raw.get("reviewBasis")
    source_kind = raw.get("sourceKind")
    if core is None or basis not in REVIEW_BASES or source_kind not in SOURCE_KINDS:
        return None
    return {**core, "reviewBasis": basis, "sourceKind": source_kind}


def recommendation_ref(
    context: Mapping[str, object] | None, *, run_state: str
) -> dict[str, object] | None:
    """The ref this run's assistant message carries, or ``None``.

    Only a ``completed`` run may leave a recommendation: a cancelled, interrupted
    or failed review produced no answer, so offering its next step would be a plan
    the learner never saw generated.
    """

    if run_state != "completed":
        return None
    marker = coach_review_marker(context)
    if marker is None:
        return None
    ref: dict[str, object] = {"kind": RECOMMENDATION_REF_KIND}
    for field in _REF_FIELDS:
        value = marker.get(field)
        if value is not None:
            ref[field] = value
    return ref


def explain_run_ref(
    *, recommendation_id: str, thread_id: str
) -> dict[str, object]:
    """The ref that makes one explain delivery a durable fact.

    Built by the dispatch command and written with the run's own user message in
    one write, so the send and its identity cannot disagree.
    """

    return {
        "kind": EXPLAIN_RUN_REF_KIND,
        "recommendationId": recommendation_id,
        "threadId": thread_id,
    }


def recommendation_fields(
    ref: Mapping[str, object] | None,
) -> dict[str, object] | None:
    """One stored ref as the client's recommendation fields (without ``status``)."""

    if not isinstance(ref, Mapping) or ref.get("kind") != RECOMMENDATION_REF_KIND:
        return None
    core = _recommendation_core(ref)
    if core is None:
        return None
    return {
        "recommendationId": core["recommendationId"],
        "threadId": core["threadId"],
        "threadRevision": core["threadRevision"],
        "kind": core["recommendationKind"],
        "title": core["title"],
        "reason": core["reason"],
    }


__all__ = [
    "BASIS_JUDGED",
    "BASIS_NOT_JUDGED_BY_DESIGN",
    "BASIS_PENDING_JUDGEMENT",
    "COACH_REVIEW_CONTEXT_KEY",
    "EXPLAIN_RUN_REF_KIND",
    "KIND_EXPLAIN_STEP",
    "KIND_PRACTICE_QUESTION",
    "MAX_EXPLAIN_PROMPT_LENGTH",
    "MAX_REASON_LENGTH",
    "MAX_TITLE_LENGTH",
    "RECOMMENDATION_KINDS",
    "RECOMMENDATION_REF_KIND",
    "REVIEW_BASES",
    "RUN_INPUT_REF_KIND",
    "SOURCE_KINDS",
    "SOURCE_OPENUI_OBSERVATION",
    "SOURCE_PRACTICE_ITEM",
    "coach_review_marker",
    "explain_run_ref",
    "recommendation_fields",
    "recommendation_ref",
    "run_id_from_refs",
]
