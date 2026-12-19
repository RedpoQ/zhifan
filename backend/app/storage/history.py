"""Slice 0A boundaries: historical facts are readable, execution is current-only.

Snapshots are bounded instrument context, not document version retention.
No learner-state interpretation belongs in this module.

The one status rule that does live here is ownership of *operational
projections*: which rows a current view may see. Those queries filter on the
shared ``learning_units.status`` constant — they do not invent a vocabulary and
do not decide anything the domain services have not already decided. They sit
here because ``repositories.py`` is at its file-size ceiling (G11), and the
import direction (repositories → history) is the permitted one within storage.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypedDict

from app.models.answer_submission import DECLARED_OBSERVATION_KIND
from app.models.instrument_snapshot import read_instrument_snapshot
from app.models.learning_unit_status import UNIT_STATUS_ACTIVE


class SupersededScopeError(ValueError):
    def __init__(self, message: str = "资料已重新解析，旧学习内容不能继续执行，请返回当前资料。") -> None:
        super().__init__(message)


def require_revision(conn: sqlite3.Connection, document_id: str, expected: str) -> None:
    row = conn.execute(
        "SELECT current_content_revision_id FROM documents WHERE id = ?", (document_id,)
    ).fetchone()
    if row is None or not expected or row[0] != expected:
        raise SupersededScopeError()


def require_unit_in_current_revision(
    conn: sqlite3.Connection, unit_id: str, *, allow_retained: bool = False
) -> sqlite3.Row | None:
    row = conn.execute("SELECT * FROM learning_units WHERE id = ?", (unit_id,)).fetchone()
    if row is not None and not allow_retained:
        require_revision(conn, row["document_id"], row["content_revision_id"])
    return row


def require_current_unit(
    conn: sqlite3.Connection, unit_id: str, *, allow_retained: bool = False
) -> sqlite3.Row | None:
    row = require_unit_in_current_revision(conn, unit_id, allow_retained=allow_retained)
    if row is not None and row["status"] != UNIT_STATUS_ACTIVE:
        raise SupersededScopeError("学习章节已不可用，请返回当前资料。")
    return row


def require_current_question(
    conn: sqlite3.Connection, question_id: str, *, allow_retained: bool = False
) -> sqlite3.Row | None:
    row = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    if row is not None:
        require_current_unit(conn, row["learning_unit_id"], allow_retained=allow_retained)
    return row


def is_source_bound_recall(question: Any) -> bool:
    snapshot = read_instrument_snapshot(question['instrument_snapshot_json'])
    return snapshot.generation_path == 'source_bound_recall_v1'


def is_self_checked_task(question: Any) -> bool:
    snapshot = read_instrument_snapshot(question['instrument_snapshot_json'])
    return snapshot.generation_path in {
        'source_bound_recall_v1', 'grounded_ai_learning_v1',
    }


def current_unit_if_bound(
    conn: sqlite3.Connection, unit_id: str | None,
) -> sqlite3.Row | None:
    """A material-free Question has no LearningUnit to resolve; never fabricate one."""
    return None if unit_id is None else require_current_unit(conn, unit_id)


def require_answerable_question(
    conn: sqlite3.Connection, question_id: str, allow_retained: bool = False
) -> sqlite3.Row | None:
    question = conn.execute('SELECT * FROM questions WHERE id = ?', (question_id,)).fetchone()
    if question is not None and is_self_checked_task(question):
        payload = read_instrument_snapshot(question['instrument_snapshot_json']).data
        snapshot = _validate_instrument_snapshot(conn, question, payload)
        reference = snapshot.get('evaluationCriterion', {}).get('referenceReading', {})
        if (reference.get('status') not in {'RESOLVED', 'PAGE_SCOPE'} or not reference.get('blocks')
                or reference.get('contentRevisionId') != snapshot.get('contentRevisionId')
                or reference.get('documentId') != snapshot.get('documentId')
                or reference.get('learningUnitId') != snapshot.get('learningUnitId')):
            raise ValueError('frozen recall reference unavailable')
        return question
    return require_current_question(conn, question_id, allow_retained=allow_retained)


def is_current_unit(conn: sqlite3.Connection, unit_id: str) -> bool:
    return conn.execute(
        """SELECT 1 FROM learning_units lu JOIN documents d ON d.id = lu.document_id
           WHERE lu.id = ? AND lu.content_revision_id = d.current_content_revision_id
             AND lu.status = ?""",
        (unit_id, UNIT_STATUS_ACTIVE),
    ).fetchone() is not None


def sidecar_directory(document_dir: Path, revision: str) -> Path:
    # Baselines/imports use the pre-existing flat files. Reprocess candidates
    # never replace them; SQLite's revision identifies the published directory.
    return document_dir / "revisions" / revision if revision.startswith("revision_") else document_dir


def _json(value: object, default: Any) -> Any:
    try:
        return json.loads(str(value)) if value else default
    except (ValueError, TypeError):
        return default


def instrument_snapshot(
    conn: sqlite3.Connection,
    question: Any,
    *,
    legacy: bool,
    generation_path: str = "unknown",
    admitted_scope: Any = None,
    objective_bound: bool = False,
) -> dict[str, Any]:
    unit = conn.execute(
        "SELECT * FROM learning_units WHERE id = ?", (question["learning_unit_id"],)
    ).fetchone()
    doc = None
    if unit is not None:
        doc = conn.execute("SELECT * FROM documents WHERE id = ?", (unit["document_id"],)).fetchone()
    limitations = ["bounded_instrument_context_only"]
    if unit is None:
        # A material-free Objective has no source context to recover. Name the
        # absence instead of reconstructing identities it never had.
        limitations.append("no_material_scope")
    if legacy:
        limitations += ["legacy_reconstruction_not_original_capture", "historical_delivery_unknown",
                         "historical_generation_and_scorer_versions_unknown"]
    refs = _json(question["source_refs_json"], [])
    contexts = []
    # The generator receives only this LU's material, never the full document.
    if unit is None:
        candidates = []
    else:
        scope_refs = (
            getattr(admitted_scope, "material_refs", [])
            if objective_bound else _json(unit["source_refs_json"], [])
        )
        candidates = (scope_refs if isinstance(scope_refs, list) else [])
        if not objective_bound:
            candidates += refs if isinstance(refs, list) else []
    seen = set()
    for ref in candidates:
        if not isinstance(ref, dict):
            limitations.append("invalid_source_ref")
            continue
        chunk_id = ref.get("chunkId")
        chunk = conn.execute(
            "SELECT * FROM chunks WHERE id = ? AND document_id = ?", (chunk_id, doc["id"])
        ).fetchone()
        if (chunk is None or unit["content_revision_id"] is None
                or unit["content_revision_id"] != doc["current_content_revision_id"]):
            limitations.append("source_context_unrecoverable")
            continue
        excerpt = ref.get("excerpt")
        canonical_excerpt = chunk["content"][:150].replace("\n", " ").strip()
        if len(chunk["content"]) > 150:
            canonical_excerpt += "..."
        if (not isinstance(excerpt, str) or not excerpt or
                (excerpt not in chunk["content"] and excerpt != canonical_excerpt) or
                type(ref.get("page")) is not int or
                not chunk["page_start"] <= ref["page"] <= chunk["page_end"]):
            limitations.append("source_excerpt_unverified")
            continue
        if chunk_id not in seen:
            seen.add(chunk_id)
            contexts.append({"chunkId": chunk_id, "pageStart": chunk["page_start"],
                             "pageEnd": chunk["page_end"], "section": chunk["section"],
                             "text": chunk["content"]})
    fingerprint = None
    if not legacy and doc is not None:
        metadata = sidecar_directory(Path(doc["file_path"]).parent, doc["current_content_revision_id"]) / "metadata.json"
        if metadata.exists():
            fingerprint = _json(metadata.read_text(encoding="utf-8"), {}).get("sourceFingerprint")
    # Legacy declared interaction metadata is not proof of actual delivery.
    standard_text = None
    delivery = {"mode": "unknown", "visibleOptions": None, "stem": question["stem"]}
    if not legacy:
        from app.models.question_delivery import learner_delivery, learner_delivery_stem, require_learner_text_contract
        standard_text = require_learner_text_contract(question).standard_answer
        mode, options = learner_delivery(question)
        delivery = {"mode": mode, "visibleOptions": options, "stem": learner_delivery_stem(question)}
    return {
        "formatVersion": 1, "id": f"instrument:{question['id']}:v1",
        "capturedAt": datetime.now(UTC).isoformat(), "legacyReconstruction": legacy,
        "questionId": question["id"], "documentId": doc["id"] if doc is not None else None,
        "learningUnitId": unit["id"] if unit is not None else None,
        "contentRevisionId": unit["content_revision_id"] if unit is not None else None,
        "delivery": delivery, "declaredInteractionMode": question["interaction_mode"],
        "type": question["type"], "answer": question["answer"], "standardTextAnswer": standard_text,
        "correctAnswers": _json(question["correct_answers_json"], []),
        "declaredOptions": _json(question["options_json"], []),
        "explanation": question["explanation"], "evaluationCriterion": _json(question["evaluation_json"], {}),
        "sourceRefs": refs, "context": contexts,
        **({} if objective_bound or unit is None else {
            "learningUnitContext": {"title": unit["title"], "summary": unit["summary"],
                                    "keyPoints": _json(unit["key_points_json"], []),
                                    "difficulties": _json(unit["difficulties_json"], [])},
        }),
        "sourceFingerprint": fingerprint,
        "contextFingerprint": hashlib.sha256(json.dumps(contexts, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
        "generation": {"path": generation_path, "version": "question_generation_v1" if generation_path != "unknown" else None},
        "completeness": "recoverable_subset" if legacy or len(set(limitations)) > 1 else "bounded_capture",
        "limitations": sorted(set(limitations)),
    }


def _validate_instrument_snapshot(
    conn: sqlite3.Connection, question: Any, snapshot: dict[str, Any],
) -> dict[str, Any]:
    version = snapshot.get("formatVersion")
    if (type(version) is not int or version not in (1, 2, 3)
            or snapshot.get("id") != f"instrument:{question['id']}:v{version}"):
        raise ValueError("invalid instrument snapshot identity or format version")
    if version == 3:
        # A material-free Instrument names no Document, LearningUnit or chunk.
        if (snapshot.get("questionId") != question["id"]
                or question["learning_unit_id"] is not None):
            raise ValueError("v3 instrument snapshot question identity is inconsistent")
        if (snapshot.get("learningUnitId"), snapshot.get("documentId"),
                snapshot.get("contentRevisionId")) != (None, None, None):
            raise ValueError("material-free v3 instrument snapshot declares material identity")
        if snapshot.get("instrumentFamily") != "criterion_text_v1":
            raise ValueError("v3 instrument snapshot family is inconsistent")
    elif version == 2:
        if (snapshot.get("questionId") != question["id"]
                or snapshot.get("learningUnitId") != question["learning_unit_id"]):
            raise ValueError("v2 instrument snapshot question identity is inconsistent")
        unit = None if question["learning_unit_id"] is None else conn.execute(
            "SELECT document_id, content_revision_id FROM learning_units WHERE id = ?",
            (question["learning_unit_id"],),
        ).fetchone()
        if question["learning_unit_id"] is None:
            if snapshot.get("documentId") is not None or snapshot.get("contentRevisionId") is not None:
                raise ValueError("material-free v2 instrument snapshot declares material identity")
        elif unit is None or (snapshot.get("documentId"), snapshot.get("contentRevisionId")) != (
            unit["document_id"], unit["content_revision_id"],
        ):
            raise ValueError("v2 instrument snapshot material identity is inconsistent")
    keys = set(question.keys()) if hasattr(question, "keys") else set(question)
    objective_version_id = question["objective_version_id"] if "objective_version_id" in keys else None
    target = snapshot.get("objectiveTarget")
    if objective_version_id is None:
        if version in (2, 3) and ("objectiveTarget" not in snapshot or target is not None):
            raise ValueError("unbound question snapshot has an objective target")
        return snapshot
    if version not in (2, 3) or not isinstance(target, dict):
        raise ValueError("objective-bound question requires a v2 or v3 objective target")
    expected_keys = {"objectiveId", "objectiveVersionId", "constructFamily", "bindingSemantics"}
    if (set(target) != expected_keys
            or target.get("objectiveVersionId") != objective_version_id
            or target.get("bindingSemantics") != "designed_to_observe"):
        raise ValueError("objective-bound question snapshot target is inconsistent")
    objective = conn.execute(
        "SELECT objective_id, construct_family FROM objective_versions WHERE id = ?",
        (objective_version_id,),
    ).fetchone()
    if objective is None or (target.get("objectiveId"), target.get("constructFamily")) != (
        objective["objective_id"], objective["construct_family"],
    ):
        raise ValueError("objective-bound question snapshot does not match its Objective version")
    return snapshot


def instrument_snapshot_v2(
    conn: sqlite3.Connection,
    question: Any,
    *,
    generation_path: str,
    objective_target: dict[str, str] | None = None,
    admitted_scope: Any = None,
) -> dict[str, Any]:
    """Capture a new instrument, optionally bounded to an admitted Objective scope."""
    from app.models.question_delivery import LearnerTextContractError
    try:
        snapshot = instrument_snapshot(
            conn, question, legacy=False, generation_path=generation_path,
            admitted_scope=admitted_scope, objective_bound=objective_target is not None,
        )
    except LearnerTextContractError:
        # Legacy direct repository callers may leave generation metadata
        # unknown for historical question shapes. Preserve that unbound path
        # with unknown delivery while keeping new rows explicitly v2.
        if objective_target is not None or generation_path != "unknown":
            raise
        snapshot = instrument_snapshot(
            conn, question, legacy=True, generation_path=generation_path,
            admitted_scope=admitted_scope, objective_bound=False,
        )
        snapshot["legacyReconstruction"] = False
        snapshot["limitations"] = sorted(
            set(snapshot["limitations"])
            - {"legacy_reconstruction_not_original_capture", "historical_delivery_unknown",
               "historical_generation_and_scorer_versions_unknown"}
            | {"learner_text_contract_unavailable"}
        )
        snapshot["generation"] = {
            "path": generation_path,
            "version": "question_generation_v1" if generation_path != "unknown" else None,
        }
    snapshot["formatVersion"] = version = (
        3 if objective_target is not None and question["learning_unit_id"] is None else 2)
    snapshot["id"] = f"instrument:{question['id']}:v{version}"
    snapshot["objectiveTarget"] = objective_target
    if version == 3:
        # Only the material-free family can reach v3: a material Instrument always
        # names exactly one LearningUnit, and its v2 bytes stay untouched.
        snapshot["instrumentFamily"] = "criterion_text_v1"
    if generation_path == 'source_bound_recall_v1':
        snapshot['generation']['version'] = 'source_bound_recall_v1'
    if generation_path == 'grounded_ai_learning_v1':
        criterion = snapshot['evaluationCriterion']
        snapshot['generation'] = {'path': generation_path, 'version': generation_path,
                                  **criterion['generationProvenance']}
        snapshot['context'] = criterion['aiContext']
        snapshot['contextFingerprint'] = hashlib.sha256(json.dumps(snapshot['context'], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return snapshot


def ensure_instrument_snapshot(conn: sqlite3.Connection, question: Any) -> dict[str, Any]:
    if question["instrument_snapshot_json"]:
        snapshot = json.loads(question["instrument_snapshot_json"])
        if not isinstance(snapshot, dict):
            raise ValueError("invalid instrument snapshot")
        return _validate_instrument_snapshot(conn, question, snapshot)
    snapshot = instrument_snapshot(conn, question, legacy=True)
    conn.execute("UPDATE questions SET instrument_snapshot_json = ? WHERE id = ? AND instrument_snapshot_json IS NULL",
                 (json.dumps(snapshot, ensure_ascii=False), question["id"]))
    return _validate_instrument_snapshot(conn, question, snapshot)


class ObservationContext(TypedDict):
    formatVersion: int
    observationKind: Literal[
        "unknown", "performance", "skip", "self_report", "unknown_declared"
    ]
    instrumentSnapshotId: str
    legacyReconstruction: bool
    scorer: dict[str, str | int | None]
    evaluationCriterion: str | dict[str, Any]
    limitations: list[str]
    assistance: Literal["unknown"]
    sourceAccess: Literal["unknown"]
    answerExposure: Literal["unknown"]
    familiarity: Literal["unknown", "same_instrument_previously_answered"]
    delay: Literal["unknown"]
    transfer: Literal["unknown"]


class ChoiceSelectionContext(TypedDict):
    criterion: str
    criterionVersion: int
    artifactId: str
    revision: int
    componentId: str
    selectedOptionKeys: list[str]
    selectedOptionTexts: list[str]


class CapturedObservationContext(ObservationContext, total=False):
    rawSubmission: dict[str, Any]
    deliveredInstrument: dict[str, Any]
    criterionApplicable: bool | None
    scorerRan: bool | None
    performanceResult: str | None
    provenance: str
    semanticsReconstruction: bool
    hintUsed: bool | None
    appDeliveryFacts: Mapping[str, str | None]
    reviewContext: dict[str, Any]
    choiceSelection: ChoiceSelectionContext


def observation_context(snapshot: dict[str, Any], *, legacy: bool, familiar: bool = False) -> CapturedObservationContext:
    return {
        "formatVersion": 2, "observationKind": "unknown" if legacy else "performance",
        "instrumentSnapshotId": snapshot["id"], "legacyReconstruction": legacy,
        "scorer": {"identity": None if legacy else "persisted_text_match",
                   "version": None if legacy else "v1"},
        "evaluationCriterion": "unknown" if legacy else "text_contract_match",
        "limitations": ["legacy_context_unknown"] if legacy else ["text_similarity_is_not_competence", "no_independence_measurement"],
        "assistance": "unknown", "sourceAccess": "unknown", "answerExposure": "unknown",
        "familiarity": "same_instrument_previously_answered" if familiar and not legacy else "unknown",
        "delay": "unknown", "transfer": "unknown",
        "criterionApplicable": None if legacy else True,
        "scorerRan": None if legacy else True,
        "performanceResult": None,
        "provenance": "legacy_reconstruction" if legacy else "answer_api",
    }


def declared_observation(
    context: CapturedObservationContext, action: str
) -> CapturedObservationContext:
    """Record a declared limit instead of a measurement.

    ``skip`` and ``unknown_declared`` are the two honest non-performance
    actions: no criterion ran, so no performance result, evaluation or scorer
    identity belongs to this Attempt. They differ only in which limit the
    learner stated, and neither is a failure or evidence of mastery.
    """
    declared: CapturedObservationContext = {**context}
    declared["observationKind"] = DECLARED_OBSERVATION_KIND[action]
    declared["criterionApplicable"] = False
    declared["scorer"] = {"identity": None, "version": None}
    declared["evaluationCriterion"] = "not_applicable"
    return declared


def upgrade_observation_context(context: dict[str, Any]) -> dict[str, Any]:
    """Add semantics without guessing historical intent or changing raw facts.

    0A's answer_submission also captured the UI's textual skip sentinel. Its
    pipeline provenance therefore cannot prove a performance observation.
    """
    if context.get("formatVersion", 1) >= 2:
        return context
    return {
        **context,
        "formatVersion": 2,
        "observationKind": "unknown",
        "previousObservationKind": context.get("observationKind", "unknown"),
        "criterionApplicable": None,
        "scorerRan": True if context.get("observationKind") == "answer_submission" else None,
        "performanceResult": None,
        "provenance": "legacy_reconstruction",
        "semanticsReconstruction": True,
        "limitations": list(dict.fromkeys(context.get("limitations", []) + ["historical_submission_intent_unknown"])),
    }


def learner_observation(context: Mapping[str, Any]) -> dict[str, Any]:
    """Explicit allowlist: never serialize snapshot, raw answers or criteria."""
    context = upgrade_observation_context(dict(context))
    return {key: context.get(key) for key in (
        "observationKind", "instrumentSnapshotId", "criterionApplicable",
        "scorerRan", "performanceResult", "provenance", "legacyReconstruction",
    )}


def _snapshot_field(path: str, fallback: str) -> str:
    """One snapshot field with ``dict.get`` fallback semantics.

    ``json_valid`` first, because a stored snapshot whose text is not JSON must
    read the same defaults the per-Attempt detail read derives, not raise. The
    ``json_type`` test keeps a key that exists with a null value distinct from
    an absent key, matching ``.get(key, fallback)``.
    """
    return (
        f"CASE WHEN json_valid(q.instrument_snapshot_json) THEN "
        f"CASE WHEN json_type(q.instrument_snapshot_json, '{path}') IS NOT NULL "
        f"THEN json_extract(q.instrument_snapshot_json, '{path}') ELSE {fallback} END "
        f"ELSE {fallback} END"
    )


def _activity_field() -> str:
    """``rawSubmission.action``, else ``observationKind``, else ``unknown``."""
    return (
        "CASE WHEN json_valid(a.observation_context_json) THEN "
        "CASE WHEN json_type(a.observation_context_json, '$.rawSubmission.action') IS NOT NULL "
        "THEN json_extract(a.observation_context_json, '$.rawSubmission.action') "
        "WHEN json_type(a.observation_context_json, '$.observationKind') IS NOT NULL "
        "THEN json_extract(a.observation_context_json, '$.observationKind') "
        "ELSE 'unknown' END "
        "ELSE 'unknown' END"
    )


ATTEMPT_SUMMARY_SQL = f"""
    SELECT a.id AS attemptId, a.question_id AS questionId,
           q.learning_unit_id AS learningUnitId,
           {_snapshot_field('$.contentRevisionId', 'lu.content_revision_id')} AS contentRevisionId,
           a.created_at AS answerSubmittedAt,
           {_activity_field()} AS activity,
           (SELECT s.self_assessment FROM attempt_self_assessments s
             WHERE s.attempt_id = a.id ORDER BY s.id DESC LIMIT 1) AS selfAssessment,
           (SELECT r.review_task_id FROM review_validation_attempts r
             WHERE r.answer_attempt_id = a.id LIMIT 1) AS reviewTaskId,
           {_snapshot_field('$.generation.path', "'unknown'")} AS generationPath
      FROM answer_attempts a
      JOIN questions q ON q.id = a.question_id
      JOIN learning_units lu ON lu.id = q.learning_unit_id
     WHERE lu.document_id = ?
     ORDER BY a.created_at DESC, a.rowid DESC
