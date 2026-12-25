"""Coach review and recommendation acceptance routes (#351).

Two commands, both thin: the client's request is validated here, the study-thread
owner reads the saved answer and decides the next step, the Agent owner starts the
run, and the recommendation is accepted through the challenge owner's own slot.

``POST /api/agent/coach-reviews`` returns ``202`` with the run id: the client reads
progress from the existing ``GET /api/agent/runs/{runId}/events``. Every refusal
happens **before** a run or a message exists, so a review that cannot start leaves
the saved answer exactly as it was.

``POST /api/study-threads/{threadId}/coach-recommendations/{recommendationId}/accept``
is idempotent: the second call returns ``already_applied`` with the same target and
the thread's current revision, because the receipt is checked before the version.

``POST .../explain-run`` is the second half of an ``explain_step`` acceptance
(#390): the acceptance commits the prompt, this command sends it. It replays the
run a previous call started instead of sending again, so a failed delivery is
retried by pressing the same button.

Error bodies keep the frozen shape ``{code, message, reason?, details?}``: the
``reason`` is the machine-readable distinction between two refusals that share one
code (``thread_revision_stale`` vs ``active_challenge_conflict``).
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, Field

from app.api import agent_context_request as ctx
from app.services import study_thread_coach_recommendation as coach_recommendation
from app.services import study_thread_coach_review as coach_review
from app.services import study_thread_service
from app.services.agent import coach_explain_dispatch, learning_context
from app.services.agent.run_command import start_conversation_run
from app.services.agent.run_service import AgentError
from app.services.agent.runtime_adapter import RuntimeUnavailable
from app.services.agent.settings_service import REASON_NO_RUNTIME
from app.services.agent.teaching import TeachingMode
from app.services.agent.wiring import AgentServices, AgentUnavailable, get_services
from app.services.study_thread_common import StudyThreadError

router = APIRouter(tags=["coach-review"])

MAX_ID = study_thread_service.MAX_ID_LENGTH

#: The same frozen code → status table the Agent routes use, narrowed to the codes
#: these two commands can produce. An unknown code is a server fault, not a 4xx.
_ERROR_STATUS: dict[str, int] = {
    "RESOURCE_NOT_FOUND": 404,
    "REVISION_CONFLICT": 409,
    "STALE_CONTEXT": 409,
    "CONVERSATION_BUSY": 409,
    "MODEL_NOT_CONFIGURED": 503,
    "MODEL_GENERATION_FAILED": 503,
    "SOURCE_UNAVAILABLE": 503,
    "IDEMPOTENCY_CONFLICT": 409,
}


class _NoRuntime(RuntimeUnavailable):
    """No runtime adapter in this process (``MODEL_NOT_CONFIGURED`` + reason)."""

    detail = {"reason": REASON_NO_RUNTIME}


class SubmissionRefPayload(BaseModel):
    """Which saved answer is being reviewed: identifiers only, never text.

    The two shapes are the client contract's; the study-thread owner refuses
    anything else (``INVALID_STUDY_THREAD_INPUT``) rather than guessing which field
    was meant.
    """

    kind: str = Field(min_length=1, max_length=64)
    itemId: str | None = Field(default=None, max_length=MAX_ID)
    observationId: str | None = Field(default=None, max_length=MAX_ID)
    artifactId: str | None = Field(default=None, max_length=MAX_ID)


class CoachReviewRequest(BaseModel):
    threadId: str = Field(min_length=1, max_length=MAX_ID)
    threadRevision: int = Field(ge=1)
    submissionRef: SubmissionRefPayload
    context: dict[str, object] | None = None


class ExplainRunRequest(BaseModel):
    """Optional learning-context wire shape; only ``centralWorkbench`` is read."""

    context: dict[str, object] | None = None


class CoachReviewResponse(BaseModel):
    runId: str
    conversationId: str
    reviewBasis: str


class AcceptRecommendationRequest(BaseModel):
    expectedThreadRevision: int = Field(ge=1)


class ExplainRunResponse(BaseModel):
    """The run that carries the accepted explain prompt.

    ``status`` distinguishes the send that just happened from the one a previous
    call already made; either way ``runId`` is the same run.
    """

    status: str
    threadId: str
    recommendationId: str
    conversationId: str
    runId: str


def _agent_services() -> AgentServices:
    try:
        return get_services()
    except AgentUnavailable as exc:
        raise _http_error(exc) from exc


def _http_error(exc: AgentError) -> HTTPException:
    """One place that turns a frozen domain code into a status + body."""

    code = getattr(exc, "code", "SOURCE_UNAVAILABLE")
    body: dict[str, Any] = {"code": code, "message": str(exc)}
    body.update(getattr(exc, "detail", {}) or {})
    return HTTPException(status_code=_ERROR_STATUS.get(code, 500), detail=body)


def _thread_error(exc: StudyThreadError) -> HTTPException:
    """The study-thread owner's refusal, with its machine-readable ``reason``."""

    details = dict(exc.details or {})
    body: dict[str, Any] = {"code": exc.code, "message": str(exc)}
    reason = details.get("reason")
    if isinstance(reason, str) and reason:
        body["reason"] = reason
    if details:
        body["details"] = details
    return HTTPException(status_code=exc.status, detail=body)


