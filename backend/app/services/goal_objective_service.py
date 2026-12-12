"""Slice 1A definition contracts and bounded historical material grounding.

Sealing means a complete immutable definition set, never a competence claim.
No Question binding, Evidence interpretation or learner-state inference.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path, PureWindowsPath
from typing import Any

from app.services.evidence_aggregation_service import claim_profile_in_connection
from app.services.goal_intent_service import (
    GoalError,
    get_goal as read_goal_detail,
    require_writable,
)
from app.services.question_service import _build_learning_unit_evidence_scope
from app.services.retrieval_contract import APP_CONDITION
from app.storage import database as storage_database
from app.storage import goal_intent_repository as intent_repository
from app.storage import goal_objective_repository as repository
from app.storage.database import get_connection, get_readonly_connection
from app.storage.history import require_revision, sidecar_directory
from app.storage.repositories import get_document

# Full selected chunks, not a document copy or a silently truncated excerpt.
MAX_GROUNDING_TEXT_CHARS = 16_000
MAX_GROUNDING_SOURCES = 32

#: Refusal texts of the Goal membership rules. Named once so the linking entry
#: point maps them to frozen API codes instead of restating the rule's wording.
REFUSAL_SEALED_VERSION_MISSING = "Goal membership requires an exact sealed ObjectiveVersion"
REFUSAL_OUTSIDE_SCOPE = "Objective material is outside the Goal scope"
REFUSAL_OBJECTIVE_TWICE = "Goal can adopt only one version per Objective identity"


def default_db_path() -> Path:
    """One resolution point for callers that only adapt a request to this domain.

    Resolved through the module, not a by-value import, so a test that redirects
    the default root is honoured here too.
    """
    return storage_database.get_default_database_path()


@dataclass(frozen=True)
class GroundingSelection:
    document_id: str
    content_revision_id: str
    learning_unit_id: str
    chunk_ids: tuple[str, ...]


@dataclass(frozen=True)
class ObjectiveCandidate:
    action_text: str
    content_text: str
    condition_json: str
    criterion_json: str
    construct_family: str
    sources: tuple[GroundingSelection, ...]


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be nonempty text")
    return value


def _json_object(value: object, label: str) -> str:
    """Only JSON values; detach candidate contracts from mutable caller objects."""
    def validate(item: object) -> None:
        if item is None or type(item) in (str, bool, int, float):
            return
        if type(item) is list:
            for child in item:
                validate(child)
            return
        if type(item) is dict and all(type(key) is str for key in item):
            for child in item.values():
                validate(child)
            return
        raise ValueError(f"{label} must contain only JSON values")

    if type(value) is not dict or not value:
        raise ValueError(f"{label} must be a nonempty JSON object")
    validate(value)
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)


def prepare_objective(
    *, action_text: str, content_text: str, condition: dict[str, Any] | None = None,
    criterion: dict[str, Any], sources: tuple[GroundingSelection, ...],
    construct_family: str = "retrieval_access",
) -> ObjectiveCandidate:
    """Lock-free preparation; all material is re-resolved inside the write lock.

    ``condition`` describes the delivery surface an Instrument is answered under.
    Omitting it seals the one contract the app itself delivers
    (``retrieval_contract.APP_CONDITION``), which is what the desktop UI always
    means. Any other value is stored as given: aggregation deliberately keeps a
    subset scope, and only instrument generation insists on the exact contract
    the app can actually execute.
    """
    if construct_family != "retrieval_access":
        raise ValueError("Slice 1A runtime supports retrieval_access only")
    selections = tuple(sources)
    if any(not isinstance(source, GroundingSelection) for source in selections):
        raise ValueError("grounding selections must be GroundingSelection")
    if len({source.learning_unit_id for source in selections}) != len(selections):
        raise ValueError("select each LearningUnit once")
    copied = []
    for source in selections:
        for name in ("document_id", "content_revision_id", "learning_unit_id"):
            _text(getattr(source, name), name)
        chunks = tuple(source.chunk_ids)
        if not chunks or len(set(chunks)) != len(chunks):
            raise ValueError("select nonempty distinct chunk IDs")
        for chunk in chunks:
            _text(chunk, "chunk_id")
        copied.append(GroundingSelection(
            source.document_id, source.content_revision_id, source.learning_unit_id, chunks,
        ))
    if sum(len(source.chunk_ids) for source in copied) > MAX_GROUNDING_SOURCES:
        raise ValueError("grounding too large; narrow the Objective or material selection")
    return ObjectiveCandidate(
        _text(action_text, "action_text"), _text(content_text, "content_text"),
        _json_object(APP_CONDITION if condition is None else condition, "condition"),
        _json_object(criterion, "criterion"),
        construct_family, tuple(copied),
    )


def _source_fingerprint(document: sqlite3.Row) -> str | None:
    metadata_path = sidecar_directory(
        Path(document["file_path"]).parent, document["current_content_revision_id"],
    ) / "metadata.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        fingerprint = metadata.get("sourceFingerprint") if isinstance(metadata, dict) else None
    except (OSError, ValueError, UnicodeError):
        return None
    return fingerprint if isinstance(fingerprint, str) and re.fullmatch(r"[a-fA-F0-9]{64}", fingerprint) else None


def _capture_grounding(
    conn: sqlite3.Connection, candidate: ObjectiveCandidate, timestamp: str,
) -> tuple[dict[str, Any], list[tuple[str, str, str]]]:
    if not candidate.sources:
        # No material is a definition, not a degraded material scope: the snapshot
        # says so explicitly so no reader has to infer it from an empty list.
        return {
            "formatVersion": 1, "capturedAt": timestamp, "sourceMode": "no_material",
            "limitations": ["bounded_definition_grounding_only", "no_material_scope"],
            "sources": [],
        }, []
    sources: list[dict[str, Any]] = []
    bindings = []
    limitations = {"bounded_definition_grounding_only", "parser_provenance_unknown"}
    total_chars = 0
    for selection in candidate.sources:
        document = conn.execute("SELECT * FROM documents WHERE id = ?", (selection.document_id,)).fetchone()
        require_revision(conn, selection.document_id, selection.content_revision_id)
        if document["status"] != "ready":
            raise ValueError("grounding requires a ready Document")
        unit = conn.execute("SELECT * FROM learning_units WHERE id = ?", (selection.learning_unit_id,)).fetchone()
        if unit is None or (unit["document_id"], unit["content_revision_id"]) != (
            selection.document_id, selection.content_revision_id,
        ):
            raise ValueError("LearningUnit must belong to the exact Document revision")
        try:
            refs = json.loads(unit["source_refs_json"])
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid LearningUnit material scope") from exc
        # Reuse the existing fail-closed material allowlist, not Question facts
        # or a Question -> LU -> Objective relationship.
        scope = _build_learning_unit_evidence_scope(conn, unit_row=unit, source_refs=refs)
        if not scope.resolved or not set(selection.chunk_ids) <= scope.allowed_chunk_ids:
            raise ValueError("grounding refs must close within the LearningUnit material scope")
        fingerprint = _source_fingerprint(document)
        if fingerprint is None:
            limitations.add("source_fingerprint_unknown")
        for chunk_id in selection.chunk_ids:
            chunk = scope.material_by_chunk[chunk_id]
            text = _text(chunk["content"], "grounding text")
            if (type(chunk["page_start"]) is not int or type(chunk["page_end"]) is not int
                    or not 1 <= chunk["page_start"] <= chunk["page_end"]):
                raise ValueError("invalid grounding page range")
            total_chars += len(text)
            if total_chars > MAX_GROUNDING_TEXT_CHARS:
                raise ValueError("grounding too large; narrow the Objective or material selection")
            sources.append({
                "documentId": document["id"], "contentRevisionId": selection.content_revision_id,
                "documentTitle": document["title"],
                "fileName": PureWindowsPath(document["file_name"]).name,
                "learningUnitId": unit["id"], "chunkId": chunk_id,
                "pageStart": chunk["page_start"], "pageEnd": chunk["page_end"],
                "section": chunk["section"], "text": text,
                "completeness": "full_selected_chunk",
                "sourceFingerprint": fingerprint,
                "textFingerprint": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "provenance": {"capture": "current_ready_material", "parser": None},
            })
        bindings.append((unit["id"], document["id"], selection.content_revision_id))
    return {
        "formatVersion": 1, "capturedAt": timestamp,
        "limitations": sorted(limitations), "sources": sources,
    }, bindings


def insert_objective_version(
    conn: sqlite3.Connection, candidate: ObjectiveCandidate, *, objective_id: str | None = None,
) -> dict[str, Any]:
    """Seal one version inside the caller's transaction.

    This is the entry point for a caller that already owns a transaction and a
    commit point (an orchestrator combining this write with its own row, see
    ``study_thread_objective``). ``create_objective_version`` is the standalone
    spelling for callers that own nothing yet. Both revalidate the candidate
    under the write lock, so a stale or directly constructed one cannot skip the
    checks in ``prepare_objective``.
    """
    candidate = prepare_objective(
        action_text=candidate.action_text, content_text=candidate.content_text,
        condition=json.loads(candidate.condition_json), criterion=json.loads(candidate.criterion_json),
        construct_family=candidate.construct_family, sources=candidate.sources,
    )
    if not conn.in_transaction:
        raise ValueError("sealing an Objective version requires a transaction")
    identity = _text(objective_id, "objective_id") if objective_id is not None else f"objective_{uuid.uuid4().hex}"
    version_id = f"objective_version_{uuid.uuid4().hex}"
    timestamp = datetime.now(UTC).isoformat()
    snapshot, bindings = _capture_grounding(conn, candidate, timestamp)
    repository.insert_objective_version_set(
        conn, objective_id=identity, version_id=version_id, new_identity=objective_id is None,
        action_text=candidate.action_text, content_text=candidate.content_text,
        condition_json=candidate.condition_json, criterion_json=candidate.criterion_json,
        construct_family=candidate.construct_family,
        grounding_snapshot_json=json.dumps(snapshot, ensure_ascii=False, allow_nan=False),
        bindings=bindings, timestamp=timestamp,
    )
    return dict(repository.get_objective_version(conn, version_id))


def create_objective_version(
    candidate: ObjectiveCandidate, *, db_path: Path, objective_id: str | None = None,
) -> dict[str, Any]:
    with closing(get_connection(db_path)) as conn:
        with repository.version_set_transaction(conn):
            return insert_objective_version(conn, candidate, objective_id=objective_id)


def create_goal_version(
    *, db_path: Path, outcome_text: str, mode: str, scope: dict[str, Any],
    objective_version_ids: tuple[str, ...], deadline: str | None = None,
    goal_id: str | None = None,
) -> dict[str, Any]:
    with closing(get_connection(db_path)) as conn:
        with repository.version_set_transaction(conn):
            return insert_goal_version(
                conn, outcome_text=outcome_text, mode=mode, scope=scope,
                objective_version_ids=objective_version_ids, deadline=deadline,
                goal_id=goal_id,
            )


def insert_goal_version(
    conn: sqlite3.Connection, *, outcome_text: str, mode: str, scope: dict[str, Any],
    objective_version_ids: tuple[str, ...], deadline: str | None = None,
    goal_id: str | None = None,
) -> dict[str, Any]:
    """Seal one Goal version inside the caller's transaction.

    The entry point for a caller whose own decision (which versions are still
    current, whether the goal is still writable) must not be separated from this
    write by another connection's commit. ``create_goal_version`` is the
    standalone spelling for callers that own nothing yet.
    """
    outcome_text = _text(outcome_text, "outcome_text")
    if mode not in ("exam", "mastery"):
        raise ValueError("mode must be exam or mastery")
    if deadline is not None:
        _text(deadline, "deadline")
        try:
            date.fromisoformat(deadline)
        except ValueError:
            datetime.fromisoformat(deadline)
    scope_json = _json_object(scope, "scope")
    scope = json.loads(scope_json)
    # A material scope is a durable contract, not today's Policy context.
    # An empty list is a real answer since #719: it is the scope of a Goal whose
    # only linked versions are material-free, and it claims no document at all.
    documents = scope.get("documentIds")
    if set(scope) != {"documentIds"} or type(documents) is not list:
        raise ValueError("scope must contain only a documentIds list")
    for document in documents:
        _text(document, "documentId")
    if len(set(documents)) != len(documents):
        raise ValueError("documentIds must be distinct")
    version_ids = tuple(objective_version_ids)
    for version_id in version_ids:
        _text(version_id, "objective_version_id")
    if len(set(version_ids)) != len(version_ids):
        raise ValueError("ObjectiveVersion IDs must be distinct")
    identity = _text(goal_id, "goal_id") if goal_id is not None else f"goal_{uuid.uuid4().hex}"
    version_id = f"goal_version_{uuid.uuid4().hex}"
    timestamp = datetime.now(UTC).isoformat()
    if not conn.in_transaction:
        raise ValueError("sealing a Goal version requires a transaction")
    bindings = []
    for objective_version_id in version_ids:
        objective = repository.get_objective_version(conn, objective_version_id)
        if objective is None:
            raise ValueError(REFUSAL_SEALED_VERSION_MISSING)
        grounded = repository.get_objective_bindings(conn, objective_version_id)
        # A material version must still sit inside the Goal's document scope, and
        # an empty scope can therefore never cover one. A material-free version
        # names no document (#285), so its edge identity is the Objective version
        # itself and there is no scope to check against (#719).
        if grounded and not {row["document_id"] for row in grounded} <= set(documents):
            raise ValueError(REFUSAL_OUTSIDE_SCOPE)
        bindings.append((objective["objective_id"], objective_version_id))
    if len({identity_id for identity_id, _ in bindings}) != len(bindings):
        raise ValueError(REFUSAL_OBJECTIVE_TWICE)
    repository.insert_goal_version_set(
        conn, goal_id=identity, version_id=version_id, new_identity=goal_id is None,
        outcome_text=outcome_text, mode=mode, deadline=deadline, scope_json=scope_json,
        bindings=bindings, timestamp=timestamp,
    )
    return dict(repository.get_goal_version(conn, version_id))


#: The refusal texts above, translated to the frozen API codes. One owner per
#: rule: the rules live in ``create_goal_version``, this table only names the
#: HTTP answer the goals API returns for each of them.
_REFUSAL_CODES: dict[str, tuple[str, int]] = {
    REFUSAL_SEALED_VERSION_MISSING: ("OBJECTIVE_VERSION_NOT_FOUND", 404),
    REFUSAL_OUTSIDE_SCOPE: ("EVIDENCE_SCOPE_MISMATCH", 422),
    REFUSAL_OBJECTIVE_TWICE: ("EVIDENCE_OBJECTIVE_CONFLICT", 409),
}


def link_goal_objective_versions(
    goal_id: str, *, db_path: Path, objective_version_ids: tuple[str, ...],
    document_ids: tuple[str, ...],
) -> dict[str, Any]:
    """Explicitly bind already sealed versions to a product goal.

    The caller names the exact versions and the document scope the goal covers.
    Nothing is inferred from the learner's activity, no evidence ledger is copied,
    and a sealed version is never rewritten: the link is one more Goal version
    through ``insert_goal_version``.

    A material-bearing version must still be current and inside the named scope.
    A material-free version (#285) has no document to be stale or outside, so its
    edge identity is the Objective version itself and ``documents`` may be empty
    (#719).

    Freshness, the unchanged-replay answer, the archived refusal and the write
    share one ``BEGIN IMMEDIATE`` transaction. A freshness answer read outside the
    write lock is not an answer: a reprocess could commit between the check and
    the binding and the goal would enshrine a stale scope.
    """
    versions = _distinct_ids(objective_version_ids, "要关联的能力版本不能为空。")
    documents = _document_scope(document_ids)
    with closing(get_connection(db_path)) as conn:
        with repository.version_set_transaction(conn):
            # An archived goal is history: it never adopts another version.
            require_writable(conn, goal_id)
            intent = _current_intent(conn, goal_id)

            for version_id in versions:
                version = read_objective_version_in_tx(conn, version_id)
                if version is None:
                    raise GoalError("OBJECTIVE_VERSION_NOT_FOUND", "能力版本不存在或尚未密封。", 404)
                # Linking is the only place that cares how fresh the material is:
                # sealing a goal version over re-parsed material would enshrine an
                # outdated scope. A definition without material reports
                # ``not_applicable`` here, which is a different answer from "the
                # material moved on": there is nothing to be stale, so it links
                # (its identity is the version, #719).
                freshness = version["freshness"]["overall"]
                if freshness not in ("current", "not_applicable"):
                    raise GoalError(
                        "OBJECTIVE_VERSION_STALE", "该能力版本的资料已更新，不能作为当前证据关联。", 409
                    )

            latest = latest_goal_version_in_tx(conn, goal_id)
            if latest is not None and _same_link(latest, versions, documents):
                status, version_id = "unchanged", str(latest["id"])
            else:
                try:
                    sealed = insert_goal_version(
                        conn,
                        outcome_text=intent["completion_criteria"]
                        or intent["description"] or intent["name"],
                        mode="exam" if intent["goal_kind"] == "exam" else "mastery",
                        scope={"documentIds": list(documents)},
                        objective_version_ids=versions,
                        deadline=intent["deadline"],
                        goal_id=goal_id,
                    )
                except ValueError as exc:
                    refusal = _REFUSAL_CODES.get(str(exc))
                    if refusal is None:
                        raise
                    raise GoalError(refusal[0], str(exc), refusal[1]) from exc
                status, version_id = "applied", str(sealed["id"])
    return {
        "status": status,
        # Read back the sealed version through its own reader: the response is the
        # row that exists, not the arguments we hoped were written.
        "goalVersion": read_goal_version(db_path=db_path, version_id=version_id),
        "goal": read_goal_detail(goal_id, db_path=db_path),
    }


def _distinct_ids(values: tuple[str, ...], message: str) -> tuple[str, ...]:
    identifiers = tuple(values)
    if not identifiers:
        raise GoalError("INVALID_EVIDENCE_LINK", message, 422)
    try:
        cleaned = tuple(_text(value, "objective_version_id") for value in identifiers)
    except ValueError as exc:
        raise GoalError("INVALID_EVIDENCE_LINK", message, 422) from exc
    if len(set(cleaned)) != len(cleaned):
        raise GoalError("INVALID_EVIDENCE_LINK", message, 422)
    return cleaned


#: One refusal text for a scope the caller named wrongly; the empty scope is a
#: real answer and never reaches this message.
_SCOPE_MESSAGE = "关联能力版本时给出的资料范围不合法。"


def _document_scope(values: tuple[str, ...]) -> tuple[str, ...]:
    """The Goal's document scope; empty is legal for material-free versions.

    An empty scope claims no document (#719). It is not the same answer as "the
    caller forgot the scope": a blank identifier and a duplicate are still
    refused, and a material version can never fit an empty scope.
    """
    identifiers = tuple(values)
    if not identifiers:
        return ()
    try:
        cleaned = tuple(_text(value, "document_id") for value in identifiers)
    except ValueError as exc:
        raise GoalError("INVALID_EVIDENCE_LINK", _SCOPE_MESSAGE, 422) from exc
    if len(set(cleaned)) != len(cleaned):
        raise GoalError("INVALID_EVIDENCE_LINK", _SCOPE_MESSAGE, 422)
    return cleaned


def _current_intent(conn: sqlite3.Connection, goal_id: str) -> sqlite3.Row:
    """The product intent of the caller's transaction, or the frozen refusal."""
    if not conn.in_transaction:
        raise ValueError("reading a goal intent requires a transaction")
    if intent_repository.get_goal(conn, goal_id) is None:
        raise GoalError("RESOURCE_NOT_FOUND", "目标不存在。", 404)
    intent = intent_repository.current_intent_version(conn, goal_id)
    if intent is None:
        raise GoalError("MIGRATION_REQUIRED", "该目标还没有产品意图版本，需先迁移。", 409)
    return intent


def _same_link(
    latest: dict[str, Any], versions: tuple[str, ...], documents: tuple[str, ...]
) -> bool:
    """True when the newest sealed Goal version already binds exactly this set."""
    bound = sorted(binding["objective_version_id"] for binding in latest["objectiveBindings"])
    if bound != sorted(versions):
        return False
    scope = json.loads(latest["scope_json"])["documentIds"]
    return sorted(scope) == sorted(documents)


def grounding_freshness(conn: sqlite3.Connection, snapshot: dict[str, Any]) -> dict[str, Any]:
    """Derived material freshness, never learner success or failure."""
    results = []
    raw_sources = snapshot.get("sources")
    sources = raw_sources if isinstance(raw_sources, list) else []
    for source in sources:
        document_id = source.get("documentId") if isinstance(source, dict) else None
        revision = source.get("contentRevisionId") if isinstance(source, dict) else None
        status = "unknown"
        if isinstance(document_id, str) and document_id:
            document = conn.execute(
                "SELECT current_content_revision_id FROM documents WHERE id = ?", (document_id,),
            ).fetchone()
            if document is None:
                status = "unavailable"
            elif isinstance(revision, str) and revision and document[0]:
                status = "current" if document[0] == revision else "stale"
        results.append({"documentId": document_id, "contentRevisionId": revision, "freshness": status})
    states = {result["freshness"] for result in results}
    if snapshot.get("sourceMode") == "no_material" and not results:
        # "unknown" stays reserved for a material scope we cannot judge.
        return {"sources": results, "overall": "not_applicable"}
    overall = next((state for state in ("unavailable", "stale", "unknown") if state in states), None)
    return {"sources": results, "overall": overall or ("current" if results else "unknown")}


def _version_view(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    """The wire representation of one sealed version: row + derived freshness."""
    snapshot = json.loads(row["grounding_snapshot_json"])
    return {
        **dict(row), "grounding": snapshot,
        "learningUnitBindings": [
            dict(binding) for binding in repository.get_objective_bindings(conn, str(row["id"]))
        ],
        "freshness": grounding_freshness(conn, snapshot),
    }


def read_objective_version(*, db_path: Path, version_id: str) -> dict[str, Any] | None:
    with closing(get_readonly_connection(db_path)) as conn:
        # Snapshot and derived freshness share one read transaction.
        conn.execute("BEGIN")
        row = repository.get_objective_version(conn, version_id)
        if row is None:
            return None
        return _version_view(conn, row)


def read_objective_version_in_tx(
    conn: sqlite3.Connection, version_id: str
) -> dict[str, Any] | None:
    """Read one version inside the caller's transaction, never a latest lookup."""
    if not conn.in_transaction:
        raise ValueError("reading an Objective version in a transaction requires one")
    row = repository.get_objective_version(conn, version_id)
    if row is None:
        return None
    return _version_view(conn, row)


#: Candidates are the newest sealed material versions; a bounded list keeps one
#: read from aggregating every Objective the user has ever sealed.
EVIDENCE_CANDIDATE_LIMIT = 50


def _candidate_profile(conn: sqlite3.Connection, version_id: str) -> dict[str, Any] | None:
    try:
        profile = claim_profile_in_connection(conn, objective_version_id=version_id)
    except ValueError:
        return None
    return {
        "status": "bounded_profile",
        "supported": bool(profile["supported"]),
        "contested": bool(profile["contested"]),
        "coverageStatus": profile["coverageStatus"],
        "supportingCount": len(profile["supportingAttemptIds"]),
        "counterCount": len(profile["counterAttemptIds"]),
        "limitations": profile["limitations"],
        "masteryPercent": None,
    }


def read_evidence_candidates(*, db_path: Path | str) -> dict[str, Any]:
    """Sealed Objective versions a goal may link as evidence.

    Read-only and goal-independent, because the Goals workspace offers this choice
    before a goal exists too. A version whose material has been re-parsed is still
    listed but is not linkable: hiding it would leave the user wondering where it
    went, so the reason travels with it. A material-free version is listed and
    linkable too (#719): it names no document, so its identity is the version.
    """
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN")
        candidates: list[dict[str, Any]] = []
        for version in repository.list_sealed_objective_versions(conn)[:EVIDENCE_CANDIDATE_LIMIT]:
            bindings = repository.get_objective_bindings(conn, str(version["id"]))
            document_ids = sorted({str(binding["document_id"]) for binding in bindings})
            titles = []
            for document_id in document_ids:
                document = get_document(conn, document_id)
                titles.append(
                    str(document["title"]) if document is not None else document_id
                )
            freshness = grounding_freshness(
                conn, json.loads(version["grounding_snapshot_json"])
            )["overall"]
            candidates.append(
                {
                    "objectiveVersionId": str(version["id"]),
                    "objectiveId": str(version["objective_id"]),
                    "versionNo": int(version["version_no"]),
                    "actionText": version["action_text"],
                    "contentText": version["content_text"],
                    "documentIds": document_ids,
                    "documentTitles": titles,
                    "learningUnitCount": len({b["learning_unit_id"] for b in bindings}),
                    "freshness": freshness,
                    # ``not_applicable`` is a material-free version: nothing can be
                    # stale, so it links by version identity.
                    "linkable": freshness in ("current", "not_applicable"),
                    "claimProfile": _candidate_profile(conn, str(version["id"])),
                }
            )
        return {
            "readOnly": True,
            "candidates": candidates,
            "total": len(candidates),
            "limit": EVIDENCE_CANDIDATE_LIMIT,
            "limitations": [
                "candidates_are_sealed_objective_versions_only",
                "linkable_by_current_material_or_version_identity",
                "linking_is_explicit_never_inferred",
            ],
            "note": (
                "已密封的能力版本都可以关联；有资料的版本要求资料未重新解析，"
                "无资料的版本按版本身份关联；关联本身不产生证据。"
            ),
        }


def latest_goal_version_in_tx(
    conn: sqlite3.Connection, goal_id: str
) -> dict[str, Any] | None:
    """The newest sealed Goal version of one goal, with its Objective bindings.

    Read-only and exact: no latest-wins pointer, no write, no repair. Returns
    ``None`` for a goal that has never sealed a version, which is a normal state.
    """
    if not conn.in_transaction:
        raise ValueError("reading the newest Goal version requires a transaction")
    versions = repository.list_goal_versions(conn, goal_id)
    if not versions:
        return None
    latest = versions[-1]
    return {
        **dict(latest),
        "objectiveBindings": [
            dict(binding) for binding in repository.get_goal_bindings(conn, str(latest["id"]))
        ],
    }


def read_goal_version(*, db_path: Path, version_id: str) -> dict[str, Any] | None:
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN")
        row = repository.get_goal_version(conn, version_id)
        if row is None:
            return None
        return {
            **dict(row),
            "objectiveBindings": [dict(binding) for binding in repository.get_goal_bindings(conn, version_id)],
        }
