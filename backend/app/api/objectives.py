"""Thin API for the free-exploration journey: Objective -> Instrument -> Evidence.

The journey reaches Evidence without creating a Document or a LearningUnit: a
zero-material Objective is a definition (#285), and its Instrument names no
material identity (#286). Nothing here invents a second learning engine — each
handler validates the request, calls the owning application service and maps its
refusal to the frozen ``{code, message}`` shape.

No route imports ``app.storage`` (gate G10), opens a connection, holds a
transaction or writes SQL. Reads go through the same service entry points as the
writes, and every ``GET`` is read-only: it creates no Attempt and no provider
call.

Response shapes for the Objective version, the Evidence Ledger and the Claim
Profile are owned by ``goal_objective_service`` / ``evidence_*_service`` (#285,
#286). They are passed through unchanged on purpose; re-declaring them here would
be a second copy of a frozen contract.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.models.question_types import normalize_question_type
from app.models.schemas import (
    CreateInstrumentRequest,
    CreateObjectiveRequest,
    EvidenceLedgerResponse,
    ObjectiveInstrumentQuestion,
    ObjectiveInstrumentResponse,
    QuizOptionResponse,
)
from app.services import evidence_aggregation_service as aggregation
from app.services import evidence_interpretation_service as interpretation
from app.services import goal_objective_service as objectives
from app.services import instrument_objective_service as instruments
from app.services import question_service
from app.services.retrieval_contract import retrieval_task

router = APIRouter(tags=["objectives"])

OBJECTIVE_VERSION_NOT_FOUND = "OBJECTIVE_VERSION_NOT_FOUND"
INVALID_OBJECTIVE = "INVALID_OBJECTIVE"
NO_EXECUTABLE_INSTRUMENT = "no_executable_instrument"
INSTRUMENT_ADMISSION_FAILED = "instrument_admission_failed"


def _objective_version(objective_version_id: str) -> dict[str, Any]:
    """Read one exact sealed version, or answer 404. Never a latest lookup."""
    version = objectives.read_objective_version(
        db_path=objectives.default_db_path(), version_id=objective_version_id
    )
    if version is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": OBJECTIVE_VERSION_NOT_FOUND,
                "message": "目标版本不存在或尚未密封。",
            },
        )
    return version


def _not_executable(reason: str) -> HTTPException:
    """#286 owns the reason; this only carries it to the caller."""
    return HTTPException(
        status_code=422,
        detail={
            "code": NO_EXECUTABLE_INSTRUMENT,
            "reason": reason,
            "message": f"该目标版本没有可执行的仪器：{reason}",
        },
    )


@router.post("/objectives", status_code=201)
def create_objective(body: CreateObjectiveRequest) -> dict[str, Any]:
    """Seal one Objective version, with or without material."""
    db_path = objectives.default_db_path()
    try:
        candidate = objectives.prepare_objective(
            action_text=body.actionText,
            content_text=body.contentText,
            condition=body.condition,
            criterion=body.criterion,
            construct_family=body.constructFamily,
            sources=tuple(
                objectives.GroundingSelection(
                    document_id=source.documentId,
                    content_revision_id=source.contentRevisionId,
                    learning_unit_id=source.learningUnitId,
                    chunk_ids=tuple(source.chunkIds),
                )
                for source in body.sources
            ),
        )
        created = objectives.create_objective_version(candidate, db_path=db_path)
    except ValueError as exc:
        # Sealing re-resolves the selection under the write lock, so an
        # unresolvable or stale range fails here without writing a version.
        raise HTTPException(
            status_code=422,
            detail={"code": INVALID_OBJECTIVE, "message": f"目标定义不合法：{exc}"},
        ) from exc
    # Answer with the same representation a GET returns, including derived
    # grounding and freshness.
    return _objective_version(created["id"])


@router.get("/objectives/{objective_version_id}")
def get_objective_version(objective_version_id: str) -> dict[str, Any]:
    return _objective_version(objective_version_id)


@router.post(
    "/objectives/{objective_version_id}/instruments",
    response_model=ObjectiveInstrumentResponse,
)
def create_objective_instrument(
    objective_version_id: str, body: CreateInstrumentRequest
) -> ObjectiveInstrumentResponse:
    """Generate and save one Instrument for this exact version.

    Executability is compiled by #286's own ``retrieval_task`` before any
    generation, so a non-representable contract answers with its reason instead
    of an empty success. A material-free Objective takes no LearningUnit.
    """
    version = _objective_version(objective_version_id)
    db_path = objectives.default_db_path()
    try:
        retrieval_task(dict(version))
    except (ValueError, KeyError, TypeError) as exc:
        raise _not_executable(str(exc)) from exc
    try:
        generated = instruments.generate_questions_for_objective(
            objective_version_id,
            body.learningUnitId,
            db_path=db_path,
            max_questions=body.maxQuestions,
        )
    except ValueError as exc:
        raise _not_executable(str(exc)) from exc
    try:
        question_service.save_questions(generated, db_path=db_path)
    except ValueError as exc:
        # Admission runs inside the write transaction; a refusal saves nothing.
        raise HTTPException(
            status_code=422,
            detail={
                "code": INSTRUMENT_ADMISSION_FAILED,
                "message": f"生成的仪器未通过准入校验；未保存任何题目：{exc}",
            },
        ) from exc
    return ObjectiveInstrumentResponse(
        objectiveVersionId=objective_version_id,
        generated=len(generated),
        questions=[
            ObjectiveInstrumentQuestion(
                id=question.id,
                objectiveVersionId=objective_version_id,
                learningUnitId=question.learning_unit_id,
                type=normalize_question_type(question.type),
                interactionMode=question.interaction_mode,
                stem=question.stem,
                options=[
                    QuizOptionResponse(
                        key=str(option.get("key") or ""),
                        text=str(option.get("text") or ""),
                    )
                    for option in question.options
                    if isinstance(option, dict)
                ],
                difficulty=question.difficulty,
            )
            for question in generated
        ],
    )


@router.get(
    "/objectives/{objective_version_id}/evidence",
    response_model=EvidenceLedgerResponse,
)
def read_objective_evidence(objective_version_id: str) -> EvidenceLedgerResponse:
    """Derived per-Attempt ledger for this version; never latest-wins."""
    _objective_version(objective_version_id)
    return EvidenceLedgerResponse(
        objectiveVersionId=objective_version_id,
        records=interpretation.read_evidence_ledger(
            db_path=objectives.default_db_path(),
            objective_version_id=objective_version_id,
        ),
    )


@router.get("/objectives/{objective_version_id}/claim-profile")
def read_objective_claim_profile(objective_version_id: str) -> dict[str, Any]:
    """Exact-version Warranted Claim Profile (#286); an absent Instrument is a
    ``no_executable_instrument`` coverage reason, not an empty success."""
    _objective_version(objective_version_id)
    return aggregation.read_claim_profile(
        db_path=objectives.default_db_path(),
        objective_version_id=objective_version_id,
    )