@router.post("/agent/coach-reviews", response_model=CoachReviewResponse, status_code=202)
def request_coach_review(body: CoachReviewRequest) -> CoachReviewResponse:
    """Start one review run bound to the source thread's own conversation."""

    services = _agent_services()
    adapter = services.runtimes.get(None)
    if adapter is None:
        raise _http_error(
            _NoRuntime(
                "no agent runtime is configured; DSH integration is not authorized yet"
            )
        )
    db_path = services.context.db_path
    try:
        plan = coach_review.plan_review(
            body.threadId,
            thread_revision=body.threadRevision,
            submission_ref=body.submissionRef.model_dump(exclude_none=True),
            recommendation_id=f"recommendation-{uuid4().hex}",
            db_path=db_path,
        )
    except StudyThreadError as exc:
        raise _thread_error(exc) from exc
    try:
        # The thread's own bounded context (task, note, material, learning state)
        # travels with the review, exactly as it does for an ordinary thread run -
        # except its generic saved-answer block: this run sends the *precise*
        # submission block it is reviewing (``coachReview.submissionText``), and two
        # answer blocks would compete for the same "点评依据" role (#355).
        learning = learning_context.resolve_learning_context(
            db_path=db_path,
            study_thread_id=plan.thread_id,
            include_thread_submission=False,
        )
    except AgentError as exc:
        raise _http_error(exc) from exc
    central_extra = ctx.central_workbench_extra(body.context, learning.thread)
    try:
        record = start_conversation_run(
            services=services,
            adapter=adapter,
            conversation_id=plan.conversation_id,
            user_input=plan.request,
            teaching_mode=TeachingMode.GUIDED.value,
            learning=learning,
            thread=learning.thread,
            extra_context={"coachReview": plan.marker, **(central_extra or {})},
            # A provider that is selected but cannot authenticate fails here, not
            # after the run and its message exist: a review the learner cannot act
            # on must leave the saved answer untouched like any other refusal.
            require_auth_ready=True,
        )
    except AgentError as exc:
        # Busy (CONVERSATION_BUSY), no provider (MODEL_NOT_CONFIGURED) and any
        # other refusal leave no run and no message: the saved answer is untouched.
        raise _http_error(exc) from exc
    return CoachReviewResponse(
        runId=record.id,
        conversationId=record.conversation_id,
        reviewBasis=plan.review_basis,
    )


@router.post(
    "/study-threads/{thread_id}/coach-recommendations/{recommendation_id}/accept"
)
def accept_coach_recommendation(
    thread_id: str, recommendation_id: str, body: AcceptRecommendationRequest
) -> dict[str, Any]:
    """Open the recommended next step once; later calls replay the same target."""

    try:
        return coach_recommendation.accept_recommendation(
            thread_id,
            recommendation_id,
            expected_thread_revision=body.expectedThreadRevision,
            db_path=study_thread_service.default_db_path(),
        )
    except StudyThreadError as exc:
        raise _thread_error(exc) from exc


@router.post(
    "/study-threads/{thread_id}/coach-recommendations/{recommendation_id}/explain-run",
    response_model=ExplainRunResponse,
)
def start_coach_explain_run(
    thread_id: str,
    recommendation_id: str,
    body: Annotated[ExplainRunRequest | None, Body()] = None,
) -> ExplainRunResponse:
    """Send the accepted explain prompt once; later calls replay the same run.

    The prompt is the one the acceptance committed; the optional body only carries
    the learner's bounded ``context.centralWorkbench`` snapshot for this thread.
    A refusal happens before a run or a message exists, which is what keeps a
    failed delivery retryable with the same recommendation id.
    """

    services = _agent_services()
    extra_context = ctx.central_workbench_extra(
        body.context if body is not None else None, thread_id=thread_id
    )
    try:
        result = coach_explain_dispatch.dispatch_explain(
            services, thread_id, recommendation_id, extra_context=extra_context
        )
    except StudyThreadError as exc:
        raise _thread_error(exc) from exc
    except (AgentError, RuntimeUnavailable) as exc:
        raise _http_error(exc) from exc
    return ExplainRunResponse(**result)


__all__ = ["router"]
