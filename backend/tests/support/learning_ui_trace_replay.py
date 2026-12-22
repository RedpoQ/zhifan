"""Replay synthetic Learning UI traces through their production owners.

This module is a test support replay, not a model quality measurement. It
accepts synthetic fixtures only and drives the real selection, contract,
renderer, controlled HTML, artifact revision and activity/observation owners
against an isolated SQLite file. Nothing here writes ``backend/app`` state or
contacts a network or model.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.services import (
    activity_service,
    artifact_revision_service,
    artifact_service,
    controlled_circuit_template,
    teaching_activity_service,
)
from app.services.artifact_revision_validation import validate_revision_document
from app.services.explainer_projection import project_known_script, wire_artifact_view
from app.services.learning_ui_contract import (
    ActivityIdentity,
    ComponentBinding,
    DerivedComputation,
    LearnerAction,
    LocalParameter,
    RevisionBinding,
    build_learning_ui_contract,
    contract_document,
)
from app.services.learning_ui_renderer import (
    RendererIdentity,
    RendererSnapshot,
    read_sources,
    restore_renderer,
    select_renderer,
    text_fallback,
)
from app.services.learning_ui_runtime import (
    ConditionalRule,
    StateCondition,
    evaluate_conditional_rules,
)
from app.services.learning_ui_selection import select_learning_ui
from app.services.learning_workspace_projection import (
    build_learning_workspace_projection,
)

TRACE_SCHEMA = "learning_ui_trace_v1"
SYNTHETIC_MARKER = "synthetic replay fixture"
SYNTHETIC_ZH = "合成回放数据"
NOT_EVALUATION_ZH = "不是评测结果"
SCENARIOS = (
    "openui_param_activity",
    "openui_submit_activity",
    "html_circuit_activity",
    "renderer_fallback",
    "revision_mismatch",
    "activity_abandoned",
    "observation_write_failure",
    "recovery_after_failure",
)
FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "learning-ui-traces"


class LearningUITraceFixtureError(ValueError):
    """A trace fixture is malformed or claims to be something it is not."""


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise LearningUITraceFixtureError(f"{label} must be an object")
    return value


def _require_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LearningUITraceFixtureError(f"{label} must be a non-empty string")
    return value


def validate_fixture_metadata(document: Any) -> dict[str, Any]:
    data = _require_mapping(document, "trace")
    if data.get("schema") != TRACE_SCHEMA:
        raise LearningUITraceFixtureError(
            f"schema must be {TRACE_SCHEMA!r}, got {data.get('schema')!r}"
        )
    identifier = _require_text(data.get("id"), "id")
    scenario = _require_text(data.get("scenario"), "scenario")
    if scenario not in SCENARIOS:
        raise LearningUITraceFixtureError(f"unknown scenario: {scenario}")
    if data.get("synthetic") is not True:
        raise LearningUITraceFixtureError("synthetic must be true")
    if data.get("notEvaluation") is not True:
        raise LearningUITraceFixtureError("notEvaluation must be true")
    provenance = _require_text(data.get("provenance"), "provenance")
    for marker in (
        SYNTHETIC_MARKER,
        SYNTHETIC_ZH,
        NOT_EVALUATION_ZH,
    ):
        if marker not in provenance:
            raise LearningUITraceFixtureError(
                f"provenance must mark synthetic replay and not-evaluation data: {marker!r}"
            )
    for section in ("context", "selection", "artifact", "events", "renderer", "expect"):
        if section not in data:
            raise LearningUITraceFixtureError(f"missing trace section: {section}")
    return dict(data)


def load_fixture(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LearningUITraceFixtureError(f"cannot read fixture {path}: {exc}") from exc
    checked = validate_fixture_metadata(document)
    if checked.get("scenario") not in SCENARIOS:
        raise LearningUITraceFixtureError("fixture scenario is not declared")
    return checked


def fixture_paths(directory: Path = FIXTURE_DIR) -> list[Path]:
    return sorted(Path(directory).glob("*.json"))


def _build_projection(context: Mapping[str, Any]) -> dict[str, Any]:
    workspace_id = _require_text(context.get("workspaceId"), "context.workspaceId")
    revision = int(context["workspaceRevision"])
    objective_id = _require_text(context.get("objectiveId"), "context.objectiveId")
    source = _require_mapping(context.get("source"), "context.source")
    document_id = _require_text(source.get("documentId"), "context.source.documentId")
    unit_id = _require_text(source.get("learningUnitId"), "context.source.learningUnitId")
    content_revision = _require_text(
        source.get("contentRevisionId"), "context.source.contentRevisionId"
    )
    activity_id = _require_text(context.get("activityId"), "context.activityId")
    activity_title = _require_text(context.get("activityTitle"), "context.activityTitle")
    activity_kind = _require_text(context.get("activityKind"), "context.activityKind")
    activity_status = _require_text(context.get("activityStatus"), "context.activityStatus")
    workspace = {
        "id": workspace_id,
        "revision": revision,
        "title": "合成回放工作区",
        "identity": {"id": workspace_id, "revision": revision},
        "problemStatement": "合成回放聚焦问题",
        "mounts": {
            "objectiveVersionId": objective_id,
            "sources": [
                {
                    "documentId": document_id,
                    "learningUnitId": unit_id,
                    "contentRevisionId": content_revision,
                }
            ],
            "activities": {"checkpointCount": 1},
            "learningUnits": [],
        },
    }
    candidate = {
        "workspace": {"id": workspace_id, "revision": revision},
        "projectionVersion": "concept_candidate_projection_v1",
        "stamp": "synthetic-candidate-stamp",
        "concepts": [
            {
                "id": "concept-synthetic-1",
                "label": "合成概念",
                "sources": [
                    {
                        "sourceType": "material",
                        "revision": 1,
                        "locator": {
                            "documentId": document_id,
                            "contentRevisionId": content_revision,
                        },
                    }
                ],
            }
        ],
        "relations": [],
        "limitations": [],
    }
    overlay = {
        "workspace": {"id": workspace_id, "revision": revision},
        "projectionVersion": "concept_overlay_projection_v1",
        "stamp": "synthetic-overlay-stamp",
        "objective": {
            "objectiveVersionId": objective_id,
            "available": True,
            "contentText": "合成理解目标",
            "actionText": "解释合成关系",
            "basis": "objective_version",
        },
        "concepts": [
            {
                "conceptId": "concept-synthetic-1",
                "state": "learning",
                "activities": [
                    {
                        "activityId": activity_id,
                        "title": activity_title,
                        "activityKind": activity_kind,
                        "activityType": "concept_explanation",
                        "status": activity_status,
                    }
                ],
            }
        ],
        "limitations": [],
    }
    return build_learning_workspace_projection(
        workspace=workspace,
        source_state={
            "status": "bound",
            "source": {"documentId": document_id, "contentRevisionId": content_revision},
            "detail": None,
        },
        candidate_projection=candidate,
        overlay_projection=overlay,
    )


def _parse_contract_spec(spec: Mapping[str, Any]):
    local_state = tuple(
        LocalParameter(
            component_id=entry["componentId"],
            parameter_id=entry["parameterId"],
            minimum=entry["minimum"],
            maximum=entry["maximum"],
            value=entry["value"],
            step=entry["step"],
        )
        for entry in spec.get("localState", ())
    )
    bindings = tuple(
        ComponentBinding(
            source_component_id=entry["sourceComponentId"],
            target_component_id=entry["targetComponentId"],
            target_schema_ref=entry["targetSchemaRef"],
        )
        for entry in spec.get("bindings", ())
    )
    derivations = tuple(
        DerivedComputation(
            derivation_id=entry["derivationId"],
            component_id=entry["componentId"],
        )
        for entry in spec.get("derivations", ())
    )
    conditions = tuple(
        ConditionalRule(
            component_id=entry["componentId"],
            effect=entry["effect"],
            when=StateCondition(
                parameter_id=entry["when"]["parameterId"],
                comparison=entry["when"]["comparison"],
                operand=entry["when"]["operand"],
            ),
        )
        for entry in spec.get("conditions", ())
    )
    return local_state, bindings, derivations, conditions, str(spec["answerComponentId"])


def _build_contract_document(
    fixture: Mapping[str, Any],
    context: Mapping[str, Any],
    artifact: Mapping[str, Any],
) -> tuple[dict[str, Any], Any]:
    spec = _require_mapping(fixture["contract"], "contract")
    local_state, bindings, derivations, conditions, answer_component_id = (
        _parse_contract_spec(spec)
    )
    activity = ActivityIdentity(
        activity_id=_require_text(context["activityId"], "context.activityId"),
        activity_kind=_require_text(context["activityKind"], "context.activityKind"),
        objective_id=_require_text(context["objectiveId"], "context.objectiveId"),
    )
    contract = build_learning_ui_contract(
        activity=activity,
        artifact_id=str(artifact["artifactId"]),
        revision=int(artifact["revision"]),
        local_state=local_state,
        bindings=bindings,
        derivations=derivations,
        conditions=conditions,
        answer_component_id=answer_component_id,
    )
    return contract_document(contract), contract


def _build_circuit_document(
    fixture: Mapping[str, Any],
    context: Mapping[str, Any],
    artifact_spec: Mapping[str, Any],
) -> dict[str, Any]:
    circuit_spec = _require_mapping(fixture["circuit"], "circuit")
    payload = {
        "schema": controlled_circuit_template.INPUT_SCHEMA,
        "title": circuit_spec["title"],
        "summaryMarkdown": circuit_spec["summaryMarkdown"],
        "activity": {
            "activityId": context["activityId"],
            "activityKind": context["activityKind"],
            "objectiveId": context["objectiveId"],
        },
        "revision": {
            "artifactId": artifact_spec["artifactId"],
            "revision": int(artifact_spec.get("revision", 1)),
        },
        "answerComponentId": circuit_spec["answerComponentId"],
        "circuit": circuit_spec["circuit"],
        "sweep": circuit_spec["sweep"],
    }
    document = controlled_circuit_template.build_controlled_circuit_document(payload)
    document["stateSnapshotTemplate"] = circuit_spec["stateSnapshotTemplate"]
    validate_revision_document("interactive_html", document)
    return document


def _text_fallback(spec: Mapping[str, Any]) -> Any:
    return text_fallback(
        str(spec["summaryMarkdown"]),
        list(spec.get("points", ())),
        text_alternative=spec.get("textAlternative"),
        required_concepts=spec.get("requiredConcepts"),
    )


def _event(events: list[Mapping[str, Any]], kind: str, index: int = 0) -> Mapping[str, Any]:
    matches = [event for event in events if event.get("kind") == kind]
    return matches[index]


def _error_code(exc: BaseException) -> str:
    return str(getattr(exc, "code", type(exc).__name__))


def _start_contract_activity(
    context: Mapping[str, Any], artifact: Mapping[str, Any], db_path: Path
) -> dict[str, Any]:
    resource_kind = "lesson" if artifact["kind"] == "interactive_html" else "openui"
    activity = activity_service.start_activity(
        activity_kind=str(context["activityKind"]),
        title=str(context["activityTitle"]),
        resources=[
            {
                "kind": resource_kind,
                "id": str(artifact["artifactId"]),
                "revision": str(artifact["revision"]),
            }
        ],
        activity_id=str(context["activityId"]),
        db_path=db_path,
    )
    if activity["id"] != context["activityId"]:
        raise LearningUITraceFixtureError("activity identity did not match the fixture")
    return activity


def _observations(activity_id: str, db_path: Path) -> list[dict[str, Any]]:
    page = activity_service.list_observations(activity_id, db_path=db_path)
    return [dict(row) for row in page["observations"]]


def replay_learning_ui_trace(
    fixture: Mapping[str, Any], *, db_path: Path | str
) -> dict[str, Any]:
    checked = validate_fixture_metadata(dict(fixture))
    scenario = str(checked["scenario"])
    context = _require_mapping(checked["context"], "context")
    artifact_spec = _require_mapping(checked["artifact"], "artifact")
    selection_spec = _require_mapping(checked["selection"], "selection")
    events = list(checked["events"])
    renderer_spec = _require_mapping(checked["renderer"], "renderer")
    db_file = Path(db_path)

    projection = _build_projection(context)
    selection_record = select_learning_ui(
        projection,
        str(selection_spec["intent"]),
        activity_id=str(context["activityId"]),
        objective_version_id=str(context["objectiveId"]),
        expected_revision=int(context["workspaceRevision"]),
        expected_stamp=str(projection["stamp"]),
        source_revision_id=str(context["source"]["contentRevisionId"]),
        available=(
            frozenset(selection_spec["available"])
            if "available" in selection_spec
            else None
        ),
    )
    selection_document = selection_record.document()

    if artifact_spec["kind"] == "interactive_html":
        document = _build_circuit_document(checked, context, artifact_spec)
        created = artifact_service.create_artifact(
            kind="interactive_html",
            title=str(artifact_spec["title"]),
            document=document,
            raw=str(document["html"]),
            sources=artifact_spec["sources"],
            catalog_version=int(artifact_spec.get("catalogVersion", 2)),
            schema_version=int(artifact_spec.get("schemaVersion", 1)),
            artifact_id=str(artifact_spec["artifactId"]),
            db_path=db_file,
        )
    else:
        document = artifact_spec["document"]
        validate_revision_document(str(artifact_spec["kind"]), document)
        created = artifact_service.create_artifact(
            kind=str(artifact_spec["kind"]),
            title=str(artifact_spec["title"]),
            document=document,
            raw=str(artifact_spec.get("raw", "synthetic-replay")),
            sources=artifact_spec["sources"],
            catalog_version=int(artifact_spec.get("catalogVersion", 2)),
            schema_version=int(artifact_spec.get("schemaVersion", 1)),
            artifact_id=str(artifact_spec["artifactId"]),
            db_path=db_file,
        )

    contract_document_map: dict[str, Any] | None = None
    contract: Any = None
    if artifact_spec["kind"] == "interactive_html":
        circuit_doc = document
        contract_activity = circuit_doc["activity"]
        contract_revision = circuit_doc["revision"]
        learner_action_map = circuit_doc["learnerAction"]
    else:
        contract_document_map, contract = _build_contract_document(
            checked, context, created
        )
        contract_activity = contract_document_map["activity"]
        contract_revision = contract_document_map["revision"]
        learner_action_map = contract_document_map["learnerAction"]
        if contract_document_map["revision"]["artifactId"] != created["artifactId"]:
            raise LearningUITraceFixtureError("contract artifact identity drifted")

    if (
        contract_activity["activityId"] != context["activityId"]
        or contract_activity["objectiveId"] != context["objectiveId"]
        or contract_revision["revision"] != created["revision"]
    ):
        raise LearningUITraceFixtureError("contract identity does not align with trace context")

    event_codes: list[str] = []
    failure_code: str | None = None
    result_extra: dict[str, Any] = {}
    observation_rows: list[dict[str, Any]] = []
    applied_observations: list[dict[str, Any]] = []
    observation_status = "none"
    observation_query_activity = str(context["activityId"])

    if scenario == "activity_abandoned":
        event = _event(events, "abandon-teaching")
        run_id = str(event["runId"])
        started = teaching_activity_service.ensure_teaching_activity(
            run_id=run_id,
            title=str(context["activityTitle"]),
            resources=[
                {
                    "kind": "openui",
                    "id": created["artifactId"],
                    "revision": str(created["revision"]),
                }
            ],
            db_path=db_file,
        )
        if started["id"] != context["activityId"]:
            raise LearningUITraceFixtureError("teaching activity identity drifted")
        abandoned = teaching_activity_service.abandon_teaching_activity(
            run_id=run_id, db_path=db_file
        )
        if abandoned is None:
            raise LearningUITraceFixtureError("activity was not abandoned")
        current_activity = activity_service.get_activity(
            str(context["activityId"]), db_path=db_file
        )
        result_extra["activityStatus"] = current_activity["status"]
        result_extra["activityEndedAtPresent"] = bool(current_activity["endedAt"])
        event_codes.append("abandoned")
    else:
        _start_contract_activity(context, created, db_file)

    if scenario == "openui_param_activity":
        event = _event(events, "local-slider")
        outcome = evaluate_conditional_rules(contract.conditions, event["values"])
        result_extra["conditionOutcome"] = {
            "hidden": list(outcome.hidden),
            "disabled": list(outcome.disabled),
            "undetermined": list(outcome.undetermined),
        }
        event_codes.append("local")
    elif scenario == "openui_submit_activity":
        event = _event(events, "submit-answer")
        submitted = artifact_service.submit_artifact_answer(
            artifact_id=str(created["artifactId"]),
            expected_revision=int(event["revision"]),
            component_id=str(event["componentId"]),
            answer=event["answer"],
            hint_used=bool(event.get("hintUsed")),
            submitted_at=event.get("submittedAt"),
            db_path=db_file,
        )
        observation_status = str(submitted["status"])
        observation_query_activity = str(submitted["activityId"])
        applied_observations.append(dict(submitted["observation"]))
        event_codes.append(str(submitted["status"]))
        result_extra["submissionActivityId"] = observation_query_activity
        result_extra["submissionObservationCount"] = len(
            _observations(observation_query_activity, db_file)
        )
        result_extra["contractActivityObservationCount"] = len(
            _observations(str(context["activityId"]), db_file)
        )
    elif scenario == "html_circuit_activity":
        _event(events, "local-frame")
        artifact_view = wire_artifact_view(
            artifact_service.get_artifact(str(created["artifactId"]), db_path=db_file)
        )
        projected_html = str(artifact_view["document"].get("html", ""))
        result_extra["circuitStatus"] = document["status"]
        result_extra["circuitCapabilityId"] = document["capabilityId"]
        result_extra["circuitHtmlPreserved"] = bool(
            projected_html and project_known_script(projected_html) == document["html"]
        )
        event_codes.append("local")
    elif scenario == "renderer_fallback":
        _event(events, "renderer-degrade")
        event_codes.append("degraded")
    elif scenario == "revision_mismatch":
        submit_event = _event(events, "submit-answer")
        submitted = artifact_service.submit_artifact_answer(
            artifact_id=str(created["artifactId"]),
            expected_revision=int(submit_event["revision"]),
            component_id=str(submit_event["componentId"]),
            answer=submit_event["answer"],
            hint_used=bool(submit_event.get("hintUsed")),
            submitted_at=submit_event.get("submittedAt"),
            db_path=db_file,
        )
        observation_status = str(submitted["status"])
        observation_query_activity = str(submitted["activityId"])
        applied_observations.append(dict(submitted["observation"]))
        event_codes.append(str(submitted["status"]))
        result_extra["submissionActivityId"] = observation_query_activity

        edit_event = _event(events, "edit-revision")
        updated_document = copy.deepcopy(document)
        matched = False
        for block in updated_document:
            if block.get("id") == edit_event["componentId"]:
                block["props"]["prompt"] = str(edit_event["prompt"])
                matched = True
                break
        if not matched:
            raise LearningUITraceFixtureError("edit event names an unknown component")
        edited = artifact_revision_service.edit_artifact_revision(
            artifact_id=str(created["artifactId"]),
            expected_revision=int(edit_event["expectedRevision"]),
            document=updated_document,
            db_path=db_file,
        )
        if edited["revision"] != int(edit_event["expectedRevision"]) + 1:
            raise LearningUITraceFixtureError("revision edit did not advance revision")
        event_codes.append("revised")

        stale_event = _event(events, "stale-submit")
        try:
            artifact_service.submit_artifact_answer(
                artifact_id=str(created["artifactId"]),
                expected_revision=int(stale_event["revision"]),
                component_id=str(stale_event["componentId"]),
                answer=stale_event["answer"],
                hint_used=bool(stale_event.get("hintUsed")),
                db_path=db_file,
            )
        except (artifact_service.ArtifactError, activity_service.ActivityError) as exc:
            failure_code = _error_code(exc)
        else:
            raise LearningUITraceFixtureError("stale submit was accepted")
        if failure_code is None:
            raise LearningUITraceFixtureError("stale submit produced no error code")
        result_extra["failureCode"] = failure_code
        event_codes.append(failure_code)
        result_extra["revision1Submissions"] = len(
            artifact_revision_service.list_artifact_submissions(
                artifact_id=str(created["artifactId"]),
                revision=1,
                db_path=db_file,
            )["submissions"]
        )
        result_extra["revision2Submissions"] = len(
            artifact_revision_service.list_artifact_submissions(
                artifact_id=str(created["artifactId"]),
                revision=2,
                db_path=db_file,
            )["submissions"]
        )
    elif scenario in ("observation_write_failure", "recovery_after_failure"):
        first_event = _event(events, "submit-answer", 0)
        submitted = artifact_service.submit_artifact_answer(
            artifact_id=str(created["artifactId"]),
            expected_revision=int(first_event["revision"]),
            component_id=str(first_event["componentId"]),
            answer=first_event["answer"],
            hint_used=bool(first_event.get("hintUsed")),
            submitted_at=first_event.get("submittedAt"),
            db_path=db_file,
        )
        observation_status = str(submitted["status"])
        observation_query_activity = str(submitted["activityId"])
        applied_observations.append(dict(submitted["observation"]))
        event_codes.append(str(submitted["status"]))
        result_extra["submissionActivityId"] = observation_query_activity

        conflict_event = _event(events, "submit-answer-conflict")
        try:
            artifact_service.submit_artifact_answer(
                artifact_id=str(created["artifactId"]),
                expected_revision=int(conflict_event["revision"]),
                component_id=str(conflict_event["componentId"]),
                answer=conflict_event["answer"],
                hint_used=bool(conflict_event.get("hintUsed")),
                submitted_at=conflict_event.get("submittedAt"),
                db_path=db_file,
            )
        except (artifact_service.ArtifactError, activity_service.ActivityError) as exc:
            failure_code = _error_code(exc)
        else:
            raise LearningUITraceFixtureError("conflicting observation write was accepted")
        if failure_code is None:
            raise LearningUITraceFixtureError("conflict produced no error code")
        result_extra["failureCode"] = failure_code
        event_codes.append(failure_code)
        if scenario == "recovery_after_failure":
            second_event = _event(events, "submit-answer", 1)
            continued = artifact_service.submit_artifact_answer(
                artifact_id=str(created["artifactId"]),
                expected_revision=int(second_event["revision"]),
                component_id=str(second_event["componentId"]),
                answer=second_event["answer"],
                hint_used=bool(second_event.get("hintUsed")),
                submitted_at=second_event.get("submittedAt"),
                db_path=db_file,
            )
            observation_status = str(continued["status"])
            if continued["activityId"] != observation_query_activity:
                raise LearningUITraceFixtureError(
                    "continuation created a different submission activity"
                )
            applied_observations.append(dict(continued["observation"]))
            event_codes.append(str(continued["status"]))

        current_activity = activity_service.get_activity(
            observation_query_activity, db_path=db_file
        )
        result_extra["submissionActivityStatus"] = current_activity["status"]
        result_extra["observationBodies"] = [
            row["body"] for row in applied_observations
        ]
        result_extra["observationComponents"] = [
            row["details"].get("componentId") for row in applied_observations
        ]
        result_extra["observationHintUsed"] = [
            bool(row.get("hintUsed")) for row in applied_observations
        ]
    elif scenario != "activity_abandoned":
        raise LearningUITraceFixtureError(f"unhandled scenario: {scenario}")

    current_artifact = artifact_service.get_artifact(
        str(created["artifactId"]), db_path=db_file
    )
    provenance = read_sources(current_artifact["sources"])
    if not provenance:
        raise LearningUITraceFixtureError("artifact sources produced no provenance")
    expected_source_revision = str(context["source"]["contentRevisionId"])
    if not any(
        entry.content_revision_id == expected_source_revision for entry in provenance
    ):
        raise LearningUITraceFixtureError("artifact provenance lost its source revision")

    identity = RendererIdentity(
        activity=ActivityIdentity(
            activity_id=str(contract_activity["activityId"]),
            activity_kind=str(contract_activity["activityKind"]),
            objective_id=str(contract_activity["objectiveId"]),
        ),
        revision=RevisionBinding(
            artifact_id=str(current_artifact["artifactId"]),
            revision=int(current_artifact["revision"]),
        ),
        learner_action=LearnerAction(
            action=str(learner_action_map["action"]),
            component_id=str(learner_action_map["componentId"]),
            component_schema_ref=str(learner_action_map["componentSchemaRef"]),
            submission_owner=str(learner_action_map["submissionOwner"]),
            submission_entry=str(learner_action_map["submissionEntry"]),
        ),
        provenance=provenance,
    )
    renderer_chain = renderer_spec.get("chain") or [
        str(selection_document["selectedCapability"])
    ]
    renderer_kwargs: dict[str, Any] = {
        "chain": [str(item) for item in renderer_chain],
        "state_revision": int(context["workspaceRevision"]),
    }
    if "available" in renderer_spec:
        renderer_kwargs["available"] = frozenset(renderer_spec["available"])
    if "failed" in renderer_spec:
        renderer_kwargs["failed"] = frozenset(renderer_spec["failed"])
    if renderer_spec.get("capabilityReason") is not None:
        renderer_kwargs["capability_reason"] = str(renderer_spec["capabilityReason"])
    if renderer_spec.get("textFallback") is not None:
        renderer_kwargs["text"] = _text_fallback(renderer_spec["textFallback"])
    renderer_selection = select_renderer(identity, **renderer_kwargs)
    renderer_document = renderer_selection.document()
    if renderer_selection.trace.activity_id != contract_activity["activityId"]:
        raise LearningUITraceFixtureError("renderer trace lost the activity identity")
    if renderer_selection.identity.revision.artifact_id != current_artifact["artifactId"]:
        raise LearningUITraceFixtureError("renderer identity lost the artifact id")

    result_extra["activityEffect"] = renderer_document["activityEffect"]
    if scenario == "activity_abandoned":
        result_extra["masteryClaim"] = selection_document["masteryClaim"]

    if scenario == "revision_mismatch":
        snapshot = RendererSnapshot(
            artifact_id=str(current_artifact["artifactId"]),
            revision=1,
            renderer="openui",
            provenance=provenance,
        )
        restored = restore_renderer(renderer_selection, snapshot)
        result_extra["restoreReason"] = restored.reason
        result_extra["restoreReadOnly"] = restored.read_only

    observation_rows = _observations(observation_query_activity, db_file)
    result = {
        "id": str(checked["id"]),
        "scenario": scenario,
        "synthetic": True,
        "notEvaluation": True,
        "provenance": str(checked["provenance"]),
        "workspaceRevision": projection["revision"],
        "projectionStamp": projection["stamp"],
        "objectiveVersionId": selection_document["objective"]["objectiveVersionId"],
        "activityId": (
            selection_document["activity"]["activityId"]
            if selection_document["activity"] is not None
            else None
        ),
        "sourceRevisionId": (
            selection_document["sourceRevisionIds"][0]
            if len(selection_document["sourceRevisionIds"]) == 1
            else None
        ),
        "sourceRevisionIds": list(selection_document["sourceRevisionIds"]),
        "selectedCapability": selection_document["selectedCapability"],
        "selectionRenderer": selection_document["renderer"],
        "capabilityFamily": selection_document["capabilityFamily"],
        "selectionFallbackUsed": selection_document["fallbackUsed"],
        "artifactRevision": current_artifact["revision"],
        "artifactKind": current_artifact["kind"],
        "artifactProvenance": [entry.document() for entry in provenance],
        "contractRevision": contract_revision["revision"],
        "contractActivityId": contract_activity["activityId"],
        "contractObjectiveId": contract_activity["objectiveId"],
        "renderer": renderer_selection.renderer,
        "rendererMount": renderer_selection.mount,
        "rendererCapabilityId": renderer_selection.capability_id,
        "rendererFallbackReason": (
            renderer_selection.fallback.reason
            if renderer_selection.fallback is not None
            else None
        ),
        "rendererFallbackUsed": renderer_selection.degraded,
        "rendererChain": [step.capability_id for step in renderer_selection.steps],
        "rendererSteps": [step.document() for step in renderer_selection.steps],
        "rendererTrace": renderer_selection.trace_document(),
        "observationStatus": observation_status,
        "observationCount": len(observation_rows),
        "observationRows": observation_rows,
        "eventCodes": event_codes,
        "failureCode": failure_code,
        "selectionDocument": selection_document,
        "rendererDocument": renderer_document,
        "contractDocument": contract_document_map,
        "circuitDocument": document if artifact_spec["kind"] == "interactive_html" else None,
    }
    result.update(result_extra)
    if failure_code is None:
        result.pop("failureCode", None)
    return result


__all__ = [
    "FIXTURE_DIR",
    "LearningUITraceFixtureError",
    "SCENARIOS",
    "TRACE_SCHEMA",
    "fixture_paths",
    "load_fixture",
    "replay_learning_ui_trace",
    "validate_fixture_metadata",
]
