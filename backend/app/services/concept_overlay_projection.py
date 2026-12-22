"""Read-only Concept Map overlay projection over existing learning facts.

This Pure Service derives per-Concept Objective association, Activity summary,
recent observation facts, deterministic region state and a next Activity entry
from facts other owners already store. It writes nothing, opens no connection
and owns no mastery judgement: every state label is derived from existing
Activity and Observation facts and carries its own basis and limitation.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

OVERLAY_VERSION = "concept_overlay_projection_v1"
STATE_TOUCHED = "touched"
STATE_LEARNING = "learning"
STATE_DIFFICULTY = "difficulty"
STATE_UNTOUCHED = "untouched"
STATE_LABELS = {
    STATE_TOUCHED: "已接触",
    STATE_LEARNING: "正在学习",
    STATE_DIFFICULTY: "存在困难",
    STATE_UNTOUCHED: "待学习",
}
ACTIVITY_TYPE_EXPLANATION = "explanation"
ACTIVITY_TYPE_DIAGRAM = "diagram"
ACTIVITY_TYPE_QUESTION = "question"
ACTIVITY_TYPE_REVIEW = "review"
ACTIVITY_TYPE_EXTERNAL = "external"
ACTIVITY_TYPE_OTHER = "other"
ACTIVITY_TYPE_LABELS = {
    ACTIVITY_TYPE_EXPLANATION: "讲解",
    ACTIVITY_TYPE_DIAGRAM: "图解",
    ACTIVITY_TYPE_QUESTION: "题目",
    ACTIVITY_TYPE_REVIEW: "复习",
    ACTIVITY_TYPE_EXTERNAL: "外部学习",
    ACTIVITY_TYPE_OTHER: "其他",
}
OBJECTIVE_MATCH_DEFINITION = "definition"
OBJECTIVE_MATCH_GROUNDING = "grounding"
OBJECTIVE_MATCH_EVIDENCE = "evidence"
OBJECTIVE_MATCH_WORKSPACE = "workspace_pointer"
OBJECTIVE_MATCH_NONE = "none"
OBJECTIVE_MATCH_UNAVAILABLE = "unavailable"
MAX_RECENT_EVIDENCE = 5
MAX_EVIDENCE_BODY_CHARS = 240
MAX_EVIDENCE_RESULT_CHARS = 40
EVIDENCE_TRUNCATION_MARK = "…（已截断）"
DIFFICULTY_RESULTS = frozenset({"wrong", "partial"})
CONCEPT_STATE_LIMITATION = "状态由现有 Activity 与 Observation 事实派生，不代表掌握"
EVIDENCE_LIMITATION = "近期表现只列观察记录事实，不直接给出掌握结论"
OBJECTIVE_SCOPE_LIMITATION = "Objective 关联来自工作区指针与既有定义、来源或观察"
BASE_LIMITATIONS = (
    "覆盖层只读呈现既有 Objective、Activity、Observation 事实，不写入正式事实",
    CONCEPT_STATE_LIMITATION,
    EVIDENCE_LIMITATION,
    OBJECTIVE_SCOPE_LIMITATION,
    "Activity 类型由现有 activityKind 与资源类型映射，不新增枚举",
)
NEXT_ACTIVITY_BY_STATE = {
    STATE_DIFFICULTY: ("review", ACTIVITY_TYPE_REVIEW, "复习"),
    STATE_LEARNING: ("practice", ACTIVITY_TYPE_QUESTION, "练习"),
    STATE_TOUCHED: ("practice", ACTIVITY_TYPE_QUESTION, "练习"),
    STATE_UNTOUCHED: ("reading", ACTIVITY_TYPE_EXPLANATION, "讲解"),
}


def _is_sequence(value: object) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes))


def _text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())


def _normalized(value: object) -> str:
    if not isinstance(value, str):
        return ""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(
        character
        for character in normalized
        if unicodedata.category(character)[0] in ("L", "N", "M")
    )


def _json_object(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str) and value.strip():
        try:
            decoded = json.loads(value)
        except ValueError:
            return {}
        if isinstance(decoded, Mapping):
            return dict(decoded)
    return {}


def _json_key(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _unique_text(values: Sequence[object]) -> list[str]:
    result: list[str] = []
    for value in values:
        text = _text(value)
        if text and text not in result:
            result.append(text)
    return result


def _bounded_text(value: object, limit: int) -> tuple[str, bool]:
    text = _text(value)
    if len(text) <= limit:
        return text, False
    return text[: limit - 1].rstrip() + EVIDENCE_TRUNCATION_MARK, True


def _concept_anchors(concept: Mapping[str, Any]) -> dict[str, set[str]]:
    unit_ids: set[str] = set()
    note_ids: set[str] = set()
    chunk_ids: set[str] = set()
    sources = concept.get("sources")
    if _is_sequence(sources):
        for source in sources:
            if not isinstance(source, Mapping):
                continue
            locator = source.get("locator")
            if not isinstance(locator, Mapping):
                continue
            source_type = _text(source.get("sourceType"))
            if source_type == "learning_unit":
                unit_id = _text(locator.get("learningUnitId"))
                if unit_id:
                    unit_ids.add(unit_id)
                chunks = locator.get("chunkIds")
                if _is_sequence(chunks):
                    for chunk in chunks:
                        chunk_id = _text(chunk)
                        if chunk_id:
                            chunk_ids.add(chunk_id)
            elif source_type == "note":
                note_id = _text(locator.get("noteId"))
                if note_id:
                    note_ids.add(note_id)
    return {"unitIds": unit_ids, "noteIds": note_ids, "chunkIds": chunk_ids}


def _recommended_resource(concept: Mapping[str, Any]) -> dict[str, Any] | None:
    sources = concept.get("sources")
    if not _is_sequence(sources):
        return None
    for source_type, kind, field in (
        ("learning_unit", "lesson", "learningUnitId"),
        ("note", "note", "noteId"),
    ):
        for source in sources:
            if not isinstance(source, Mapping):
                continue
            if _text(source.get("sourceType")) != source_type:
                continue
            locator = source.get("locator")
            if not isinstance(locator, Mapping):
                continue
            identifier = _text(locator.get(field))
            if not identifier:
                continue
            revision = source.get("revision")
            return {
                "kind": kind,
                "id": identifier,
                "revision": None if revision is None else str(revision),
            }
    return None


def _normalize_observation(raw: Mapping[str, Any]) -> dict[str, Any]:
    ref = raw.get("resourceRef")
    if not isinstance(ref, Mapping):
        ref = {
            "kind": raw.get("resource_kind"),
            "id": raw.get("resource_id"),
            "revision": raw.get("observed_revision"),
        }
    details_raw = raw.get("details")
    if isinstance(details_raw, Mapping):
        details = dict(details_raw)
    else:
        details = _json_object(raw.get("details_json"))
    objective_ids: set[str] = set()
    for key in ("objectiveVersionId", "objective_version_id"):
        value = _text(details.get(key))
        if value:
            objective_ids.add(value)
    explicit_ids = raw.get("objectiveVersionIds")
    if _is_sequence(explicit_ids):
        for item in explicit_ids:
            value = _text(item)
            if value:
                objective_ids.add(value)
    for column in ("question_objective_version_id", "pack_objective_version_id"):
        value = _text(raw.get(column))
        if value:
            objective_ids.add(value)
    hint_recorded = raw.get("hint_recorded")
    if hint_recorded is None:
        hint_used = raw.get("hintUsed")
        normalized_hint = hint_used if isinstance(hint_used, bool) else None
    else:
        normalized_hint = bool(raw.get("hint_used")) if hint_recorded else None
    occurred = raw.get("occurredAt")
    if not isinstance(occurred, str):
        occurred = raw.get("occurred_at")
    body = raw.get("body")
    return {
        "id": _text(raw.get("id")),
        "activityId": _text(raw.get("activityId") or raw.get("activity_id")),
        "resourceRef": {
            "kind": _text(ref.get("kind")),
            "id": _text(ref.get("id")),
            "revision": ref.get("revision"),
        },
        "sourceType": _text(raw.get("sourceType") or raw.get("source_type")),
        "method": _text(raw.get("method")),
        "hintUsed": normalized_hint,
        "occurredAt": occurred if isinstance(occurred, str) else None,
        "observedRevision": raw.get("observedRevision", raw.get("observed_revision")),
        "body": body if isinstance(body, str) else str(body or ""),
        "details": details,
        "objectiveVersionIds": tuple(sorted(objective_ids)),
    }


def _observation_match_bases(
    label: str, anchors: Mapping[str, set[str]], observation: Mapping[str, Any]
) -> list[str]:
    bases: set[str] = set()
    ref = observation["resourceRef"]
    kind = _text(ref.get("kind"))
    identifier = _text(ref.get("id"))
    if kind in ("lesson", "reading") and identifier in anchors["unitIds"]:
        bases.add("resource_learning_unit")
    details = observation["details"]
    if isinstance(details, Mapping):
        for key in ("unitId", "learningUnitId"):
            unit_id = _text(details.get(key))
            if unit_id and unit_id in anchors["unitIds"]:
                bases.add("observation_unit")
        normalized_label = _normalized(label)
        if normalized_label:
            for key in ("prompt", "stem", "conceptLabel", "topic", "title"):
                value = details.get(key)
                if isinstance(value, str) and normalized_label in _normalized(value):
                    bases.add(f"observation_{key}_label")
    return sorted(bases)


def _activity_match_bases(
    label: str,
    anchors: Mapping[str, set[str]],
    activity: Mapping[str, Any],
    matched_observation_activity_ids: set[str],
) -> list[str]:
    bases: set[str] = set()
    activity_id = _text(activity.get("id") or activity.get("activityId"))
    if activity_id and activity_id in matched_observation_activity_ids:
        bases.add("matched_observation")
    resources = activity.get("resources")
    if _is_sequence(resources):
        for resource in resources:
            if not isinstance(resource, Mapping):
                continue
            kind = _text(resource.get("kind"))
            identifier = _text(resource.get("id"))
            if kind in ("lesson", "reading") and identifier in anchors["unitIds"]:
                bases.add("resource_learning_unit")
    normalized_label = _normalized(label)
    title = activity.get("title")
    if (
        normalized_label
        and isinstance(title, str)
        and normalized_label in _normalized(title)
    ):
        bases.add("activity_title_label")
    return sorted(bases)


def activity_type_for(activity: Mapping[str, Any]) -> dict[str, Any]:
    kind = _text(activity.get("activityKind") or activity.get("activity_kind"))
    resources = activity.get("resources")
    resource_kinds: list[str] = []
    if _is_sequence(resources):
        for resource in resources:
            if isinstance(resource, Mapping):
                resource_kind = _text(resource.get("kind"))
                if resource_kind and resource_kind not in resource_kinds:
                    resource_kinds.append(resource_kind)
    resource_kinds.sort()
    if kind == "review" or "review" in resource_kinds:
        activity_type = ACTIVITY_TYPE_REVIEW
        rule = "activity_kind_or_resource_review"
    elif kind == "practice" or "practice" in resource_kinds:
        activity_type = ACTIVITY_TYPE_QUESTION
        rule = "activity_kind_or_resource_practice"
    elif "openui" in resource_kinds:
        activity_type = ACTIVITY_TYPE_DIAGRAM
        rule = "resource_openui"
    elif kind in ("teaching", "reading") or any(
        value in ("lesson", "document", "reading", "note") for value in resource_kinds
    ):
        activity_type = ACTIVITY_TYPE_EXPLANATION
        rule = "activity_kind_or_resource_explanation"
    elif kind == "external":
        activity_type = ACTIVITY_TYPE_EXTERNAL
        rule = "activity_kind_external"
    else:
        activity_type = ACTIVITY_TYPE_OTHER
        rule = "unmapped_activity_kind"
    return {
        "activityType": activity_type,
        "activityTypeLabel": ACTIVITY_TYPE_LABELS[activity_type],
        "activityTypeBasis": {
            "activityKind": kind or None,
            "resourceKinds": resource_kinds,
            "rule": rule,
        },
    }


def _objective_facts(objective_version: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(objective_version, Mapping):
        return {
            "actionText": None,
            "contentText": None,
            "criterionAcceptedTexts": [],
            "labelFields": [],
            "unitIds": set(),
            "chunkIds": set(),
        }
    action_text = _text(
        objective_version.get("action_text", objective_version.get("actionText"))
    )
    content_text = _text(
        objective_version.get("content_text", objective_version.get("contentText"))
    )
    condition = _json_object(
        objective_version.get("condition_json", objective_version.get("condition"))
    )
    criterion = _json_object(
        objective_version.get("criterion_json", objective_version.get("criterion"))
    )
    grounding = _json_object(
        objective_version.get(
            "grounding",
            objective_version.get("grounding_snapshot_json"),
        )
    )
    label_fields: list[tuple[str, str]] = []
    if action_text:
        label_fields.append(("actionText", action_text))
    if content_text:
        label_fields.append(("contentText", content_text))
    for key in sorted(condition):
        value = condition.get(key)
        if isinstance(value, str) and _text(value):
            label_fields.append((f"condition.{key}", value))
    accepted_texts: list[str] = []
    elements = criterion.get("requiredElements")
    if _is_sequence(elements):
        for index, element in enumerate(elements):
            if not isinstance(element, Mapping):
                continue
            texts = element.get("acceptedTexts")
            if not _is_sequence(texts):
                continue
            for accepted in texts:
                text = _text(accepted)
                if text:
                    accepted_texts.append(text)
                    label_fields.append(
                        (f"criterion.requiredElements[{index}].acceptedTexts", text)
                    )
    unit_ids: set[str] = set()
    chunk_ids: set[str] = set()
    sources = grounding.get("sources")
    if _is_sequence(sources):
        for source in sources:
            if not isinstance(source, Mapping):
                continue
            unit_id = _text(source.get("learningUnitId"))
            if unit_id:
                unit_ids.add(unit_id)
            chunk_id = _text(source.get("chunkId"))
            if chunk_id:
                chunk_ids.add(chunk_id)
    return {
        "actionText": action_text or None,
        "contentText": content_text or None,
        "criterionAcceptedTexts": accepted_texts[:20],
        "labelFields": label_fields,
        "unitIds": unit_ids,
        "chunkIds": chunk_ids,
    }


def _objective_projection(
    objective_version_id: str | None,
    objective_version: Mapping[str, Any] | None,
    facts: Mapping[str, Any],
) -> dict[str, Any]:
    if objective_version_id is None:
        return {
            "objectiveVersionId": None,
            "available": False,
            "actionText": None,
            "contentText": None,
            "criterionAcceptedTexts": [],
            "basis": "workspace_has_no_objective_version",
        }
    available = isinstance(objective_version, Mapping)
    return {
        "objectiveVersionId": objective_version_id,
        "available": available,
        "actionText": facts["actionText"] if available else None,
        "contentText": facts["contentText"] if available else None,
        "criterionAcceptedTexts": list(facts["criterionAcceptedTexts"])
        if available
        else [],
        "basis": "thread.objectiveVersionId",
    }


def _objective_association(
    concept_label: str,
    anchors: Mapping[str, set[str]],
    objective_version_id: str | None,
    objective_version: Mapping[str, Any] | None,
    facts: Mapping[str, Any],
    matched_observations: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    if objective_version_id is None:
        return {
            "objectiveVersionId": None,
            "associated": False,
            "match": OBJECTIVE_MATCH_NONE,
            "matchedFields": [],
            "basis": "当前工作区没有关联 ObjectiveVersion",
        }
    if not isinstance(objective_version, Mapping):
        return {
            "objectiveVersionId": objective_version_id,
            "associated": False,
            "match": OBJECTIVE_MATCH_UNAVAILABLE,
            "matchedFields": [],
            "basis": "工作区指向的 ObjectiveVersion 当前不可读",
        }
    normalized_label = _normalized(concept_label)
    matched_fields: list[str] = []
    if normalized_label:
        for field, value in facts["labelFields"]:
            if normalized_label in _normalized(value):
                matched_fields.append(field)
    if matched_fields:
        return {
            "objectiveVersionId": objective_version_id,
            "associated": True,
            "match": OBJECTIVE_MATCH_DEFINITION,
            "matchedFields": matched_fields,
            "basis": "概念标签出现在 Objective 定义字段：" + "、".join(matched_fields),
        }
    matched_grounding: list[str] = []
    if anchors["unitIds"] & facts["unitIds"]:
        matched_grounding.append("grounding.learningUnitId")
    if anchors["chunkIds"] & facts["chunkIds"]:
        matched_grounding.append("grounding.chunkId")
    if matched_grounding:
        return {
            "objectiveVersionId": objective_version_id,
            "associated": True,
            "match": OBJECTIVE_MATCH_GROUNDING,
            "matchedFields": matched_grounding,
            "basis": "概念来源与 Objective grounding 来源一致",
        }
    evidence_observations = [
        observation["id"]
        for observation in matched_observations
        if objective_version_id in observation["objectiveVersionIds"]
    ]
    if evidence_observations:
        return {
            "objectiveVersionId": objective_version_id,
            "associated": True,
            "match": OBJECTIVE_MATCH_EVIDENCE,
            "matchedFields": [f"observation:{item}" for item in evidence_observations],
            "basis": "Objective 范围内的观察记录命中该 Concept 的来源或题面",
        }
    return {
        "objectiveVersionId": objective_version_id,
        "associated": True,
        "match": OBJECTIVE_MATCH_WORKSPACE,
        "matchedFields": [],
        "basis": "工作区 objectiveVersionId 指向该 ObjectiveVersion；定义未直接命中",
    }


def _evidence_fact(
    observation: Mapping[str, Any], match_bases: Sequence[str]
) -> dict[str, Any]:
    details = observation["details"]
    result_raw = details.get("result") if isinstance(details, Mapping) else None
    result_text = _text(result_raw) if isinstance(result_raw, str) else ""
    judged_raw = details.get("judged") if isinstance(details, Mapping) else None
    judged = judged_raw if isinstance(judged_raw, bool) else None
    body_text, body_truncated = _bounded_text(
        observation["body"], MAX_EVIDENCE_BODY_CHARS
    )
    return {
        "observationId": observation["id"],
        "activityId": observation["activityId"],
        "occurredAt": observation["occurredAt"],
        "sourceType": observation["sourceType"],
        "method": observation["method"],
        "hintUsed": observation["hintUsed"],
        "result": result_text[:MAX_EVIDENCE_RESULT_CHARS] or None,
        "judged": judged,
        "resourceRef": dict(observation["resourceRef"]),
        "observedRevision": observation["observedRevision"],
        "body": body_text,
        "bodyTruncated": body_truncated,
        "matchBasis": list(match_bases),
        "capabilityConclusion": None,
    }


def _sorted_observations(
    observations: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    normalized = [_normalize_observation(item) for item in observations]
    return sorted(
        normalized,
        key=lambda item: (str(item.get("occurredAt") or ""), item["id"]),
        reverse=True,
    )


def _sorted_activities(activities: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    normalized = [dict(item) for item in activities if isinstance(item, Mapping)]
    return sorted(
        normalized,
        key=lambda item: (
            str(item.get("startedAt") or item.get("started_at") or ""),
            _text(item.get("id") or item.get("activityId")),
        ),
        reverse=True,
    )


def _state_projection(
    matched_observations: Sequence[Mapping[str, Any]],
    matched_activities: Sequence[Mapping[str, Any]],
) -> tuple[str, dict[str, Any]]:
    difficulty_facts: list[dict[str, Any]] = []
    for observation in matched_observations:
        if observation["hintUsed"] is True:
            difficulty_facts.append(
                {
                    "fact": "hint_used",
                    "observationId": observation["id"],
                    "occurredAt": observation["occurredAt"],
                }
            )
        details = observation["details"]
        result = details.get("result") if isinstance(details, Mapping) else None
        if isinstance(result, str) and result in DIFFICULTY_RESULTS:
            difficulty_facts.append(
                {
                    "fact": "result",
                    "value": result,
                    "observationId": observation["id"],
                    "occurredAt": observation["occurredAt"],
                }
            )
    active_facts = [
        {
            "fact": "active_activity",
            "activityId": _text(activity.get("id") or activity.get("activityId")),
            "status": _text(activity.get("status")),
            "activityKind": _text(
                activity.get("activityKind") or activity.get("activity_kind")
            ),
        }
        for activity in matched_activities
        if _text(activity.get("status")) == "active"
    ]
    touched_facts: list[dict[str, Any]] = []
    for observation in matched_observations:
        touched_facts.append(
            {
                "fact": "observation_recorded",
                "observationId": observation["id"],
                "occurredAt": observation["occurredAt"],
            }
        )
    for activity in matched_activities:
        if _text(activity.get("status")) != "completed":
            continue
        touched_facts.append(
            {
                "fact": "activity_completed",
                "activityId": _text(activity.get("id") or activity.get("activityId")),
            }
        )
    if difficulty_facts:
        return STATE_DIFFICULTY, {
            "facts": difficulty_facts[:20],
            "basis": "已有观察记录显示使用了提示或作答结果为错误/部分正确",
        }
    if active_facts:
        return STATE_LEARNING, {
            "facts": active_facts[:20],
            "basis": "已有与该 Concept 相关的进行中 Activity",
        }
    if touched_facts:
        return STATE_TOUCHED, {
            "facts": touched_facts[:20],
            "basis": "已有与该 Concept 相关的观察记录或已完成 Activity",
        }
    return STATE_UNTOUCHED, {
        "facts": [],
        "basis": "没有与该 Concept 匹配的 Activity 或 Observation 记录",
    }


def _next_activity(
    concept_label: str,
    state: str,
    objective_association: Mapping[str, Any],
    resource: dict[str, Any] | None,
) -> dict[str, Any]:
    kind, activity_type, prefix = NEXT_ACTIVITY_BY_STATE[state]
    objective_id = objective_association["objectiveVersionId"]
    linked = objective_id is not None and bool(objective_association["associated"])
    return {
        "activityKind": kind,
        "activityType": activity_type,
        "activityTypeLabel": ACTIVITY_TYPE_LABELS[activity_type],
        "title": f"{prefix}「{concept_label}」",
        "objectiveVersionId": objective_id if linked else None,
        "objectiveAligned": linked,
        "resource": resource,
        "basis": (
            f"state={state}; objective={objective_id or 'none'}; "
            f"objective_match={objective_association['match']}"
        ),
        "limitations": [
            "下一步 Activity 入口是本页读投影派生的建议，不写入活动或掌握结论"
        ],
    }


def _overlay_activity(
    activity: Mapping[str, Any], match_bases: Sequence[str]
) -> dict[str, Any]:
    activity_type = activity_type_for(activity)
    resources = activity.get("resources")
    normalized_resources = (
        [
            {
                "kind": _text(resource.get("kind")),
                "id": _text(resource.get("id")),
                "revision": resource.get("revision"),
            }
            for resource in resources
            if isinstance(resource, Mapping)
        ]
        if _is_sequence(resources)
        else []
    )
    goal_ids = activity.get("goalIds")
    activity_kind = activity.get("activityKind") or activity.get("activity_kind")
    return {
        "activityId": _text(activity.get("id") or activity.get("activityId")),
        "title": _text(activity.get("title")) or None,
        "activityKind": _text(activity_kind),
        **activity_type,
        "status": _text(activity.get("status")),
        "startedAt": activity.get("startedAt", activity.get("started_at")),
        "endedAt": activity.get("endedAt", activity.get("ended_at")),
        "resources": normalized_resources,
        "goalIds": list(goal_ids) if _is_sequence(goal_ids) else [],
        "matchBasis": list(match_bases),
    }


def _stamp(payload: Mapping[str, Any]) -> str:
    digest = hashlib.sha256(_json_key(payload).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def build_concept_overlay_projection(
    *,
    workspace: Mapping[str, Any],
    concepts: Sequence[Mapping[str, Any]],
    objective_version_id: str | None = None,
    objective_version: Mapping[str, Any] | None = None,
    observations: Sequence[Mapping[str, Any]] = (),
    activities: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Build one deterministic read-only Concept Map overlay projection."""
    workspace_id = _text(workspace.get("id"))
    revision = workspace.get("revision")
    facts = _objective_facts(objective_version)
    ordered_observations = _sorted_observations(observations)
    ordered_activities = _sorted_activities(activities)
    objective_output = _objective_projection(
        objective_version_id, objective_version, facts
    )
    concept_outputs: list[dict[str, Any]] = []
    for concept in concepts:
        concept_id = _text(concept.get("id"))
        label = _text(concept.get("label"))
        anchors = _concept_anchors(concept)
        matched_observations: list[tuple[dict[str, Any], list[str]]] = []
        for observation in ordered_observations:
            bases = _observation_match_bases(label, anchors, observation)
            if bases:
                matched_observations.append((observation, bases))
        matched_observation_ids = {
            observation["activityId"]
            for observation, _ in matched_observations
            if observation["activityId"]
        }
        matched_activities: list[tuple[dict[str, Any], list[str]]] = []
        for activity in ordered_activities:
            bases = _activity_match_bases(
                label, anchors, activity, matched_observation_ids
            )
            if bases:
                matched_activities.append((activity, bases))
        matched_observation_rows = [item for item, _ in matched_observations]
        objective_association = _objective_association(
            label,
            anchors,
            objective_version_id,
            objective_version,
            facts,
            matched_observation_rows,
        )
        state, state_basis = _state_projection(
            matched_observation_rows, [item for item, _ in matched_activities]
        )
        evidence = [
            _evidence_fact(observation, bases)
            for observation, bases in matched_observations[:MAX_RECENT_EVIDENCE]
        ]
        activity_entries = [
            _overlay_activity(activity, bases)
            for activity, bases in matched_activities
        ]
        concept_outputs.append(
            {
                "conceptId": concept_id,
                "label": label,
                "state": state,
                "stateLabel": STATE_LABELS[state],
                "stateBasis": {
                    **state_basis,
                    "limitations": [CONCEPT_STATE_LIMITATION],
                },
                "objective": objective_association,
                "activities": activity_entries,
                "recentEvidence": evidence,
                "nextActivity": _next_activity(
                    label, state, objective_association,
                    _recommended_resource(concept),
                ),
                "limitations": [EVIDENCE_LIMITATION],
            }
        )
    payload: dict[str, Any] = {
        "projectionVersion": OVERLAY_VERSION,
        "workspace": {"id": workspace_id, "revision": revision},
        "readOnly": True,
        "writesFormalFacts": False,
        "limitations": list(BASE_LIMITATIONS),
        "objective": objective_output,
        "concepts": concept_outputs,
    }
    return {**payload, "stamp": _stamp(payload)}

