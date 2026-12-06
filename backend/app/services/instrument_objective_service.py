"""Exact Instrument design targets, with no Attempt/Evidence interpretation.

Generic generation remains independent. Objective-aware creation is an explicit
parallel service path; all material admission is repeated under the write lock.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

from app.storage.database import get_connection
from app.storage.goal_objective_repository import get_objective_version, get_objective_bindings
from app.storage.history import current_unit_if_bound, require_current_unit, require_revision
from app.services import question_service as questions
from app.services.llm_client import LLMClient
from app.services.question_llm_service import generate_question_candidates_with_llm
from app.services.retrieval_contract import (
    canonical_chunk_excerpt, is_app_condition, material_free_grounding, retrieval_task,
)


def load_objective_scope(
    conn: sqlite3.Connection, objective_version_id: str, learning_unit_id: str | None = None,
) -> dict[str, Any]:
    """Require exact sealed membership and every source current/ready/available.

    This is a creation admission gate only. Historical answer execution does not
    call it, including when another source in the Objective has become stale.
    """
    objective = get_objective_version(conn, objective_version_id)
    if objective is None:
        raise ValueError("Instrument requires an exact sealed ObjectiveVersion")
    if objective["construct_family"] != "retrieval_access":
        raise ValueError("unsupported Objective construct family")
    try:
        if any(not isinstance(objective[key], str) or not objective[key].strip()
               for key in ("action_text", "content_text")):
            raise ValueError("unsupported Objective contract")
        if any(not isinstance(value, dict) or not value for value in (
            json.loads(objective["condition_json"]), json.loads(objective["criterion_json"]),
        )):
            raise ValueError("unsupported Objective contract")
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("malformed Objective contract") from exc
    bindings = get_objective_bindings(conn, objective_version_id)
    if not bindings and _is_material_free(objective):
        # A material-free Objective has no material identity to admit: the frozen
        # criterion text is the whole target, so there is no LearningUnit scope.
        if learning_unit_id is not None:
            raise ValueError("a material-free Objective has no LearningUnit scope")
        try:
            retrieval_task(objective)
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError("material-free Objective has no executable criterion") from exc
        return {"objective": dict(objective), "scope": None, "materialFree": True}
    tuples = {(b["learning_unit_id"], b["document_id"], b["content_revision_id"]) for b in bindings}
    unit = require_current_unit(conn, learning_unit_id)
    if unit is None or (unit["id"], unit["document_id"], unit["content_revision_id"]) not in tuples:
        raise ValueError("Question LU must belong to exact ObjectiveVersion bindings")
    try:
        grounding = json.loads(objective["grounding_snapshot_json"])
        sources = grounding["sources"]
        if grounding["formatVersion"] != 1 or not isinstance(sources, list) or not sources:
            raise ValueError("invalid Objective grounding")
        scopes: dict[str, questions._LearningUnitEvidenceScope] = {}
        selected: dict[str, dict] = {}
        source_bindings = set()
        seen = set()
        for source in sources:
            source_tuple = (source["learningUnitId"], source["documentId"], source["contentRevisionId"])
            if source_tuple not in tuples:
                raise ValueError("grounding does not match exact bindings")
            source_bindings.add(source_tuple)
            document = conn.execute("SELECT * FROM documents WHERE id = ?", (source["documentId"],)).fetchone()
            require_revision(conn, source["documentId"], source["contentRevisionId"])
            if document is None or document["status"] != "ready":
                raise ValueError("Objective grounding requires ready available Documents")
            source_unit = require_current_unit(conn, source["learningUnitId"])
            if source_unit is None or (source_unit["document_id"], source_unit["content_revision_id"]) != source_tuple[1:]:
                raise ValueError("invalid exact grounding LU")
            if source_unit["id"] not in scopes:
                scopes[source_unit["id"]] = questions._build_learning_unit_evidence_scope(
                    conn, unit_row=source_unit, source_refs=json.loads(source_unit["source_refs_json"]),
                )
            scope = scopes[source_unit["id"]]
            chunk_id = source["chunkId"]
            if not scope.resolved or chunk_id not in scope.allowed_chunk_ids:
                raise ValueError("Objective grounding outside current LU scope")
            chunk = scope.material_by_chunk[chunk_id]
            if (source["text"], source["pageStart"], source["pageEnd"], source["section"]) != (
                chunk["content"], chunk["page_start"], chunk["page_end"], chunk["section"],
            ) or not isinstance(source["text"], str) or not source["text"].strip():
                raise ValueError("Objective grounding no longer matches current material")
            locator = (source_unit["id"], chunk_id)
            if locator in seen:
                raise ValueError("duplicate Objective grounding source")
            seen.add(locator)
            if source_unit["id"] == learning_unit_id:
                selected[chunk_id] = chunk
        if source_bindings != tuples or not selected:
            raise ValueError("empty or incomplete Objective grounding scope")
        refs = [{"chunkId": c["id"], "page": c["page_start"],
                 "excerpt": canonical_chunk_excerpt(c["content"])} for c in selected.values()]
        bounded = questions._LearningUnitEvidenceScope(unit["document_id"], selected, refs)
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("malformed Objective grounding") from exc
    return {"objective": dict(objective), "scope": bounded}


def _is_material_free(objective: Any) -> bool:
    """The frozen grounding says, in so many words, that no material is involved."""
    try:
        return material_free_grounding(json.loads(objective["grounding_snapshot_json"]))
    except (KeyError, TypeError, ValueError):
        return False


MATERIAL_KEYS = frozenset({
    "documentId", "contentRevisionId", "learningUnitId", "chunkId", "page", "excerpt", "text",
})


def _declares_material(value: object) -> bool:
    if isinstance(value, list):
        return any(_declares_material(child) for child in value)
    if isinstance(value, dict):
        if MATERIAL_KEYS & set(value) or value.get("expectedEvidenceChunkIds"):
            return True
        return any(_declares_material(child) for child in value.values())
    return False


def _admit_material_free_question(admission: dict, question: Any) -> dict:
    """A material-free Instrument names no Document, LearningUnit or chunk."""
    objective = admission["objective"]
    criterion = json.loads(objective["criterion_json"])
    task = retrieval_task(objective)
    learner_contract = questions.require_learner_text_contract(question)
    try:
        refs = json.loads(question["source_refs_json"])
        evaluation = json.loads(question["evaluation_json"])
        payloads = [json.loads(question[key]) for key in (
            "options_json", "correct_answers_json", "distractors_json")]
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("malformed Question source-bearing payload") from exc
    if (question["learning_unit_id"] is not None
            or not is_app_condition(json.loads(objective["condition_json"]))
            or task["taskScope"] != "frozen_criterion_text"
            or refs != [] or any(_declares_material(value) for value in [refs, evaluation, *payloads])
            or evaluation.get("retrievalTask") != task
            or question["stem"] != task["prompt"]
            or question["interaction_mode"] != "text"
            or question["type"] != "concept_recall"
            or question["answer"] != criterion["requiredElements"][0]["acceptedTexts"][0]
            or learner_contract.standard_answer != question["answer"].strip()):
        raise ValueError("material-free instrument alignment is unproven")
    return admission


def admit_objective_question(conn: sqlite3.Connection, question: Any) -> dict[str, Any]:
    admission = load_objective_scope(conn, question["objective_version_id"], question["learning_unit_id"])
    if admission.get("materialFree"):
        return _admit_material_free_question(admission, question)
    scope = admission["scope"]
    unit = require_current_unit(conn, question["learning_unit_id"])
    try:
        refs = json.loads(question["source_refs_json"])
        if questions._validate_llm_source_refs(refs, evidence_scope=scope) is None:
            raise ValueError("Question refs must close within Objective grounding")
        # Inspect every existing JSON source-bearing field, including nested
        # evaluation refs; hidden options are still instrument material.
        def validate(value: object) -> None:
            if isinstance(value, list):
                for child in value:
                    validate(child)
            elif isinstance(value, dict):
                for key, expected in (("documentId", unit["document_id"]),
                                      ("contentRevisionId", unit["content_revision_id"]),
                                      ("learningUnitId", unit["id"])):
                    if key in value and value[key] != expected:
                        raise ValueError("material metadata outside exact Question scope")
                if "chunkId" in value or "page" in value or "excerpt" in value:
                    ref = {"chunkId": value.get("chunkId"), "page": value.get("page"),
                           "excerpt": value.get("excerpt", value.get("text"))}
                    if questions._validate_llm_source_refs([ref], evidence_scope=scope) is None:
                        raise ValueError("material locator outside Objective grounding")
                if "expectedEvidenceChunkIds" in value:
                    ids = value["expectedEvidenceChunkIds"]
                    if (not isinstance(ids, list) or any(not isinstance(i, str) or i not in scope.allowed_chunk_ids for i in ids)):
                        raise ValueError("expected evidence outside Objective grounding")
                for child in value.values():
                    validate(child)
        for key in ("source_refs_json", "options_json", "evaluation_json", "correct_answers_json", "distractors_json"):
            validate(json.loads(question[key]))
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("malformed Question source-bearing payload") from exc
    learner_contract = questions.require_learner_text_contract(question)
    criterion = json.loads(admission["objective"]["criterion_json"])
    if criterion.get("type") == "retrieval_text_set_v1":
        task = retrieval_task(admission["objective"])
        if (not is_app_condition(json.loads(admission["objective"]["condition_json"]))
                or json.loads(question["evaluation_json"]).get("retrievalTask") != task
                or question["stem"] != task["prompt"]
                or question["interaction_mode"] != "text"
                or question["type"] != "concept_recall"
                or question["answer"] != criterion["requiredElements"][0]["acceptedTexts"][0]
                or learner_contract.standard_answer != question["answer"].strip()
                or {ref["chunkId"] for ref in refs} != scope.allowed_chunk_ids):
            raise ValueError("objective retrieval instrument alignment is unproven")
    return admission


def generate_questions_for_objective(
    objective_version_id: str, learning_unit_id: str | None = None, *, db_path: Path | str,
    max_questions: int = 1, llm_client: LLMClient | None = None,
) -> list[questions.GeneratedQuestion]:
    """Generate detached candidates; save_questions performs atomic admission.

    With no client, use the small retrieval template. With a client, failure is
    explicit and never falls back to generic or rule generation. A material-free
    Objective takes no LearningUnit and uses only its frozen criterion text.
    """
    if type(max_questions) is not int or max_questions < 1:
        raise ValueError("max_questions must be positive")
    with closing(get_connection(Path(db_path))) as conn:
        conn.execute("BEGIN")
        admission = load_objective_scope(conn, objective_version_id, learning_unit_id)
        unit = _current_unit(conn, learning_unit_id)
    return _generate_objective_questions(admission, unit, max_questions, llm_client)


def generate_questions_for_objective_in_connection(
    conn: sqlite3.Connection, objective_version_id: str, learning_unit_id: str | None = None, *,
    max_questions: int = 1, llm_client: LLMClient | None = None,
) -> list[questions.GeneratedQuestion]:
    """Generate against one caller-owned snapshot; saving repeats admission."""
    if not conn.in_transaction:
        raise ValueError("objective generation requires a transaction")
    admission = load_objective_scope(conn, objective_version_id, learning_unit_id)
    unit = _current_unit(conn, learning_unit_id)
    return _generate_objective_questions(admission, unit, max_questions, llm_client)


def _current_unit(conn: sqlite3.Connection, learning_unit_id: str | None) -> dict | None:
    unit = current_unit_if_bound(conn, learning_unit_id)
    return None if unit is None else dict(unit)


def _generate_objective_questions(
    admission: dict, unit: dict | None, max_questions: int, llm_client: LLMClient | None,
) -> list[questions.GeneratedQuestion]:
    if type(max_questions) is not int or max_questions < 1:
        raise ValueError("max_questions must be positive")
    objective_version_id = admission["objective"]["id"]
    learning_unit_id = unit["id"] if unit is not None else None
    objective, scope = admission["objective"], admission["scope"]
    condition, criterion = json.loads(objective["condition_json"]), json.loads(objective["criterion_json"])
    contract = {"action": objective["action_text"], "content": objective["content_text"],
                "condition": condition, "criterion": criterion}
    if admission.get("materialFree"):
        if llm_client is not None or not is_app_condition(condition):
            raise ValueError("unsupported material-free instrument generation contract")
        task = retrieval_task(objective)
        generated = [questions._text_question(
            id="pending", learning_unit_id=None, question_type="concept_recall",
            stem=task["prompt"], answer=criterion["requiredElements"][0]["acceptedTexts"][0],
            explanation="目标文本来自此 exact ObjectiveVersion 的冻结判据。",
            source_refs=[], rubric="完整文本精确匹配", difficulty_level="L1",
        )]
        generated[0].evaluation["retrievalTask"] = task
    elif criterion.get("type") == "retrieval_text_set_v1":
        if not is_app_condition(condition) or llm_client is not None:
            raise ValueError("unsupported executable retrieval generation contract")
        task = retrieval_task(objective)
        if task["taskScope"] != "whole_grounded_text_single_lu":
            # A multi-source material set has no single-LU delivery to generate.
            raise ValueError("material set instrument generation is not executable")
        generated = [questions._text_question(
            id="pending", learning_unit_id=learning_unit_id, question_type="concept_recall",
            stem=task["prompt"], answer=criterion["requiredElements"][0]["acceptedTexts"][0],
            explanation="目标文本来自此 exact ObjectiveVersion 的冻结材料。",
            source_refs=scope.material_refs, rubric="完整文本精确匹配", difficulty_level="L1",
        )]
        generated[0].evaluation["retrievalTask"] = task
    elif llm_client is not None:
        # Reuse the opaque transport and candidate validator. Supply neither LU
        # summary nor key points/difficulties as extra material.
        result = generate_question_candidates_with_llm(
            learning_unit_title=objective["content_text"], learning_unit_summary="",
            key_points=[], difficulties=[], chunks=questions._build_llm_context_chunks(evidence_scope=scope),
            source_refs=scope.material_refs, llm_client=llm_client, max_questions=max_questions,
            objective_contract=contract,
        )
        if result.status != "generated":
            raise ValueError(f"objective-aware LLM generation failed: {result.status}")
        generated = []
        for index, candidate in enumerate(result.candidates[:max_questions], 1):
            # This path observes retrieval, not application/judgment constructs.
            if not isinstance(candidate.payload, dict) or candidate.payload.get("question_type") != "concept_recall":
                raise ValueError("objective-aware candidate must be concept_recall")
            refs = candidate.payload.get("source_refs")
            if (not isinstance(refs, list) or not refs
                    or any(not isinstance(ref, dict) or set(ref) != {"chunkId", "page", "excerpt"} for ref in refs)):
                raise ValueError("objective-aware candidate requires exact source locator fields")
            question = questions._build_generated_question_from_llm_candidate(
                learning_unit_id=learning_unit_id, unit_title=objective["content_text"],
                candidate=candidate, index=index, evidence_scope=scope,
            )
            if question is None:
                raise ValueError("objective-aware candidate admission failed")
            generated.append(question)
    else:
        required = criterion.get("required") if isinstance(criterion, dict) else None
        if (condition != {"sourceAccess": "closed"} or set(criterion) != {"required"}
                or not isinstance(required, list) or not required
                or any(not isinstance(s, str) or not s.strip() for s in required)):
            raise ValueError("unsupported retrieval rule contract; use an explicit LLM client")
        answer = "\n".join(chunk["content"] for chunk in scope.material_by_chunk.values())
        generated = [questions._text_question(
            id="pending", learning_unit_id=learning_unit_id, question_type="concept_recall",
            stem=f"请在不查阅资料的条件下，{objective['action_text']}「{objective['content_text']}」。要求：{'；'.join(required)}。",
            answer=answer, explanation="标准文本来自该 ObjectiveVersion 为此单元选定的材料。",
            source_refs=scope.material_refs, rubric="；".join(required), difficulty_level="L1",
        )]
    if not generated:
        raise ValueError("objective-aware generation returned no candidates")
    for question in generated:
        question.id = f"question_{uuid.uuid4().hex}"
        question.objective_version_id = objective_version_id
        question.content_revision_id = None if unit is None else unit["content_revision_id"]
        question.generation_path = (
            "objective_criterion_text_rule" if admission.get("materialFree")
            else "objective_llm" if llm_client is not None else "objective_retrieval_rule")
        questions.require_learner_text_contract(questions._serialized_question_values(question))
    return generated
