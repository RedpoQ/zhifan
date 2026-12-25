"""The unified Learning Workspace projection as one Agent context fragment.

Owns exactly two things and no third: **how much** of
``app.services.learning_workspace_projection`` a run may see, and **which
revision** of it that copy belongs to.

* The projection is read through the owner's own public reader and never
  re-derived here: no second Concept / Overlay / source-provenance rule, no
  second "next Activity" rule, no mastery score. Every field below is enumerated
  and bounded, so a column added to an underlying projection cannot silently
  widen what a run sends (`leaner projection` gate: no mapping spread).
* The copy is bound to the thread revision the same run resolved. The reader
  re-reads the thread row, so a concurrent checkpoint can hand back a newer
  workspace than the one the prompt was built from; that mismatch is a
  ``REVISION_CONFLICT`` (409, nothing sent) instead of a preview that quietly
  mixes two revisions. A read that fails is reported as an explicit
  ``unavailable`` state with its reason, never as an empty workspace.
* ``stamp_fields`` publishes the identity a client echoes back,
  ``render_workspace_projection_section`` is the only renderer of the prompt
  section, and ``trace_summary`` is the audit line the Adaptive trace records.

The overlay states and ``nextActivity`` entries are the workspace owner's
read-only projection of existing Activity / Observation facts. They travel with
their owner's limitations and are never turned into a mastery claim here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from app.services.agent.run_errors import AgentError

if TYPE_CHECKING:
    from app.services.agent.learning_context import ThreadContext

PROJECTION_STATE_PROVIDED = "provided"
PROJECTION_STATE_NOT_PROVIDED = "not_provided"
PROJECTION_STATE_UNAVAILABLE = "unavailable"
PROJECTION_NOT_PROVIDED_REASON = "no_study_thread_selected"
PROJECTION_REVOKED_REASON = "study_thread_revoked"
PROJECTION_CONFLICT_CODES = ("WORKSPACE_PROJECTION_CONFLICT", "REVISION_CONFLICT")
THREAD_REVOCATION_PREFIX = "study_threads:"
PROJECTION_SOURCE = (
    "app.services.learning_workspace_projection.read_learning_workspace_projection"
)
PROJECTION_READ_BASIS = "read_learning_workspace_projection"
SECTION_WORKSPACE_PROJECTION = "【数据·学习工作区投影（只读统一投影，不是掌握结论）】"
PROJECTION_READ_FAILED_NOTE = (
    "本次没有读到统一工作区投影（原因：{reason}）。"
    "不要假设存在概念、关系、来源或下一步 Activity。"
)
PROJECTION_NOTICE = (
    "以上工作区投影是既有领域投影的只读汇聚：Concept 状态与下一步 Activity 由既有"
    " Activity / Observation 事实派生，不是掌握结论、不写入活动或证据；"
    "下一步 Activity 只是建议，是否发起由你按用户意愿决定，且不跨当前目标版本。"
)
TRUNCATION_MARK = "…（已截断）"
MAX_FOCUS_QUESTION_CHARS = 240
MAX_PROJECTION_TEXT_CHARS = 200
MAX_PROJECTION_TITLE_CHARS = 120
MAX_PROJECTION_CONCEPTS = 6
MAX_PROJECTION_RELATIONS = 6
MAX_PROJECTION_SOURCES = 6
MAX_PROJECTION_ACTIVITIES = 6
MAX_PROJECTION_OVERLAYS = 6
MAX_PROJECTION_LIMITATIONS = 4
MAX_PROJECTION_LABELS = 3
SOURCE_REF_KEYS = (
    "documentId",
    "learningUnitId",
    "chunkId",
    "contentRevisionId",
    "conversationId",
)
NEXT_ACTIVITY_KEYS = (
    "activityKind",
    "activityType",
    "activityTypeLabel",
    "title",
    "objectiveVersionId",
    "objectiveAligned",
    "basis",
)


class WorkspaceProjectionConflict(AgentError):
    """The projection read is not the revision the run resolved (409, pre-write).

    The projection reader reads the thread row a second time, so a checkpoint
    recorded between the two reads yields a workspace the resolved prompt does
    not describe. Sending it would mix two revisions of one workspace, which the
    caller can fix by reading the thread again; nothing is written here.
    """

    code = "REVISION_CONFLICT"


def text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def as_mapping(value: object) -> Mapping[str, object] | None:
    return value if isinstance(value, Mapping) else None


def int_or_none(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _items(value: object) -> list[Mapping[str, object]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _clip(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    if len(value) <= limit:
        return value
    return value[:limit] + TRUNCATION_MARK


def _texts(value: object, *, limit: int) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    clipped = [
        bounded
        for bounded in (_clip(text(item), MAX_PROJECTION_TEXT_CHARS) for item in value)
        if bounded is not None
    ]
    return clipped[:limit]


def _state(state: str, reason: str) -> dict[str, object]:
    return {
        "state": state,
        "stateBasis": reason,
        "source": PROJECTION_SOURCE,
        "projectionVersion": None,
        "workspaceId": None,
        "revision": None,
        "stamp": None,
        "readOnly": True,
        "writesFormalFacts": False,
    }


def _bounded_list(
    items: Sequence[Mapping[str, object]],
    *,
    limit: int,
    build: Callable[[Mapping[str, object]], dict[str, object] | None],
) -> tuple[list[dict[str, object]], int]:
    built = [entry for entry in (build(item) for item in items[:limit]) if entry]
    return built, max(len(items) - len(built), 0)


def _reason(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code.strip():
        return code.strip()
    return type(exc).__name__


def _read_projection(thread_id: str, *, db_path: Path | str) -> Mapping[str, object]:
    """Call the projection owner, imported here because the edge is a cycle.

    ``learning_workspace_projection`` reads the thread record summary, which
    imports this package's memory control, which imports ``learning_context``:
    a module-level import would close an import cycle. The same deferral is why
    ``learning_context`` imports its own recall projection locally.
    """

    from app.services import learning_workspace_projection

    return learning_workspace_projection.read_learning_workspace_projection(
        thread_id, db_path=db_path
    )


def _workspace_identity(raw: Mapping[str, object]) -> tuple[str | None, int | None]:
    workspace = as_mapping(raw.get("workspace")) or {}
    identity = as_mapping(workspace.get("identity")) or {}
    workspace_id = text(identity.get("id")) or text(workspace.get("id"))
    revision = int_or_none(identity.get("revision"))
    if revision is None:
        revision = int_or_none(workspace.get("revision"))
    return workspace_id, revision


def _source_ref(value: object) -> dict[str, object] | None:
    item = as_mapping(value)
    if item is None:
        return None
    kept = {
        key: text(item.get(key)) for key in SOURCE_REF_KEYS if text(item.get(key))
    }
    return kept or None


def _focus_question(value: object) -> dict[str, object] | None:
    focus = as_mapping(value)
    if focus is None:
        return None
    raw_text = text(focus.get("text")) or ""
    bounded = _clip(raw_text, MAX_FOCUS_QUESTION_CHARS) or ""
    return {
        "text": bounded,
        "truncated": len(raw_text) > MAX_FOCUS_QUESTION_CHARS,
        "source": text(focus.get("source")),
        "basis": text(focus.get("basis")),
    }


def _concept(value: Mapping[str, object]) -> dict[str, object] | None:
    concept_id = text(value.get("id")) or text(value.get("conceptId"))
    if concept_id is None:
        return None
    uncertainty = as_mapping(value.get("uncertainty")) or {}
    return {
        "conceptId": concept_id,
        "label": text(value.get("label")),
        "description": _clip(text(value.get("description")), MAX_PROJECTION_TEXT_CHARS),
        "status": text(value.get("status")),
        "confirmed": value.get("confirmed") is True,
        "uncertainty": text(uncertainty.get("state")),
        "proposedBy": _texts(value.get("proposedBy"), limit=MAX_PROJECTION_LABELS),
        "sourceCount": len(_items(value.get("sources"))),
    }


def _relation(value: Mapping[str, object]) -> dict[str, object] | None:
    relation_id = text(value.get("id"))
    if relation_id is None:
        return None
    return {
        "relationId": relation_id,
        "fromConceptId": text(value.get("fromConceptId")),
        "toConceptId": text(value.get("toConceptId")),
        "fromLabel": text(value.get("fromLabel")),
        "toLabel": text(value.get("toLabel")),
        "relationType": text(value.get("relationType")),
        "expression": _clip(text(value.get("expression")), MAX_PROJECTION_TEXT_CHARS),
        "status": text(value.get("status")),
    }


def _activity(value: Mapping[str, object]) -> dict[str, object] | None:
    activity_id = text(value.get("activityId")) or text(value.get("id"))
    if activity_id is None:
        return None
    return {
        "activityId": activity_id,
        "title": _clip(text(value.get("title")), MAX_PROJECTION_TITLE_CHARS),
        "activityKind": text(value.get("activityKind")),
        "activityType": text(value.get("activityType")),
        "status": text(value.get("status")),
    }


def _next_activity(value: object) -> dict[str, object] | None:
    next_activity = as_mapping(value)
    if next_activity is None:
        return None
    kept: dict[str, object] = {
        key: _clip(text(next_activity.get(key)), MAX_PROJECTION_TEXT_CHARS)
        for key in NEXT_ACTIVITY_KEYS
    }
    kept["objectiveAligned"] = next_activity.get("objectiveAligned") is True
    kept["resource"] = _source_ref(next_activity.get("resource"))
    return kept


def _overlay(value: Mapping[str, object]) -> dict[str, object] | None:
    concept_id = text(value.get("conceptId"))
    if concept_id is None:
        return None
    state_basis = as_mapping(value.get("stateBasis")) or {}
    activities = _items(value.get("activities"))
    next_activity = _next_activity(value.get("nextActivity"))
    return {
        "conceptId": concept_id,
        "label": text(value.get("label")),
        "state": text(value.get("state")),
        "stateLabel": text(value.get("stateLabel")),
        "stateBasis": {
            "basis": _clip(text(state_basis.get("basis")), MAX_PROJECTION_TEXT_CHARS),
            "factCount": len(_items(state_basis.get("facts"))),
        },
        "activityCount": len(activities),
        "activityIds": [
            activity_id
            for activity_id in (
                text(item.get("activityId")) for item in activities
            )
            if activity_id is not None
        ][:MAX_PROJECTION_LABELS],
        "recentEvidenceCount": len(_items(value.get("recentEvidence"))),
        "nextActivity": next_activity,
        "limitations": _texts(
            value.get("limitations"), limit=MAX_PROJECTION_LIMITATIONS
        ),
    }


def _objective(value: object) -> dict[str, object] | None:
    objective = as_mapping(value)
    if objective is None:
        return None
    return {
        "objectiveVersionId": text(objective.get("objectiveVersionId")),
        "available": objective.get("available") is True,
        "contentText": _clip(
            text(objective.get("contentText")), MAX_PROJECTION_TEXT_CHARS
        ),
        "actionText": _clip(
            text(objective.get("actionText")), MAX_PROJECTION_TEXT_CHARS
        ),
        "criterionCount": len(_items(objective.get("criterionAcceptedTexts"))),
        "basis": text(objective.get("basis")),
    }


def _record_summary(value: object) -> dict[str, object] | None:
    summary = as_mapping(value)
    if summary is None:
        return None
    counts = as_mapping(summary.get("counts")) or {}
    return {
        "state": text(summary.get("state")),
        "counts": {
            key: int_or_none(counts.get(key)) or 0
            for key in ("total", "progress", "needsHelp", "toVerify")
        },
    }


def _child_stamps(value: object) -> dict[str, object]:
    child = as_mapping(value) or {}
    return {
        "projectionVersion": text(child.get("projectionVersion")),
        "stamp": text(child.get("stamp")),
    }


def _sub_projections(value: object) -> dict[str, object]:
    sub = as_mapping(value) or {}
    return {
        "conceptCandidates": _child_stamps(sub.get("conceptCandidates")),
        "conceptOverlays": _child_stamps(sub.get("conceptOverlays")),
    }


def _bounded(raw: Mapping[str, object]) -> dict[str, object]:
    workspace = as_mapping(raw.get("workspace")) or {}
    workspace_id, revision = _workspace_identity(raw)
    concepts, omitted_concepts = _bounded_list(
        _items(raw.get("concepts")),
        limit=MAX_PROJECTION_CONCEPTS,
        build=_concept,
    )
    relations, omitted_relations = _bounded_list(
        _items(raw.get("relations")),
        limit=MAX_PROJECTION_RELATIONS,
        build=_relation,
    )
    overlays, omitted_overlays = _bounded_list(
        _items(raw.get("evidenceOverlays")),
        limit=MAX_PROJECTION_OVERLAYS,
        build=_overlay,
    )
    activity_source = [
        activity
        for overlay in _items(raw.get("evidenceOverlays"))
        for activity in _items(overlay.get("activities"))
    ] or _items(raw.get("activities"))
    activities, omitted_activities = _bounded_list(
        activity_source,
        limit=MAX_PROJECTION_ACTIVITIES,
        build=_activity,
    )
    sources = [
        source
        for source in (_source_ref(item) for item in _items(raw.get("sources")))
        if source is not None
    ]
    return {
        "state": PROJECTION_STATE_PROVIDED,
        "stateBasis": PROJECTION_READ_BASIS,
        "source": PROJECTION_SOURCE,
        "projectionVersion": text(raw.get("projectionVersion")),
        "workspaceId": workspace_id,
        "revision": revision,
        "stamp": text(raw.get("stamp")),
        "subProjections": _sub_projections(raw.get("subProjections")),
        "title": _clip(text(workspace.get("title")), MAX_PROJECTION_TITLE_CHARS),
        "objectiveVersionId": text(workspace.get("objectiveVersionId")),
        "focusQuestion": _focus_question(raw.get("focusQuestion")),
        "objective": _objective(raw.get("objective")),
        "concepts": concepts,
        "omittedConcepts": omitted_concepts,
        "relations": relations,
        "omittedRelations": omitted_relations,
        "sources": sources[:MAX_PROJECTION_SOURCES],
        "omittedSources": max(len(sources) - MAX_PROJECTION_SOURCES, 0),
        "activities": activities,
        "omittedActivities": omitted_activities,
        "evidenceOverlays": overlays,
        "omittedEvidenceOverlays": omitted_overlays,
        "recordSummary": _record_summary(raw.get("recordSummary")),
        "checkpointSummary": _clip(
            text(raw.get("checkpointSummary")), MAX_PROJECTION_TEXT_CHARS
        ),
        "nextAction": _clip(text(raw.get("nextAction")), MAX_PROJECTION_TEXT_CHARS),
        "overlayLimitations": _texts(
            raw.get("overlayLimitations"), limit=MAX_PROJECTION_LIMITATIONS
        ),
        "limitations": _texts(
            raw.get("limitations"), limit=MAX_PROJECTION_LIMITATIONS
        ),
        "readOnly": True,
        "writesFormalFacts": False,
    }


def _thread_revoked(thread_id: str, *, db_path: Path | str) -> bool:
    """Whether the user revoked this thread, read the way the context reads it.

    A revoked thread's own content must not reach the model through a second
    read path: the concept / overlay projection re-derives its labels from the
    thread's checkpoints and note, so consuming it for a revoked thread would
    put back exactly the text ``learning_context`` filters out. The import is
    local for the same cycle reason as :func:`_read_projection`.
    """

    from app.services.agent.memory_control import read_global_revoked_refs

    revoked = read_global_revoked_refs(db_path=db_path)
    return f"{THREAD_REVOCATION_PREFIX}{thread_id}" in revoked


def resolve_for_thread(
    thread: ThreadContext | None, *, db_path: Path | str
) -> dict[str, object]:
    """The bounded unified projection one run consumes, bound to its thread.

    ``not_provided`` for a run with no thread (there is no workspace to project),
    ``unavailable`` with its owner's reason when the read fails, and a
    ``REVISION_CONFLICT`` when the projection belongs to another workspace or
    another revision than the thread the same run resolved.
    """

    thread_id = None if thread is None else text(thread.id)
    if thread_id is None:
        return _state(PROJECTION_STATE_NOT_PROVIDED, PROJECTION_NOT_PROVIDED_REASON)
    thread_revision = int_or_none(getattr(thread, "revision", None))
    try:
        if _thread_revoked(thread_id, db_path=db_path):
            return _state(PROJECTION_STATE_UNAVAILABLE, PROJECTION_REVOKED_REASON)
        raw = _read_projection(thread_id, db_path=db_path)
    except Exception as exc:
        reason = _reason(exc)
        if reason in PROJECTION_CONFLICT_CODES:
            raise WorkspaceProjectionConflict(
                "学习工作区在读取过程中发生了变化，本次请求没有发送。"
                "请重新读取该线程后再发送。",
                detail={
                    "reason": reason,
                    "studyThreadId": thread_id,
                    "threadRevision": thread_revision,
                },
            ) from exc
        return _state(PROJECTION_STATE_UNAVAILABLE, reason)
    if _thread_revoked(thread_id, db_path=db_path):
        return _state(PROJECTION_STATE_UNAVAILABLE, PROJECTION_REVOKED_REASON)
    workspace_id, revision = _workspace_identity(raw)
    if workspace_id != thread_id or revision != thread_revision:
        raise WorkspaceProjectionConflict(
            "学习工作区投影与本次学习线程的版本不一致，本次请求没有发送。"
            "请重新读取该线程后再发送。",
            detail={
                "projectionWorkspaceId": workspace_id,
                "projectionRevision": revision,
                "studyThreadId": thread_id,
                "threadRevision": thread_revision,
            },
        )
    return _bounded(raw)


def stamp_fields(projection: Mapping[str, object] | None) -> dict[str, object]:
    """The projection identity a client echoes back for the send to be accepted.

    ``workspaceProjectionStamp`` is the digest of the projection as sent, so the
    bound copy is the one the user previewed; ``workspaceProjectionRevision`` is
    the workspace revision it was read at and equals the thread revision the
    context already stamps.
    """

    if not isinstance(projection, Mapping):
        return {
            "workspaceProjectionWorkspaceId": None,
            "workspaceProjectionRevision": None,
            "workspaceProjectionStamp": None,
        }
    return {
        "workspaceProjectionWorkspaceId": text(projection.get("workspaceId")),
        "workspaceProjectionRevision": int_or_none(projection.get("revision")),
        "workspaceProjectionStamp": text(projection.get("stamp")),
    }


def trace_summary(learning_context: Mapping[str, object] | None) -> dict[str, object]:
    """What the Adaptive trace records about the projection one run consumed."""

    projection = (
        as_mapping(learning_context.get("workspaceProjection"))
        if isinstance(learning_context, Mapping)
        else None
    )
    if projection is None:
        return {
            "state": PROJECTION_STATE_NOT_PROVIDED,
            "stateBasis": "learning_context_has_no_workspace_projection",
            "source": PROJECTION_SOURCE,
            "readOnly": True,
            "writesFormalFacts": False,
        }
    overlays = _items(projection.get("evidenceOverlays"))
    return {
        "state": text(projection.get("state")),
        "stateBasis": text(projection.get("stateBasis")),
        "source": PROJECTION_SOURCE,
        "projectionVersion": text(projection.get("projectionVersion")),
        "workspaceId": text(projection.get("workspaceId")),
        "revision": int_or_none(projection.get("revision")),
        "stamp": text(projection.get("stamp")),
        "subProjections": _sub_projections(projection.get("subProjections")),
        "conceptIds": [
            concept_id
            for concept_id in (text(item.get("conceptId")) for item in _items(
                projection.get("concepts")
            ))
            if concept_id is not None
        ],
        "evidenceOverlayConceptIds": [
            concept_id
            for concept_id in (text(item.get("conceptId")) for item in overlays)
            if concept_id is not None
        ],
        "nextActivityConceptIds": [
            concept_id
            for concept_id in (
                text(item.get("conceptId"))
                for item in overlays
                if as_mapping(item.get("nextActivity")) is not None
            )
            if concept_id is not None
        ],
        "nextAction": text(projection.get("nextAction")),
        "readOnly": True,
        "writesFormalFacts": False,
    }


def _identity_line(projection: Mapping[str, object]) -> str:
    title = text(projection.get("title")) or "未命名工作区"
    return (
        f"工作区：{title}"
        f"（workspaceId={text(projection.get('workspaceId')) or '未知'}"
        f" revision={int_or_none(projection.get('revision')) or 0}"
        f" 投影版本={text(projection.get('projectionVersion')) or '未知'}"
        f" stamp={text(projection.get('stamp')) or '未知'}）"
    )


def _focus_line(projection: Mapping[str, object]) -> str | None:
    focus = as_mapping(projection.get("focusQuestion"))
    if focus is None:
        return None
    question = text(focus.get("text"))
    if question is None:
        return None
    source = text(focus.get("source")) or "来源未指定"
    return f"聚焦问题：{question}（{source}）"


def _concept_lines(projection: Mapping[str, object]) -> list[str]:
    overlays = {
        text(item.get("conceptId")): item
        for item in _items(projection.get("evidenceOverlays"))
    }
    lines: list[str] = []
    for index, concept in enumerate(_items(projection.get("concepts")), start=1):
        label = text(concept.get("label")) or text(concept.get("conceptId")) or "未命名"
        overlay = overlays.get(text(concept.get("conceptId")))
        if overlay is None:
            lines.append(f"{index}. 「{label}」尚无 Activity / Observation 覆盖")
            continue
        state = text(overlay.get("stateLabel")) or text(overlay.get("state")) or "未知"
        basis = as_mapping(overlay.get("stateBasis")) or {}
        reason = text(basis.get("basis")) or "未说明"
        next_activity = as_mapping(overlay.get("nextActivity")) or {}
        suggestion = text(next_activity.get("title")) or "未给出"
        aligned = "已对齐当前目标版本" if next_activity.get("objectiveAligned") else (
            "未对齐当前目标版本"
        )
        lines.append(
            f"{index}. 「{label}」状态={state}（依据：{reason}）"
            f"下一步建议={suggestion}（{aligned}）"
        )
    omitted = int_or_none(projection.get("omittedConcepts")) or 0
    if omitted > 0:
        lines.append(f"（另有 {omitted} 个 Concept 因本次预算没有发送。）")
    return lines


def _relation_lines(projection: Mapping[str, object]) -> list[str]:
    lines = [
        f"- {text(item.get('fromLabel')) or text(item.get('fromConceptId')) or '未知'}"
        f" —{text(item.get('relationType')) or '关联'}→ "
        f"{text(item.get('toLabel')) or text(item.get('toConceptId')) or '未知'}"
        for item in _items(projection.get("relations"))
    ]
    omitted = int_or_none(projection.get("omittedRelations")) or 0
    if omitted > 0:
        lines.append(f"（另有 {omitted} 条 Relation 因本次预算没有发送。）")
    return lines


def _objective_line(projection: Mapping[str, object]) -> str | None:
    objective = as_mapping(projection.get("objective"))
    if objective is None:
        return None
    if objective.get("available") is not True:
        return "目标版本：当前工作区没有可用目标版本。"
    content = text(objective.get("contentText")) or "未提供"
    action = text(objective.get("actionText")) or "未提供"
    return f"目标版本：{content}（达成方式：{action}）"


def _source_lines(projection: Mapping[str, object]) -> list[str]:
    lines = [
        "- 来源：" + " / ".join(
            part
            for part in (
                f"文档 {text(source.get('documentId'))}"
                if text(source.get("documentId"))
                else None,
                f"单元 {text(source.get('learningUnitId'))}"
                if text(source.get("learningUnitId"))
                else None,
                f"修订 {text(source.get('contentRevisionId'))}"
                if text(source.get("contentRevisionId"))
                else None,
            )
            if part is not None
        )
        for source in _items(projection.get("sources"))
    ]
    omitted = int_or_none(projection.get("omittedSources")) or 0
    if omitted > 0:
        lines.append(f"（另有 {omitted} 个来源因本次预算没有发送。）")
    return lines


def _record_line(projection: Mapping[str, object]) -> str | None:
    summary = as_mapping(projection.get("recordSummary"))
    if summary is None:
        return None
    counts = as_mapping(summary.get("counts")) or {}
    total = int_or_none(counts.get("total")) or 0
    needs_help = int_or_none(counts.get("needsHelp")) or 0
    to_verify = int_or_none(counts.get("toVerify")) or 0
    return (
        f"记录：{total} 条作品记录，待核对 {to_verify} 条，需要帮助 {needs_help} 条。"
    )


def render_workspace_projection_section(
    learning_context: Mapping[str, object] | None,
) -> str:
    """The one prompt block that carries the unified projection, or ``""``."""

    projection = (
        as_mapping(learning_context.get("workspaceProjection"))
        if isinstance(learning_context, Mapping)
        else None
    )
    if projection is None:
        return ""
    state = text(projection.get("state"))
    if state == PROJECTION_STATE_NOT_PROVIDED:
        return ""
    if state != PROJECTION_STATE_PROVIDED:
        reason = text(projection.get("stateBasis")) or "unknown"
        return "\n".join(
            [
                SECTION_WORKSPACE_PROJECTION,
                PROJECTION_READ_FAILED_NOTE.format(reason=reason),
            ]
        )
    lines = [SECTION_WORKSPACE_PROJECTION, _identity_line(projection)]
    for line in (
        _focus_line(projection),
        _objective_line(projection),
        _record_line(projection),
        (
            f"下一步：{text(projection.get('nextAction'))}"
            if text(projection.get("nextAction"))
            else None
        ),
        (
            f"经过摘要：{text(projection.get('checkpointSummary'))}"
            if text(projection.get("checkpointSummary"))
            else None
        ),
    ):
        if line is not None:
            lines.append(line)
    concepts = _concept_lines(projection)
    if concepts:
        lines.append("概念：")
        lines.extend(concepts)
    relations = _relation_lines(projection)
    if relations:
        lines.append("关系：")
        lines.extend(relations)
    sources = _source_lines(projection)
    if sources:
        lines.append("来源：")
        lines.extend(sources)
    limitations = [
        item
        for item in (projection.get("limitations") or [])
        if isinstance(item, str) and item.strip()
    ]
    if limitations:
        lines.append("限制：" + "；".join(limitations[:MAX_PROJECTION_LIMITATIONS]))
    lines.append(PROJECTION_NOTICE)
    return "\n".join(lines)


__all__ = [
    "MAX_PROJECTION_CONCEPTS",
    "MAX_PROJECTION_RELATIONS",
    "MAX_PROJECTION_SOURCES",
    "PROJECTION_NOT_PROVIDED_REASON",
    "PROJECTION_CONFLICT_CODES",
    "PROJECTION_READ_BASIS",
    "PROJECTION_REVOKED_REASON",
    "PROJECTION_READ_FAILED_NOTE",
    "PROJECTION_SOURCE",
    "PROJECTION_STATE_NOT_PROVIDED",
    "PROJECTION_STATE_PROVIDED",
    "PROJECTION_STATE_UNAVAILABLE",
    "SECTION_WORKSPACE_PROJECTION",
    "WorkspaceProjectionConflict",
    "render_workspace_projection_section",
    "resolve_for_thread",
    "stamp_fields",
    "trace_summary",
]
