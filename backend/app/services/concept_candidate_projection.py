"""Read-only Concept and Relation candidate projection with source provenance.

This Pure Service derives candidate concepts and relations from facts the
workspace already owns (study thread intent, mounted learning units, notes and
checkpoints), accepts caller-supplied proposals, and returns one deterministic
projection carrying source type, revision and locator for every source. It
writes nothing, owns no state and never calls a model. Every concept and
relation stays ``unconfirmed``: proposed candidates may carry no source, and
relation endpoints must already exist as candidate concepts.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

PROJECTION_VERSION = "concept_candidate_projection_v1"
STATUS_UNCONFIRMED = "unconfirmed"
CONTROLLED_UNCONFIRMED_BASIS = "candidate_only"
ORIGIN_DERIVED = "derived"
ORIGIN_PROPOSED = "proposed"
ORIGIN_MIXED = "derived_and_proposed"
SOURCE_TYPE_LEARNING_UNIT = "learning_unit"
SOURCE_TYPE_NOTE = "note"
SOURCE_TYPE_CHECKPOINT = "checkpoint"
SOURCE_TYPE_STUDY_THREAD = "study_thread"
RELATION_TYPE_CO_OCCURS = "co_occurs_in_source"
DEFAULT_PROPOSED_RELATION_TYPE = "related_to"
MAX_LABEL_LENGTH = 200
MAX_DESCRIPTION_LENGTH = 2000
MAX_RELATION_TYPE_LENGTH = 80
MAX_EXPRESSION_LENGTH = 500
MAX_SOURCE_TYPE_LENGTH = 80
MAX_PROPOSED_BY_LENGTH = 80
MAX_SOURCES = 50
MAX_PROPOSED_CONCEPTS = 50
MAX_PROPOSED_RELATIONS = 100
MAX_DERIVED_CONCEPTS_PER_SOURCE = 12
MAX_RELATIONS = 200
MAX_CONCEPTS = 300
MAX_LOCATOR_DEPTH = 6
MAX_LOCATOR_ITEMS = 200
MAX_LOCATOR_TEXT = 2000
MAX_DERIVED_CHECKPOINTS = 200
SOURCE_TYPE_ORDER = (
    SOURCE_TYPE_LEARNING_UNIT,
    SOURCE_TYPE_NOTE,
    SOURCE_TYPE_CHECKPOINT,
    SOURCE_TYPE_STUDY_THREAD,
)
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$")
type ConceptMap = dict[str, dict[str, Any]]
type GroupMap = dict[str, dict[str, list[dict[str, Any]]]]
type RelationMap = dict[tuple[str, str, str], dict[str, Any]]


class ConceptCandidateError(ValueError):
    """Invalid candidate input or relation endpoint, mapped to HTTP 422."""

    def __init__(self, message: str) -> None:
        self.code = "INVALID_CONCEPT_CANDIDATE_INPUT"
        self.status = 422
        super().__init__(message)


def _json_key(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _clean_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())


def _normalized_label(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(
        character
        for character in normalized
        if unicodedata.category(character)[0] in ("L", "N", "M")
    )


def _required_text(value: object, *, field: str, limit: int) -> str:
    text = _clean_text(value)
    if not text:
        raise ConceptCandidateError(f"{field} 不能为空。")
    if len(text) > limit:
        raise ConceptCandidateError(f"{field} 超过 {limit} 字上限。")
    return text


def _optional_text(value: object, *, field: str, limit: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConceptCandidateError(f"{field} 必须是文本。")
    text = _clean_text(value)
    if not text:
        return None
    if len(text) > limit:
        raise ConceptCandidateError(f"{field} 超过 {limit} 字上限。")
    return text


def _derived_label(value: object) -> str | None:
    text = _clean_text(value)
    if not text or not _normalized_label(text):
        return None
    if len(text) <= MAX_LABEL_LENGTH:
        return text
    return text[: MAX_LABEL_LENGTH - 1].rstrip() + "…"


def _require_revision(value: object, *, field: str) -> int | str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ConceptCandidateError(f"{field} 不合法。")
    if isinstance(value, int):
        if value < 0:
            raise ConceptCandidateError(f"{field} 不合法。")
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ConceptCandidateError(f"{field} 不合法。")
        return text
    raise ConceptCandidateError(f"{field} 必须是整数或文本。")


def _locator_value(value: object, depth: int = 0) -> object:
    if depth > MAX_LOCATOR_DEPTH:
        raise ConceptCandidateError("来源 locator 嵌套过深。")
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > MAX_LOCATOR_TEXT:
            raise ConceptCandidateError("来源 locator 文本过长。")
        return value
    if isinstance(value, Mapping):
        if len(value) > MAX_LOCATOR_ITEMS:
            raise ConceptCandidateError("来源 locator 条目过多。")
        copied: dict[str, object] = {}
        for raw_key in sorted(value, key=str):
            if not isinstance(raw_key, str) or not raw_key.strip():
                raise ConceptCandidateError("来源 locator 字段名必须是非空文本。")
            copied[raw_key] = _locator_value(value[raw_key], depth + 1)
        return copied
    if isinstance(value, (list, tuple)):
        if len(value) > MAX_LOCATOR_ITEMS:
            raise ConceptCandidateError("来源 locator 条目过多。")
        return [_locator_value(item, depth + 1) for item in value]
    raise ConceptCandidateError("来源 locator 只能包含可序列化值。")


def normalize_source(raw: object) -> dict[str, Any]:
    """Normalize one source to the explicit provenance shape."""
    if not isinstance(raw, Mapping):
        raise ConceptCandidateError("来源必须是对象。")
    for key in ("sourceType", "revision", "locator"):
        if key not in raw:
            raise ConceptCandidateError(f"来源缺少 {key}。")
    source_type = _required_text(
        raw.get("sourceType"), field="来源 sourceType", limit=MAX_SOURCE_TYPE_LENGTH
    )
    revision = _require_revision(raw.get("revision"), field="来源 revision")
    locator = _locator_value(raw.get("locator"))
    if not isinstance(locator, dict) or not locator:
        raise ConceptCandidateError("来源 locator 必须是非空对象。")
    return {
        "sourceType": source_type,
        "revision": revision,
        "locator": locator,
    }


def _normalize_sources(raw_sources: object, *, context: str) -> list[dict[str, Any]]:
    if raw_sources is None:
        return []
    if isinstance(raw_sources, (str, bytes)) or not isinstance(raw_sources, Sequence):
        raise ConceptCandidateError(f"{context} 的 sources 必须是列表。")
    if len(raw_sources) > MAX_SOURCES:
        raise ConceptCandidateError(f"{context} 的 sources 超过 {MAX_SOURCES} 条上限。")
    unique: dict[str, dict[str, Any]] = {}
    for raw in raw_sources:
        source = normalize_source(raw)
        unique[_json_key(source)] = source
    return _sorted_sources(list(unique.values()))


def _sorted_sources(sources: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for source in sources:
        normalized = normalize_source(source)
        unique[_json_key(normalized)] = normalized
    return sorted(unique.values(), key=_source_sort_key)


def _source_sort_key(source: Mapping[str, Any]) -> tuple[int, str, str, str]:
    source_type = str(source["sourceType"])
    order = (
        SOURCE_TYPE_ORDER.index(source_type)
        if source_type in SOURCE_TYPE_ORDER
        else len(SOURCE_TYPE_ORDER)
    )
    return (
        order,
        source_type,
        _json_key(source["locator"]),
        _json_key(source["revision"]),
    )


def _source_group_key(source: Mapping[str, Any]) -> str:
    source_type = str(source["sourceType"])
    locator = source["locator"]
    if source_type == SOURCE_TYPE_LEARNING_UNIT:
        parts = [
            source_type,
            str(locator.get("documentId") or ""),
            str(locator.get("learningUnitId") or ""),
            _json_key(source["revision"]),
        ]
    elif source_type == SOURCE_TYPE_NOTE:
        parts = [
            source_type,
            str(locator.get("noteId") or ""),
            _json_key(source["revision"]),
        ]
    elif source_type == SOURCE_TYPE_CHECKPOINT:
        parts = [
            source_type,
            str(locator.get("threadId") or ""),
            str(locator.get("checkpointId") or ""),
        ]
    elif source_type == SOURCE_TYPE_STUDY_THREAD:
        parts = [
            source_type,
            str(locator.get("threadId") or ""),
            str(locator.get("field") or ""),
            _json_key(source["revision"]),
        ]
    else:
        parts = [source_type, _json_key(locator), _json_key(source["revision"])]
    return _json_key(parts)


def _stable_id(prefix: str, workspace_id: str, payload: object) -> str:
    digest = hashlib.sha256(
        _json_key({"workspaceId": workspace_id, "payload": payload}).encode("utf-8")
    ).hexdigest()
    return f"{prefix}-{digest[:16]}"


def _concept_id(workspace_id: str, concept_key: str) -> str:
    return _stable_id("concept", workspace_id, {"key": concept_key})


def _relation_id(
    workspace_id: str, relation_type: str, from_key: str, to_key: str
) -> str:
    payload = {"type": relation_type, "from": from_key, "to": to_key}
    return _stable_id("relation", workspace_id, payload)


def _new_concept(label: str) -> dict[str, Any]:
    return {
        "label": label,
        "description": None,
        "sources": [],
        "proposedBy": [],
        "derived": False,
        "proposed": False,
    }


def _add_concept_source(concept: dict[str, Any], source: Mapping[str, Any]) -> None:
    concept["sources"] = _sorted_sources([*concept["sources"], source])


def _ensure_concept(
    concepts: ConceptMap, normalized_key: str, label: str
) -> dict[str, Any] | None:
    if not normalized_key:
        return None
    if normalized_key in concepts:
        return concepts[normalized_key]
    if len(concepts) >= MAX_CONCEPTS:
        return None
    concept = _new_concept(label)
    concepts[normalized_key] = concept
    return concept


def _record_derived_source(
    concepts: ConceptMap,
    groups: GroupMap,
    *,
    label_value: object,
    source: Mapping[str, Any],
) -> None:
    label = _derived_label(label_value)
    if label is None:
        return
    normalized_key = _normalized_label(label)
    concept = _ensure_concept(concepts, normalized_key, label)
    if concept is None:
        return
    normalized_source = normalize_source(source)
    concept["derived"] = True
    _add_concept_source(concept, normalized_source)
    group_key = _source_group_key(normalized_source)
    group = groups.setdefault(group_key, {})
    group.setdefault(normalized_key, []).append(normalized_source)


def _unit_chunk_ids(value: object) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    result: list[str] = []
    for item in value:
        text = _clean_text(item)
        if text and text not in result:
            result.append(text)
    return sorted(result)


def _unit_labels(unit: Mapping[str, Any]) -> list[object]:
    labels: list[object] = [unit.get("title")]
    for field in ("keyPoints", "difficulties"):
        values = unit.get(field)
        if isinstance(values, Sequence) and not isinstance(values, (str, bytes)):
            labels.extend(values)
    return labels


def _add_learning_units(
    units: Iterable[Mapping[str, Any]], concepts: ConceptMap, groups: GroupMap
) -> None:
    ordered = sorted(
        units,
        key=lambda unit: (
            str(unit.get("documentId") or ""),
            str(unit.get("learningUnitId") or ""),
        ),
    )
    for unit in ordered:
        document_id = _clean_text(unit.get("documentId"))
        unit_id = _clean_text(unit.get("learningUnitId"))
        if not document_id or not unit_id:
            continue
        revision = _require_revision(unit.get("revision"), field="学习单元 revision")
        locator = {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "chunkIds": _unit_chunk_ids(unit.get("chunkIds")),
        }
        source = {
            "sourceType": SOURCE_TYPE_LEARNING_UNIT,
            "revision": revision,
            "locator": locator,
        }
        for label in _unit_labels(unit):
            _record_derived_source(
                concepts, groups, label_value=label, source=source
            )


def _note_labels(note: Mapping[str, Any]) -> list[tuple[object, dict[str, Any]]]:
    note_id = _clean_text(note.get("noteId") or note.get("id"))
    if not note_id:
        return []
    labels: list[tuple[object, dict[str, Any]]] = [
        (note.get("title"), {"noteId": note_id, "field": "title"})
    ]
    body = note.get("bodyMarkdown")
    if isinstance(body, str):
        index = 0
        for line in body.splitlines():
            match = _HEADING.match(line.strip())
            if match is None:
                continue
            labels.append(
                (
                    match.group(1),
                    {"noteId": note_id, "field": "heading", "index": index},
                )
            )
            index += 1
    return labels


def _add_notes(
    notes: Iterable[Mapping[str, Any]], concepts: ConceptMap, groups: GroupMap
) -> None:
    ordered = sorted(notes, key=lambda note: _clean_text(note.get("noteId")))
    for note in ordered:
        if note.get("deleted") is True:
            continue
        revision = _require_revision(note.get("revision"), field="笔记 revision")
        for label, locator in _note_labels(note):
            source = {
                "sourceType": SOURCE_TYPE_NOTE,
                "revision": revision,
                "locator": locator,
            }
            _record_derived_source(
                concepts, groups, label_value=label, source=source
            )


def _checkpoint_sequence(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return 0


def _add_checkpoints(
    thread_id: str,
    checkpoints: Iterable[Mapping[str, Any]],
    concepts: ConceptMap,
    groups: GroupMap,
) -> None:
    ordered = sorted(
        checkpoints,
        key=lambda checkpoint: (
            _checkpoint_sequence(checkpoint.get("sequence")),
            _clean_text(checkpoint.get("checkpointId")),
        ),
    )
    for checkpoint in ordered[:MAX_DERIVED_CHECKPOINTS]:
        checkpoint_id = _clean_text(checkpoint.get("checkpointId"))
        if not checkpoint_id:
            continue
        sequence = checkpoint.get("sequence")
        revision: int | str | None
        if isinstance(sequence, int) and not isinstance(sequence, bool):
            revision = sequence
        else:
            revision = _require_revision(sequence, field="断点 revision")
        for field, label in (
            ("learnerQuote", checkpoint.get("learnerQuote")),
            ("checkpointSummary", checkpoint.get("checkpointSummary")),
        ):
            locator = {
                "threadId": thread_id,
                "checkpointId": checkpoint_id,
                "field": field,
            }
            source = {
                "sourceType": SOURCE_TYPE_CHECKPOINT,
                "revision": revision,
                "locator": locator,
            }
            _record_derived_source(
                concepts, groups, label_value=label, source=source
            )


def _add_study_thread(
    workspace_id: str,
    workspace_revision: int,
    workspace: Mapping[str, Any],
    concepts: ConceptMap,
    groups: GroupMap,
) -> None:
    title = _derived_label(workspace.get("title"))
    field = "title"
    label = title
    if label is None:
        label = _derived_label(workspace.get("problemStatement"))
        field = "problemStatement"
    if label is None:
        return
    source = {
        "sourceType": SOURCE_TYPE_STUDY_THREAD,
        "revision": workspace_revision,
        "locator": {"threadId": workspace_id, "field": field},
    }
    _record_derived_source(concepts, groups, label_value=label, source=source)


def _proposed_concept(raw: object, concepts: ConceptMap) -> None:
    if not isinstance(raw, Mapping):
        raise ConceptCandidateError("proposedConcepts 条目必须是对象。")
    label = _required_text(
        raw.get("label"), field="Concept 候选 label", limit=MAX_LABEL_LENGTH
    )
    normalized_key = _normalized_label(label)
    if not normalized_key:
        raise ConceptCandidateError("Concept 候选 label 至少需要一个词语。")
    description = _optional_text(
        raw.get("description"),
        field="Concept 候选 description",
        limit=MAX_DESCRIPTION_LENGTH,
    )
    proposed_by = _optional_text(
        raw.get("proposedBy"),
        field="Concept 候选 proposedBy",
        limit=MAX_PROPOSED_BY_LENGTH,
    )
    sources = _normalize_sources(raw.get("sources"), context="Concept 候选")
    concept = _ensure_concept(concepts, normalized_key, label)
    if concept is None:
        raise ConceptCandidateError("Concept 候选数量超过上限。")
    if concept["description"] is None and description is not None:
        concept["description"] = description
    concept["proposed"] = True
    if proposed_by is not None and proposed_by not in concept["proposedBy"]:
        concept["proposedBy"] = [*concept["proposedBy"], proposed_by]
    for source in sources:
        _add_concept_source(concept, source)


def _derived_relations(
    concepts: ConceptMap, groups: GroupMap, relations: RelationMap
) -> None:
    for group_key in sorted(groups):
        group = groups[group_key]
        member_keys = sorted(group)[:MAX_DERIVED_CONCEPTS_PER_SOURCE]
        for index, left_key in enumerate(member_keys):
            for right_key in member_keys[index + 1 :]:
                relation_key = (RELATION_TYPE_CO_OCCURS, left_key, right_key)
                relation = relations.setdefault(relation_key, _new_relation())
                relation["derived"] = True
                for source in group[left_key]:
                    _add_relation_source(relation, source)
                for source in group[right_key]:
                    _add_relation_source(relation, source)
    for (relation_type, left_key, right_key), relation in relations.items():
        if not relation["derived"]:
            continue
        if relation_type != RELATION_TYPE_CO_OCCURS:
            continue
        left_label = concepts[left_key]["label"]
        right_label = concepts[right_key]["label"]
        relation["expressions"].add(
            f"「{left_label}」与「{right_label}」出现在同一来源"
        )


def _new_relation() -> dict[str, Any]:
    return {
        "sources": [],
        "proposedBy": [],
        "expressions": set(),
        "derived": False,
        "proposed": False,
    }


def _add_relation_source(relation: dict[str, Any], source: Mapping[str, Any]) -> None:
    relation["sources"] = _sorted_sources([*relation["sources"], source])


def _proposed_relation(
    raw: object, concepts: ConceptMap, relations: RelationMap
) -> None:
    if not isinstance(raw, Mapping):
        raise ConceptCandidateError("proposedRelations 条目必须是对象。")
    from_label = _required_text(
        raw.get("fromLabel"), field="Relation 候选 fromLabel", limit=MAX_LABEL_LENGTH
    )
    to_label = _required_text(
        raw.get("toLabel"), field="Relation 候选 toLabel", limit=MAX_LABEL_LENGTH
    )
    from_key = _normalized_label(from_label)
    to_key = _normalized_label(to_label)
    if from_key not in concepts:
        raise ConceptCandidateError(f"关系引用的 Concept 候选不存在：{from_label}。")
    if to_key not in concepts:
        raise ConceptCandidateError(f"关系引用的 Concept 候选不存在：{to_label}。")
    if from_key == to_key:
        raise ConceptCandidateError("Relation 候选不能指向同一个 Concept。")
    relation_type = _optional_text(
        raw.get("relationType"),
        field="Relation 候选 relationType",
        limit=MAX_RELATION_TYPE_LENGTH,
    )
    expression = _optional_text(
        raw.get("expression"),
        field="Relation 候选 expression",
        limit=MAX_EXPRESSION_LENGTH,
    )
    if relation_type is None and expression is None:
        raise ConceptCandidateError("Relation 候选需要 relationType 或 expression。")
    resolved_type = relation_type or DEFAULT_PROPOSED_RELATION_TYPE
    resolved_expression = expression or (
        f"「{from_label}」与「{to_label}」：{resolved_type}"
    )
    proposed_by = _optional_text(
        raw.get("proposedBy"),
        field="Relation 候选 proposedBy",
        limit=MAX_PROPOSED_BY_LENGTH,
    )
    sources = _normalize_sources(raw.get("sources"), context="Relation 候选")
    relation_key = (resolved_type, from_key, to_key)
    relation = relations.setdefault(relation_key, _new_relation())
    relation["proposed"] = True
    relation["expressions"].add(resolved_expression)
    if proposed_by is not None and proposed_by not in relation["proposedBy"]:
        relation["proposedBy"] = [*relation["proposedBy"], proposed_by]
    for source in sources:
        _add_relation_source(relation, source)


def _origin(entry: Mapping[str, Any]) -> str:
    if entry["derived"] and entry["proposed"]:
        return ORIGIN_MIXED
    if entry["derived"]:
        return ORIGIN_DERIVED
    return ORIGIN_PROPOSED


def _finalize_concepts(
    workspace_id: str, concepts: ConceptMap
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for concept_key in sorted(concepts)[:MAX_CONCEPTS]:
        concept = concepts[concept_key]
        result.append(
            {
                "id": _concept_id(workspace_id, concept_key),
                "label": concept["label"],
                "description": concept["description"],
                "status": STATUS_UNCONFIRMED,
                "confirmed": False,
                "uncertainty": {
                    "state": STATUS_UNCONFIRMED,
                    "basis": CONTROLLED_UNCONFIRMED_BASIS,
                },
                "origin": _origin(concept),
                "proposedBy": sorted(concept["proposedBy"]),
                "sources": _sorted_sources(concept["sources"]),
            }
        )
    return result


def _finalize_relations(
    workspace_id: str, concepts: ConceptMap, relations: RelationMap
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for relation_key in sorted(relations)[:MAX_RELATIONS]:
        relation_type, from_key, to_key = relation_key
        relation = relations[relation_key]
        point_keys = sorted(
            concept_key
            for concept_key in concepts
            if concept_key in (from_key, to_key)
        )
        if len(point_keys) != 2:
            continue
        expressions = sorted(relation["expressions"])
        expression = (
            expressions[0]
            if expressions
            else (
                f"「{concepts[from_key]['label']}」与"
                f"「{concepts[to_key]['label']}」：{relation_type}"
            )
        )
        result.append(
            {
                "id": _relation_id(workspace_id, relation_type, from_key, to_key),
                "fromConceptId": _concept_id(workspace_id, from_key),
                "toConceptId": _concept_id(workspace_id, to_key),
                "fromLabel": concepts[from_key]["label"],
                "toLabel": concepts[to_key]["label"],
                "relationType": relation_type,
                "expression": expression,
                "status": STATUS_UNCONFIRMED,
                "confirmed": False,
                "uncertainty": {
                    "state": STATUS_UNCONFIRMED,
                    "basis": CONTROLLED_UNCONFIRMED_BASIS,
                },
                "origin": _origin(relation),
                "proposedBy": sorted(relation["proposedBy"]),
                "sources": _sorted_sources(relation["sources"]),
            }
        )
    return result


def _projection_stamp(
    workspace_id: str,
    workspace_revision: int,
    concepts: Sequence[Mapping[str, Any]],
    relations: Sequence[Mapping[str, Any]],
) -> str:
    payload = {
        "projectionVersion": PROJECTION_VERSION,
        "workspace": {"id": workspace_id, "revision": workspace_revision},
        "concepts": list(concepts),
        "relations": list(relations),
    }
    digest = hashlib.sha256(_json_key(payload).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _workspace_identity(workspace: Mapping[str, Any]) -> tuple[str, int]:
    workspace_id = _required_text(workspace.get("id"), field="workspace id", limit=200)
    revision = workspace.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise ConceptCandidateError("workspace revision 必须是正整数。")
    return workspace_id, revision


def _sequence_of_mappings(
    value: object, *, field: str, limit: int
) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ConceptCandidateError(f"{field} 必须是列表。")
    if len(value) > limit:
        raise ConceptCandidateError(f"{field} 超过 {limit} 条上限。")
    items: list[Mapping[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise ConceptCandidateError(f"{field} 条目必须是对象。")
        items.append(item)
    return items


def _ordered_proposals(
    value: object, *, field: str, limit: int
) -> list[Mapping[str, Any]]:
    items = _sequence_of_mappings(value, field=field, limit=limit)
    return sorted(items, key=_json_key)


def build_concept_candidate_projection(
    *,
    workspace: Mapping[str, Any],
    learning_units: Iterable[Mapping[str, Any]] = (),
    notes: Iterable[Mapping[str, Any]] = (),
    checkpoints: Iterable[Mapping[str, Any]] = (),
    proposed_concepts: Sequence[object] | None = None,
    proposed_relations: Sequence[object] | None = None,
) -> dict[str, Any]:
    """Build one deterministic read-only Concept / Relation candidate projection."""
    if not isinstance(workspace, Mapping):
        raise ConceptCandidateError("workspace 必须是对象。")
    workspace_id, workspace_revision = _workspace_identity(workspace)
    concepts: ConceptMap = {}
    groups: GroupMap = {}
    relations: RelationMap = {}

    _add_study_thread(
        workspace_id, workspace_revision, workspace, concepts, groups
    )
    _add_learning_units(learning_units, concepts, groups)
    _add_notes(notes, concepts, groups)
    _add_checkpoints(workspace_id, checkpoints, concepts, groups)

    for raw in _ordered_proposals(
        proposed_concepts, field="proposedConcepts", limit=MAX_PROPOSED_CONCEPTS
    ):
        _proposed_concept(raw, concepts)

    _derived_relations(concepts, groups, relations)
    for raw in _ordered_proposals(
        proposed_relations, field="proposedRelations", limit=MAX_PROPOSED_RELATIONS
    ):
        _proposed_relation(raw, concepts, relations)

    concept_output = _finalize_concepts(workspace_id, concepts)
    relation_output = _finalize_relations(workspace_id, concepts, relations)
    stamp = _projection_stamp(
        workspace_id,
        workspace_revision,
        concept_output,
        relation_output,
    )
    return {
        "projectionVersion": PROJECTION_VERSION,
        "workspace": {"id": workspace_id, "revision": workspace_revision},
        "stamp": stamp,
        "readOnly": True,
        "writesFormalFacts": False,
        "limitations": [
            "Concept 与 Relation 只是未确认候选，"
            "不自动写入正式学习事实，也不代表掌握结论"
        ],
        "concepts": concept_output,
        "relations": relation_output,
    }

