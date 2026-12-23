"""Thin API for teaching artifacts.

Contract: `docs/architecture/DESKTOP_V1_CONTRACTS.md` §6.2 —
`GET /api/artifacts/{artifactId}` returning the ``ArtifactView`` envelope, or
404 ``RESOURCE_NOT_FOUND`` when the id has no row.

This layer only validates the path parameter, calls
``app/services/artifact_service`` and maps the error code. It never imports
``app.storage`` (gate G10), never holds a transaction and never writes SQL; the
database path comes from ``service.default_db_path()``, and the read itself goes
through the service's read-only connection, so a GET cannot write (§6.2).

BA-2 adds the on-demand chapter-explainer routes here (the only HTTP write for
this package):

* ``POST /api/artifacts/explainers`` — generate-or-get one chapter explanation;
  the explicit write route, 0 tokens, cache hit is free;
* ``GET /api/artifacts/explainers`` — the read-only cache read; never writes.

Both explainer routes return the same HTTP DTO envelope,
``{status, complexity, provenance, materialScope, artifact}``, built by the
service. ``materialScope`` is ``"material"`` when the explanation is grounded in
a bound learning unit and ``"none"`` when the thread has no material (a normal
input, not an error — see ``PRODUCT_DEFINITION.md`` DEF-03). The
generic ``GET /api/artifacts/{artifactId}`` below still returns the bare
``ArtifactView`` (the OpenUI decoder contract) and the stored document is never
rewritten by a read.

The ``artifact.create`` tool handler (W2) remains the producer for
``openui`` / ``lesson`` artifacts; there is no generic HTTP create path. A11
adds same-artifact revision routes here: ``GET/POST /artifacts/{id}/revisions``,
``POST /artifacts/{id}/revisions/{source}/restore`` and the read-only
``GET /artifacts/{id}/submissions?revision=N``, all delegating to
``artifact_revision_service`` (append-only, compare-and-set via
``expectedRevision``; validation belongs to ``artifact_revision_validation``).

Router registration is owned by W0 (``app/api/router.py``); until that lands the
router is not reachable through ``app.main:app``. Tests mount it directly.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.services import artifact_revision_service as revisions
from app.services import artifact_service as service
from app.services import explainer_session_service as sessions
from app.services import interactive_explainer_service as explainer

router = APIRouter(tags=["artifacts"])


class ArtifactSubmissionRequest(BaseModel):
    revision: int = Field(ge=1)
    componentId: str = Field(min_length=1, max_length=200)
    answer: dict[str, Any]
    hintUsed: bool | None = None
    submittedAt: str | None = Field(default=None, max_length=64)


class ExplainerGenerateRequest(BaseModel):
    learningUnitId: str | None = Field(default=None, max_length=200)
    studyThreadId: str | None = Field(default=None, max_length=200)
    forceInteractive: bool = False
    regenerate: bool = False


class ExplainerSessionStartRequest(BaseModel):
    learningUnitId: str | None = Field(default=None, max_length=200)
    studyThreadId: str | None = Field(default=None, max_length=200)
    forceInteractive: bool = False
    regenerate: bool = False
    idempotencyKey: str | None = Field(default=None, max_length=200)


class RevisionEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expectedRevision: int = Field(ge=1)
    document: Any
    title: str | None = Field(default=None, max_length=200)
    raw: str | None = None


class RevisionRestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expectedRevision: int = Field(ge=1)


def _call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, db_path=service.default_db_path(), **kwargs)
    except service.ArtifactError as exc:
        # ``ArtifactError`` is the reused domain error class, so a new artifact
        # failure cannot invent a code the frozen set (§1.5) does not have.
        raise HTTPException(
            status_code=exc.status,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


def _empty_session() -> dict[str, Any]:
    return {
        "sessionId": None,
        "state": "idle",
        "artifactId": None,
        "artifactRevision": None,
        "forceInteractive": False,
        "regenerate": False,
        "errorCode": None,
        "errorMessage": None,
        "createdAt": None,
        "updatedAt": None,
        "finishedAt": None,
    }


def _require_exactly_one(learning_unit_id: str | None, study_thread_id: str | None) -> None:
    if (learning_unit_id is None) == (study_thread_id is None):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_EXPLAINER_INPUT",
                "message": "必须且只能提供 learningUnitId 或 studyThreadId。",
            },
        )


@router.post("/artifacts/explainers")
def generate_unit_explainer(body: ExplainerGenerateRequest):
    _require_exactly_one(body.learningUnitId, body.studyThreadId)
    return _call(
        sessions.run_synchronously,
        learning_unit_id=body.learningUnitId,
        study_thread_id=body.studyThreadId,
        force_interactive=body.forceInteractive,
        regenerate=body.regenerate,
    )


@router.post("/artifacts/explainers/sessions")
def start_explainer_session(body: ExplainerSessionStartRequest):
    _require_exactly_one(body.learningUnitId, body.studyThreadId)
    return _call(
        sessions.start,
        learning_unit_id=body.learningUnitId,
        study_thread_id=body.studyThreadId,
        force_interactive=body.forceInteractive,
        regenerate=body.regenerate,
        idempotency_key=body.idempotencyKey,
    )


@router.get("/artifacts/explainers/sessions")
def read_explainer_session(
    learningUnitId: str | None = Query(default=None, max_length=200),
    studyThreadId: str | None = Query(default=None, max_length=200),
):
    _require_exactly_one(learningUnitId, studyThreadId)
    latest = _call(
        sessions.read_latest,
        learning_unit_id=learningUnitId,
        study_thread_id=studyThreadId,
    )
    return latest if latest is not None else _empty_session()


@router.get("/artifacts/explainers/sessions/{session_id}")
def get_explainer_session(session_id: str):
    return _call(sessions.read_session, session_id=session_id)


@router.get("/artifacts/explainers/sessions/{session_id}/preview")
def read_explainer_session_preview(session_id: str):
    """The first presentable block of an attempt that is still generating (#1230).

    A read: it starts nothing, writes nothing and never calls the model. An
    attempt that already settled answers with ``preview: null`` - the published
    revision, not a block, is what the learner reads then.
    """
    return _call(sessions.read_preview, session_id=session_id)


@router.post("/artifacts/explainers/sessions/{session_id}/cancel")
def cancel_explainer_session(session_id: str):
    return _call(sessions.cancel, session_id=session_id)


@router.get("/artifacts/explainers")
def read_unit_explainer(
    learningUnitId: str | None = Query(default=None, max_length=200),
    studyThreadId: str | None = Query(default=None, max_length=200),
    checkModel: bool = False,
):
    _require_exactly_one(learningUnitId, studyThreadId)
    return _call(
        explainer.get_unit_explanation,
        learning_unit_id=learningUnitId,
        study_thread_id=studyThreadId,
        check_model=checkModel,
    )


@router.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: str, revision: int | None = Query(default=None, ge=1)):
    return _call(service.get_artifact_view, artifact_id, revision=revision)


@router.post("/artifacts/{artifact_id}/submissions")
def submit_artifact_answer(artifact_id: str, body: ArtifactSubmissionRequest):
    return _call(
        service.submit_artifact_answer,
        artifact_id=artifact_id,
        expected_revision=body.revision,
        component_id=body.componentId,
        answer=body.answer,
        hint_used=body.hintUsed,
        submitted_at=body.submittedAt,
    )


@router.get("/artifacts/{artifact_id}/revisions")
def list_artifact_revisions(artifact_id: str):
    return _call(revisions.list_artifact_revisions, artifact_id=artifact_id)


@router.post("/artifacts/{artifact_id}/revisions")
def edit_artifact_revision(artifact_id: str, body: RevisionEditRequest):
    return _call(
        revisions.edit_artifact_revision,
        artifact_id=artifact_id,
        expected_revision=body.expectedRevision,
        document=body.document,
        title=body.title,
        raw=body.raw,
    )


@router.post("/artifacts/{artifact_id}/revisions/{source_revision}/restore")
def restore_artifact_revision(
    artifact_id: str, source_revision: int, body: RevisionRestoreRequest
):
    return _call(
        revisions.restore_artifact_revision,
        artifact_id=artifact_id,
        source_revision=source_revision,
        expected_revision=body.expectedRevision,
    )


@router.get("/artifacts/{artifact_id}/submissions")
def list_artifact_submissions(
    artifact_id: str, revision: int = Query(ge=1)
):
    return _call(
        revisions.list_artifact_submissions,
        artifact_id=artifact_id,
        revision=revision,
    )
