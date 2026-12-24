"""Thin API for study threads (G10: validation → service → error mapping).

No route here imports ``app.storage``, holds a transaction or writes SQL. Reads
are pure; every write carries an ``idempotencyKey``. Nested state shapes follow
the handoff contract: ``artifactNoteState`` and ``sourceState`` are objects with
``status`` plus the current object, and a free-text challenge reports
``formalJudgement`` instead of inventing a score.

``sourceRef`` is one of three starting points, and the service owner validates
which: a document range (``documentId`` + ``learningUnitId``, optional
``chunkId`` / ``contentRevisionId``), a conversation context
(``conversationId``), or ``null``. This layer only passes the object through, so
an unknown, empty or mixed shape is refused by ``study_thread_scope`` with
``INVALID_SOURCE_REF`` rather than guessed here.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.api.objectives import INVALID_OBJECTIVE
from app.models.schemas import CreateObjectiveRequest
from app.services import (
    learning_workspace_projection as workspace_projection,
    learning_workspace_service as workspace,
    practice_pack_session_service as pack_sessions,
    study_thread_bootstrap,
    study_thread_challenge as challenge,
    study_thread_challenge_projection as challenge_projection,
    study_thread_continuity as continuity,
    study_thread_entry_reads,
    study_thread_objective,
    study_thread_pack_coach_reveal as coach_reveal,
    study_thread_pack_hint_exposure as hint_exposure,
    study_thread_pack_retest_variant as retest_variant,
    study_thread_pack_review_state as review_state,
    study_thread_practice_pack as practice_pack,
    study_thread_service as service,
    study_thread_source_recovery as source_recovery,
    study_thread_title_service as title_service,
)
from app.services.model_access import ModelUnavailable

router = APIRouter(tags=["study-threads"])

MAX_ID = service.MAX_ID_LENGTH
MAX_TITLE = service.MAX_TITLE_LENGTH
MAX_PROBLEM = service.MAX_PROBLEM_LENGTH
MAX_QUOTE = service.MAX_QUOTE_LENGTH
MAX_EVIDENCE = service.MAX_EVIDENCE_LENGTH
MAX_SUMMARY = service.MAX_SUMMARY_LENGTH
MAX_PROMPT = service.MAX_PROMPT_LENGTH
MAX_ANSWER = service.MAX_ANSWER_LENGTH
MAX_APPEND = service.MAX_NOTE_APPEND_LENGTH


class CreateThreadRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)
    problemStatement: str = Field(min_length=1, max_length=MAX_PROBLEM)
    title: str | None = Field(default=None, max_length=MAX_TITLE)
    # Document range, conversation context or ``null``; the service decides.
    sourceRef: dict[str, Any] | None = None
    noteId: str | None = Field(default=None, max_length=MAX_ID)


class OpenUnitThreadRequest(BaseModel):
    """Open the thread a learning unit already has, else start it.

    Same wire shape as a create, but the server owns the reuse decision: the
    client no longer lists threads and decides to create, which is what let two
    clients open one unit into two threads, notes and conversations.
    """

    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)
    problemStatement: str = Field(min_length=1, max_length=MAX_PROBLEM)
    title: str | None = Field(default=None, max_length=MAX_TITLE)
    # Required by the service: a document range naming one learning unit.
    sourceRef: dict[str, Any] | None = None


class CompressTitleRequest(BaseModel):
    problemStatement: str = Field(min_length=1, max_length=MAX_PROBLEM)


class WorkspaceCandidatesRequest(BaseModel):
    problemStatement: str = Field(min_length=1, max_length=MAX_PROBLEM)
    title: str | None = Field(default=None, max_length=MAX_TITLE)
    sourceRef: dict[str, Any] | None = None
    limit: int = Field(
        default=workspace.DEFAULT_CANDIDATE_LIMIT,
        ge=1,
        le=workspace.MAX_CANDIDATE_LIMIT,
    )


class ConfirmWorkspaceRequest(BaseModel):
    confirmed: bool
    decision: Literal["create", "enter"]
    idempotencyKey: str | None = Field(default=None, max_length=MAX_ID)
    threadId: str | None = Field(default=None, max_length=MAX_ID)
    problemStatement: str | None = Field(default=None, max_length=MAX_PROBLEM)
    title: str | None = Field(default=None, max_length=MAX_TITLE)
    sourceRef: dict[str, Any] | None = None
    noteId: str | None = Field(default=None, max_length=MAX_ID)


class ConceptCandidateSourceInput(BaseModel):
    sourceType: str = Field(min_length=1, max_length=80)
    revision: int | str | None
    locator: dict[str, Any]


class ProposedConceptInput(BaseModel):
    label: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    sources: list[ConceptCandidateSourceInput] = Field(
        default_factory=list, max_length=50
    )
    proposedBy: str | None = Field(default=None, max_length=80)


class ProposedRelationInput(BaseModel):
    fromLabel: str = Field(min_length=1, max_length=200)
    toLabel: str = Field(min_length=1, max_length=200)
    relationType: str | None = Field(default=None, max_length=80)
    expression: str | None = Field(default=None, max_length=500)
    sources: list[ConceptCandidateSourceInput] = Field(
        default_factory=list, max_length=50
    )
    proposedBy: str | None = Field(default=None, max_length=80)


class ConceptCandidatesPreviewRequest(BaseModel):
    proposedConcepts: list[ProposedConceptInput] = Field(
        default_factory=list, max_length=50
    )
    proposedRelations: list[ProposedRelationInput] = Field(
        default_factory=list, max_length=100
    )


class UpdateThreadRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)
    expectedThreadRevision: int = Field(ge=1)
    title: str | None = Field(default=None, max_length=MAX_TITLE)
    problemStatement: str | None = Field(default=None, max_length=MAX_PROBLEM)
    # Rebinding the starting point never moves the thread's own conversation.
    sourceRef: dict[str, Any] | None = None
    noteId: str | None = Field(default=None, max_length=MAX_ID)
    checkpointSummary: str | None = Field(default=None, max_length=MAX_SUMMARY)
    nextAction: str | None = Field(default=None, max_length=MAX_SUMMARY)


class CheckpointNoteRequest(BaseModel):
    confirmed: bool
    expectedRevision: int = Field(ge=1)
    appendMarkdown: str = Field(min_length=1, max_length=MAX_APPEND)


class AppendCheckpointRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)
    expectedThreadRevision: int = Field(ge=1)
    entryKind: str = Field(min_length=1, max_length=80)
    learnerQuote: str | None = Field(default=None, max_length=MAX_QUOTE)
    sourceRef: dict[str, Any] | None = None
    evidenceQuote: str | None = Field(default=None, max_length=MAX_EVIDENCE)
    checkpointSummary: str | None = Field(default=None, max_length=MAX_SUMMARY)
    nextAction: str | None = Field(default=None, max_length=MAX_SUMMARY)
    note: CheckpointNoteRequest | None = None


class ShelveQuestionRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)
    expectedThreadRevision: int = Field(ge=1)
    question: str = Field(min_length=1, max_length=MAX_QUOTE)


class ReturnToMainlineRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)
    expectedThreadRevision: int = Field(ge=1)
    nextAction: str | None = Field(default=None, max_length=MAX_SUMMARY)


class WrapUpThreadRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)
    expectedThreadRevision: int = Field(ge=1)
    nextAction: str = Field(min_length=1, max_length=MAX_SUMMARY)
    checkpointSummary: str | None = Field(default=None, max_length=MAX_SUMMARY)


class SealThreadObjectiveRequest(CreateObjectiveRequest):
    """One Objective definition sealed for one thread (#153).

    It reuses the Objective request contract instead of copying its fields, so a
    new required field there reaches this entry automatically. The only addition
    is the command's idempotency key.
    """

    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)


class StartChallengeRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)
    expectedThreadRevision: int = Field(ge=1)
    mode: str = Field(default="manual", min_length=1, max_length=40)
    promptBody: str | None = Field(default=None, max_length=MAX_PROMPT)
    targetSource: dict[str, Any] | None = None
    focusHint: str | None = Field(default=None, max_length=MAX_SUMMARY)
    # Only the id of an existing question this thread may bind. The option set and
    # the standard stay on the server; a client that sends anything else (correct
    # keys, a verdict, an option list) gets it ignored by this model.
    practiceQuestionId: str | None = Field(default=None, max_length=MAX_ID)


class SubmitChallengeRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)
    answerText: str | None = Field(default=None, max_length=MAX_ANSWER)
    noteRevision: int | None = Field(default=None, ge=1)
    # Keys of the stored question's declared options. The server re-checks them
    # against the frozen binding; an index or client text is never a selection.
    selectedOptionKeys: list[str] | None = Field(default=None, max_length=64)
    selfAssessment: str | None = Field(default=None, max_length=40)


class GeneratePracticePackRequest(BaseModel):
    # Optional focus hint for the model.
    focusHint: str | None = Field(default=None, max_length=MAX_SUMMARY)
    # ``regenerate=true`` asks for a new pack version; it requires a client
    # idempotency key so a retry replays the committed pack instead of paying for
    # a second generation or writing a second set of questions. The legacy empty
    # body stays cache-or-generate by content.
    regenerate: bool = False
    idempotencyKey: str | None = Field(default=None, max_length=MAX_ID)


class StartPracticePackSessionRequest(BaseModel):
    focusHint: str | None = Field(default=None, max_length=MAX_SUMMARY)
    regenerate: bool = False
    idempotencyKey: str | None = Field(default=None, max_length=MAX_ID)


class SubmitPracticePackItemRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)
    selectedKey: str | None = Field(default=None, max_length=MAX_ID)
    selectedKeys: list[str] | None = Field(default=None, max_length=64)
    text: str | None = Field(default=None, max_length=MAX_ANSWER)
    hintUsed: bool | None = None


class PracticePackCoachRevealRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)


class PracticePackRetestVariantRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=MAX_ID)


def _empty_pack_session() -> dict[str, Any]:
    """The ``idle`` projection: no attempt exists for this thread yet."""
    return {
        "sessionId": None,
        "state": "idle",
        "threadId": None,
        "regenerate": False,
        "focusHint": None,
        "packId": None,
        "errorCode": None,
        "errorReason": None,
        "errorMessage": None,
        "createdAt": None,
        "updatedAt": None,
        "finishedAt": None,
    }


def _call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, db_path=service.default_db_path(), **kwargs)
    except service.StudyThreadError as exc:
        detail: dict[str, Any] = {"code": exc.code, "message": str(exc)}
        if exc.details:
            detail["details"] = exc.details
        raise HTTPException(status_code=exc.status, detail=detail) from exc


@router.get("/study-threads")
def list_study_threads(
    limit: int = Query(default=service.DEFAULT_LIST_LIMIT, ge=1),
    cursor: str | None = Query(default=None, max_length=2000),
):
    return _call(service.list_threads, limit=limit, cursor=cursor)


@router.post("/study-threads/title")
def compress_study_thread_title(body: CompressTitleRequest):
    try:
        return {"title": title_service.compress_learning_title(body.problemStatement)}
    except title_service.LearningTitleError as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except ModelUnavailable as exc:
        raise HTTPException(status_code=503, detail=exc.body()) from exc


@router.post("/study-threads")
def create_study_thread(body: CreateThreadRequest, response: Response):
    result = _call(
        service.create_thread,
        problem_statement=body.problemStatement,
        idempotency_key=body.idempotencyKey,
        title=body.title,
        source=body.sourceRef,
        note_id=body.noteId,
    )
    # Creation is a new resource; a replayed receipt is just a read of it.
    response.status_code = 201 if result["status"] == service.APPLIED else 200
    return result


@router.post("/study-threads/open-unit")
def open_unit_thread(body: OpenUnitThreadRequest, response: Response):
    result = _call(
        service.open_unit_thread,
        problem_statement=body.problemStatement,
        idempotency_key=body.idempotencyKey,
        title=body.title,
        source=body.sourceRef,
    )
    # Only an actual creation is a new resource; a reused thread is a read of it.
    response.status_code = 201 if result["status"] == service.APPLIED else 200
    return result


@router.post("/study-threads/candidates")
def find_study_thread_candidates(body: WorkspaceCandidatesRequest):
    return _call(
        workspace.find_workspace_candidates,
        problem_statement=body.problemStatement,
        title=body.title,
        source=body.sourceRef,
        limit=body.limit,
    )


@router.post("/study-threads/confirm")
def confirm_study_thread_workspace(body: ConfirmWorkspaceRequest, response: Response):
    result = _call(
        workspace.confirm_workspace_entry,
        confirmed=body.confirmed,
        decision=body.decision,
        idempotency_key=body.idempotencyKey,
        thread_id=body.threadId,
        problem_statement=body.problemStatement,
        title=body.title,
        source=body.sourceRef,
        note_id=body.noteId,
    )
    if result["decision"] == workspace.DECISION_CREATE:
        response.status_code = 201 if result["status"] == service.APPLIED else 200
    return result


@router.get("/study-threads/{thread_id}")
def get_study_thread(
    thread_id: str,
    checkpoint_limit: int = Query(
        default=service.DEFAULT_CHECKPOINT_LIMIT, ge=1, le=service.MAX_CHECKPOINT_LIMIT
    ),
):
    return _call(
        service.get_thread_bundle,
        thread_id,
        checkpoint_limit=checkpoint_limit,
    )


@router.get("/study-threads/{thread_id}/bootstrap")
def get_study_thread_bootstrap(
    thread_id: str,
    checkpoint_limit: int = Query(
        default=service.DEFAULT_CHECKPOINT_LIMIT, ge=1, le=service.MAX_CHECKPOINT_LIMIT
    ),
):
    return _call(
        study_thread_bootstrap.read_study_thread_bootstrap,
        thread_id,
        checkpoint_limit=checkpoint_limit,
    )


@router.get("/study-threads/{thread_id}/entry-extras")
def get_study_thread_entry_extras(
    thread_id: str,
    thread_limit: int = Query(
        default=study_thread_entry_reads.DEFAULT_SHELL_THREAD_LIMIT,
        ge=1,
        le=service.MAX_LIST_LIMIT,
    ),
):
    return _call(
        study_thread_entry_reads.read_study_thread_entry_extras,
        thread_id,
        thread_limit=thread_limit,
    )


@router.get("/study-threads/{thread_id}/source-recovery")
def get_study_thread_source_recovery(thread_id: str):
    return _call(source_recovery.read_source_recovery, thread_id)


@router.get("/study-threads/{thread_id}/workspace-projection")
def get_study_thread_workspace_projection(thread_id: str):
    return _call(workspace_projection.read_learning_workspace_projection, thread_id)


@router.get("/study-threads/{thread_id}/concept-candidates")
def get_study_thread_concept_candidates(thread_id: str):
    return _call(workspace.read_workspace_concept_candidates, thread_id)


@router.get("/study-threads/{thread_id}/concept-map-overlays")
def get_study_thread_concept_map_overlays(thread_id: str):
    return _call(workspace.read_workspace_concept_overlays, thread_id)


@router.post("/study-threads/{thread_id}/concept-candidates/preview")
def preview_study_thread_concept_candidates(
    thread_id: str, body: ConceptCandidatesPreviewRequest
):
    return _call(
        workspace.read_workspace_concept_candidates,
        thread_id,
        proposed_concepts=[
            item.model_dump() for item in body.proposedConcepts
        ],
        proposed_relations=[
            item.model_dump() for item in body.proposedRelations
        ],
    )


@router.patch("/study-threads/{thread_id}")
def update_study_thread(thread_id: str, body: UpdateThreadRequest):
    provided = body.model_fields_set
    kwargs: dict[str, Any] = {}
    if "title" in provided:
        kwargs["title"] = body.title
    if "problemStatement" in provided:
        kwargs["problem_statement"] = body.problemStatement
    if "sourceRef" in provided:
        kwargs["source"] = body.sourceRef
    if "noteId" in provided:
        kwargs["note_id"] = body.noteId
    if "checkpointSummary" in provided:
        kwargs["checkpoint_summary"] = body.checkpointSummary
    if "nextAction" in provided:
        kwargs["next_action"] = body.nextAction
    return _call(
        service.update_thread,
        thread_id,
        idempotency_key=body.idempotencyKey,
        expected_thread_revision=body.expectedThreadRevision,
        **kwargs,
    )


@router.post("/study-threads/{thread_id}/objectives", status_code=201)
def seal_study_thread_objective(
    thread_id: str, body: SealThreadObjectiveRequest, response: Response
):
    """Seal one zero-material Objective for this thread and remember it (#153).

    This is the free-exploration entry: the thread list reopens the version
    sealed here, so the learner is not sent back to an empty seal form after a
    restart. ``POST /api/objectives`` stays the standalone seal for a material
    scope; binding belongs to a thread and only this route records it.

    A material selection is refused by name rather than dropped: silently sealing
    a definition while ignoring the learner's selected material would look like
    success and record nothing.
    """
    if body.sources:
        raise HTTPException(
            status_code=422,
            detail={
                "code": INVALID_OBJECTIVE,
                "message": (
                    "这条入口只密封零素材能力目标；带资料的目标仍走 /api/objectives。"
                ),
            },
        )
    try:
        result = study_thread_objective.seal_objective_version(
            thread_id,
            db_path=service.default_db_path(),
            idempotency_key=body.idempotencyKey,
            action_text=body.actionText,
            content_text=body.contentText,
            criterion=body.criterion,
            condition=body.condition,
            construct_family=body.constructFamily,
        )
    except service.StudyThreadError as exc:
        detail: dict[str, Any] = {"code": exc.code, "message": str(exc)}
        if exc.details:
            detail["details"] = exc.details
        raise HTTPException(status_code=exc.status, detail=detail) from exc
    except ValueError as exc:
        # ``prepare_objective`` owns what a valid definition is; nothing was
        # written, because the candidate is checked before the write lock.
        raise HTTPException(
            status_code=422,
            detail={"code": INVALID_OBJECTIVE, "message": f"目标定义不合法：{exc}"},
        ) from exc
    response.status_code = 201 if result["status"] == service.APPLIED else 200
    return result


@router.post("/study-threads/{thread_id}/checkpoints")
def append_study_thread_checkpoint(thread_id: str, body: AppendCheckpointRequest):
    provided = body.model_fields_set
    kwargs: dict[str, Any] = {}
    if "sourceRef" in provided:
        kwargs["source"] = body.sourceRef
    if "checkpointSummary" in provided:
        kwargs["checkpoint_summary"] = body.checkpointSummary
    if "nextAction" in provided:
        kwargs["next_action"] = body.nextAction
    note = None
    if body.note is not None:
        note = {
            "confirmed": body.note.confirmed,
            "expectedRevision": body.note.expectedRevision,
            "appendMarkdown": body.note.appendMarkdown,
        }
    return _call(
        service.append_checkpoint,
        thread_id,
        idempotency_key=body.idempotencyKey,
        expected_thread_revision=body.expectedThreadRevision,
        entry_kind=body.entryKind,
        learner_quote=body.learnerQuote,
        evidence_quote=body.evidenceQuote,
        note=note,
        **kwargs,
    )


@router.post("/study-threads/{thread_id}/questions")
def shelve_study_thread_question(thread_id: str, body: ShelveQuestionRequest):
    return _call(
        continuity.shelve_question,
        thread_id,
        idempotency_key=body.idempotencyKey,
        expected_thread_revision=body.expectedThreadRevision,
        question=body.question,
    )


@router.post("/study-threads/{thread_id}/return")
def return_study_thread_to_mainline(
    thread_id: str, body: ReturnToMainlineRequest
):
    return _call(
        continuity.return_to_mainline,
        thread_id,
        idempotency_key=body.idempotencyKey,
        expected_thread_revision=body.expectedThreadRevision,
        next_action=body.nextAction,
    )


@router.post("/study-threads/{thread_id}/wrap-up")
def wrap_up_study_thread(thread_id: str, body: WrapUpThreadRequest):
    return _call(
        continuity.wrap_up_thread,
        thread_id,
        idempotency_key=body.idempotencyKey,
        expected_thread_revision=body.expectedThreadRevision,
        next_action=body.nextAction,
        checkpoint_summary=body.checkpointSummary,
    )


@router.post("/study-threads/{thread_id}/challenges")
def start_study_thread_challenge(thread_id: str, body: StartChallengeRequest):
    kwargs: dict[str, Any] = {}
    if "targetSource" in body.model_fields_set:
        kwargs["target_source"] = body.targetSource
    # Only forward the binding when the client named one; a model/manual prompt
    # stays a prompt with no formal standard.
    if body.practiceQuestionId is not None:
        kwargs["practice_question_id"] = body.practiceQuestionId
    return _call(
        challenge.start_challenge,
        thread_id,
        idempotency_key=body.idempotencyKey,
        expected_thread_revision=body.expectedThreadRevision,
        mode=body.mode,
        prompt_body=body.promptBody,
        focus_hint=body.focusHint,
        **kwargs,
    )


@router.get("/study-threads/{thread_id}/practice-questions")
def list_study_thread_practice_questions(thread_id: str):
    """Stored standards this thread may bind (pure read, options only)."""
    return _call(challenge_projection.list_practice_questions, thread_id)


@router.get("/study-threads/{thread_id}/challenges/{prompt_id}")
def get_study_thread_challenge_submission(thread_id: str, prompt_id: str):
    """Read back one saved answer snapshot (pure read, no model call).

    Same shape the submit receipt returned, so the workspace UI, an OpenUI card
    and the exported HTML can all read one snapshot instead of guessing from
    checkpoints. A missing answer is a 404, never an empty invention.
    """
    return _call(challenge_projection.get_challenge_submission, thread_id, prompt_id)


@router.post("/study-threads/{thread_id}/challenges/{prompt_id}/submit")
def submit_study_thread_challenge(
    thread_id: str, prompt_id: str, body: SubmitChallengeRequest
):
    return _call(
        challenge.submit_challenge,
        thread_id,
        prompt_id,
        idempotency_key=body.idempotencyKey,
        answer_text=body.answerText,
        note_revision=body.noteRevision,
        selected_option_keys=body.selectedOptionKeys,
        self_assessment=body.selfAssessment,
    )


@router.post("/study-threads/{thread_id}/challenges/{prompt_id}/feedback")
def request_study_thread_feedback(thread_id: str, prompt_id: str):
    """Optional model commentary on an already saved answer.

    The answer is saved before this call; a model failure here never removes it
    and a retry is deduped by response id.
    """
    return _call(service.record_challenge_feedback, thread_id, prompt_id)


@router.post("/study-threads/{thread_id}/practice-pack")
def generate_study_thread_practice_pack(
    thread_id: str, body: GeneratePracticePackRequest
):
    """Read the active pack or generate one, optionally as a new version.

    Legacy ``{}`` (and any ``regenerate=false``) is content-addressed
    cache-or-generate: a committed pack replays with zero model calls, and an
    ordinary note edit does not invalidate it. ``regenerate=true`` appends a new
    active version under the caller's ``idempotencyKey``; the previous pack's
    questions and Attempt/FSRS history stay untouched, and a failed generation
    leaves the previous pack active. ``GET`` and pack submission read the same
    active version.
    """
    return _call(
        service.generate_structured_practice_pack,
        thread_id,
        focus_hint=body.focusHint,
        regenerate=body.regenerate,
        idempotency_key=body.idempotencyKey,
    )


@router.get("/study-threads/{thread_id}/practice-pack")
def get_study_thread_practice_pack(thread_id: str):
    """Pure read of the committed pack; never generates, writes or calls a model."""
    return _call(practice_pack.get_practice_pack, thread_id)


@router.post("/study-threads/{thread_id}/practice-pack/sessions")
def start_study_thread_practice_pack_session(
    thread_id: str, body: StartPracticePackSessionRequest
):
    """Start (or join) one pack generation and answer with the session at once.

    Same acceptance rules as the legacy POST: two clicks on one thread share the
    running attempt instead of paying for a second model call, and the pack itself
    is still read from the committed receipt. The session is what makes a reloaded
    pane resume the observation instead of starting a second generation.
    """
    return _call(
        pack_sessions.start_async,
        thread_id,
        regenerate=body.regenerate,
        focus_hint=body.focusHint,
        idempotency_key=body.idempotencyKey,
    )


@router.get("/study-threads/{thread_id}/practice-pack/sessions")
def read_study_thread_practice_pack_session(thread_id: str):
    """The thread's latest pack attempt, or ``idle`` when there is none.

    A read never creates work: a pane that reloaded asks this to tell "生成中"
    from "这里还没生成过".
    """
    latest = _call(pack_sessions.read_latest, thread_id)
    return latest if latest is not None else _empty_pack_session()


@router.get("/study-threads/{thread_id}/practice-pack/sessions/{session_id}")
def get_study_thread_practice_pack_session(thread_id: str, session_id: str):
    return _call(pack_sessions.read_session, session_id, thread_id=thread_id)


@router.post(
    "/study-threads/{thread_id}/practice-pack/sessions/{session_id}/cancel"
)
def cancel_study_thread_practice_pack_session(thread_id: str, session_id: str):
    """Cancel this attempt; a pack that already committed stands."""
    return _call(
        pack_sessions.cancel, session_id=session_id, thread_id=thread_id
    )


@router.post("/study-threads/{thread_id}/practice-pack/items/{item_id}/coach-reveal")
def record_study_thread_practice_pack_coach_reveal(
    thread_id: str, item_id: str, body: PracticePackCoachRevealRequest
):
    """Record a non-mastery observation when the learner asks for a reveal."""
    return _call(
        coach_reveal.record_practice_pack_coach_reveal,
        thread_id,
        item_id,
        idempotency_key=body.idempotencyKey,
    )


@router.post("/study-threads/{thread_id}/practice-pack/items/{item_id}/retest-variant")
def generate_study_thread_practice_pack_retest_variant(
    thread_id: str, item_id: str, body: PracticePackRetestVariantRequest
):
    """Generate one same-concept retest variant for a needs-review pack item."""
    return _call(
        retest_variant.generate_pack_retest_variant,
        thread_id,
        item_id,
        idempotency_key=body.idempotencyKey,
    )


@router.post(
    "/study-threads/{thread_id}/practice-pack/items/{item_id}"
    "/retest-variant/{variant_id}/submit"
)
def submit_study_thread_practice_pack_retest_variant(
    thread_id: str,
    item_id: str,
    variant_id: str,
    body: SubmitPracticePackItemRequest,
):
    """Judge one saved retest variant and apply the needs-review transition.

    Only a first unaided correct submission clears the source item; wrong,
    hinted or repeated attempts retain ``needs_review``. The Attempt,
    observation, exposure fact and receipt commit in one transaction.
    """
    return _call(
        review_state.submit_retest_variant,
        thread_id,
        item_id,
        variant_id,
        idempotency_key=body.idempotencyKey,
        selected_key=body.selectedKey,
        selected_keys=body.selectedKeys,
        text=body.text,
        hint_used=body.hintUsed,
    )


@router.post("/study-threads/{thread_id}/practice-pack/hint-exposure")
def record_study_thread_practice_pack_hint_exposure(
    thread_id: str, body: PracticePackCoachRevealRequest
):
    """Record an idempotent hint exposure for the active pack."""
    return _call(
        hint_exposure.record_practice_pack_hint_exposure,
        thread_id,
        idempotency_key=body.idempotencyKey,
    )


@router.post("/study-threads/{thread_id}/practice-pack/items/{item_id}/submit")
def submit_study_thread_practice_pack_item(
    thread_id: str, item_id: str, body: SubmitPracticePackItemRequest
):
    """Judge one pack item with its own frozen standard, zero model call.

    A wrong answer or ``hintUsed`` writes the Attempt + weakness in one
    transaction, then the learning observation and the FSRS review schedule
    through their owners. A short answer records the text as unjudged.
    """
    return _call(
        practice_pack.submit_practice_pack_item,
        thread_id,
        item_id,
        idempotency_key=body.idempotencyKey,
        selected_key=body.selectedKey,
        selected_keys=body.selectedKeys,
        text=body.text,
        hint_used=body.hintUsed,
    )