"""


def list_attempt_summaries(conn: sqlite3.Connection, document_id: str) -> list[dict[str, Any]]:
    """History-list projection of a document's Attempts, newest first.

    Only the list fields are read: reference text, the frozen answer and the
    self-check history stay in the per-Attempt detail read. The snapshot and
    observation-context fields the list shows are projected inside SQLite, so
    one list request never materialises a full snapshot per record.

    Append-only ``rowid`` breaks ``created_at`` ties by insertion order.
    """
    rows = conn.execute(ATTEMPT_SUMMARY_SQL, (document_id,)).fetchall()
    return [dict(row) for row in rows]


REVIEW_TASK_SELECT = """
SELECT
  rt.*,
  wi.concept,
  wi.missing_point,
  wi.error_reason,
  wi.source_refs_json,
  lu.title AS learning_unit_title,
  q.stem AS question_stem
FROM review_tasks rt
JOIN weakness_items wi ON wi.id = rt.weakness_item_id
JOIN learning_units lu ON lu.id = rt.learning_unit_id
JOIN questions q ON q.id = rt.question_id
"""


# Explicit operational projections. Raw getters/lists above remain historical reads.
def list_current_learning_units(conn: sqlite3.Connection, document_id: str, *,
                                include_inactive: bool = False) -> list[sqlite3.Row]:
    return list(conn.execute("""SELECT lu.* FROM learning_units lu JOIN documents d ON d.id = lu.document_id
        WHERE lu.document_id = ? AND lu.content_revision_id = d.current_content_revision_id
          AND (? OR lu.status = ?) ORDER BY lu.created_at, lu.id""",
        (document_id, include_inactive, UNIT_STATUS_ACTIVE)).fetchall())


def list_current_weakness_items(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    return list(conn.execute("""SELECT wi.* FROM weakness_items wi
        JOIN learning_units lu ON lu.id = wi.learning_unit_id JOIN documents d ON d.id = lu.document_id
        WHERE wi.document_id = ? AND lu.content_revision_id = d.current_content_revision_id
          AND lu.status = ? ORDER BY wi.created_at DESC, wi.id DESC""",
        (document_id, UNIT_STATUS_ACTIVE)).fetchall())


def list_current_review_tasks(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    return list(conn.execute(REVIEW_TASK_SELECT + """
        JOIN documents d ON d.id = lu.document_id
        WHERE rt.document_id = ? AND lu.content_revision_id = d.current_content_revision_id
          AND lu.status = ?
        ORDER BY CASE rt.status WHEN 'in_progress' THEN 0 WHEN 'pending' THEN 1 WHEN 'awaiting_validation' THEN 2 ELSE 3 END,
        rt.created_at DESC, rt.id DESC""",
        (document_id, UNIT_STATUS_ACTIVE)).fetchall())
