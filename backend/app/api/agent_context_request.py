"""Protocol validation for the learning context a run/preview request carries.

Only the wire shape lives here: bounded identifiers, the preview stamp keys the
server echoes back, and the closed shape of a reading selection descriptor. The
domain owners (``learning_context`` / ``selection_context``) still decide whether
the selected goal, material, thread or selection actually exists and matches the
server's text.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from fastapi import HTTPException


@dataclass(frozen=True, slots=True)
class LearningSelection:
    """Identifiers plus the stamp a preview returned (never free text)."""

    ids: dict[str, str]
    stamp: dict[str, object]
    global_scope: bool = False
    selection: dict[str, object] | None = None


_CENTRAL_TABS = frozenset({"source", "draft", "challenge", "explainer"})
_PRACTICE_ITEM_KEYS = frozenset(
    {
        "itemId",
        "kind",
        "prompt",
        "visibleOptions",
        "attemptCount",
        "hintViewed",
        "revealRequested",
    }
)
_PRACTICE_ITEM_KINDS = frozenset(
    {"true_false", "single_choice", "multiple_choice", "short_answer"}
)
_PRACTICE_OPTION_KEYS = frozenset({"key", "label"})


def _validate_central_practice_item(
    raw_item: object,
) -> dict[str, object] | None:
    if raw_item is None:
        return None
    if not isinstance(raw_item, Mapping):
        raise validation_failed(
            "context.centralWorkbench.practiceItem 必须是对象或 null。"
        )
    unknown = sorted(str(key) for key in raw_item if key not in _PRACTICE_ITEM_KEYS)
    if unknown:
        raise validation_failed(
            "context.centralWorkbench.practiceItem 只接受题干白名单字段，"
            "不得携带答案或解析。",
            {"invalidFields": [f"practiceItem.{key}" for key in unknown]},
        )
    item_id = _bounded_text(
        raw_item.get("itemId"),
        "context.centralWorkbench.practiceItem.itemId",
        200,
    )
    kind = raw_item.get("kind")
    if kind not in _PRACTICE_ITEM_KINDS:
        raise validation_failed(
            "context.centralWorkbench.practiceItem.kind 不是受支持的题型。"
        )
    attempt_count = raw_item.get("attemptCount", 0)
    if (
        not isinstance(attempt_count, int)
        or isinstance(attempt_count, bool)
        or attempt_count < 0
    ):
        raise validation_failed(
            "context.centralWorkbench.practiceItem.attemptCount 必须是非负整数。"
        )
    hint_viewed = raw_item.get("hintViewed", False)
    if not isinstance(hint_viewed, bool):
        raise validation_failed(
            "context.centralWorkbench.practiceItem.hintViewed 必须是布尔值。"
        )
    reveal_requested = raw_item.get("revealRequested", False)
    if not isinstance(reveal_requested, bool):
        raise validation_failed(
            "context.centralWorkbench.practiceItem.revealRequested 必须是布尔值。"
        )
    allow_stem = attempt_count >= 1 or reveal_requested
    prompt = _bounded_text(
        raw_item.get("prompt"),
        "context.centralWorkbench.practiceItem.prompt",
        4_000,
        required=allow_stem,
    )
    raw_options = raw_item.get("visibleOptions")
    if raw_options is None:
        visible_options: list[dict[str, str]] = []
    else:
        if not isinstance(raw_options, list) or len(raw_options) > 12:
            raise validation_failed(
                "context.centralWorkbench.practiceItem.visibleOptions "
                "必须是最多 12 项的数组。"
            )
        visible_options = []
        for option in raw_options:
            if not isinstance(option, Mapping):
                raise validation_failed(
                    "context.centralWorkbench.practiceItem.visibleOptions "
                    "的每项必须是对象。"
                )
            bad_opt_keys = sorted(
                str(key) for key in option if key not in _PRACTICE_OPTION_KEYS
            )
            if bad_opt_keys:
                raise validation_failed(
                    "可见选项只接受 key 与 label，不得携带答案标记。",
                    {
                        "invalidFields": [
                            f"visibleOptions.{key}" for key in bad_opt_keys
                        ]
                    },
                )
            opt_key = _bounded_text(
                option.get("key"),
                "context.centralWorkbench.practiceItem.visibleOptions.key",
                80,
            )
            opt_label = _bounded_text(
                option.get("label"),
                "context.centralWorkbench.practiceItem.visibleOptions.label",
                500,
            )
            visible_options.append({"key": str(opt_key), "label": str(opt_label)})
    if not allow_stem:
        prompt = None
        visible_options = []
    return {
        "itemId": item_id,
        "kind": kind,
        "prompt": prompt,
        "visibleOptions": visible_options,
        "attemptCount": attempt_count,
        "hintViewed": hint_viewed,
        "revealRequested": reveal_requested,
    }


def _bounded_text(
    value: object, field: str, limit: int, *, required: bool = True
) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise validation_failed(f"{field} 必须是非空文本。")
    return value.strip()


def central_workbench(
    context: Mapping[str, object] | None,
    *,
    expected_thread_id: str | None = None,
) -> dict[str, object] | None:
    raw = context.get("centralWorkbench") if isinstance(context, Mapping) else None
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise validation_failed("context.centralWorkbench 必须是对象。")
    thread_id = _bounded_text(
        raw.get("threadId"), "context.centralWorkbench.threadId", 200
    )
    if expected_thread_id is None or thread_id != expected_thread_id:
        raise validation_failed("中央工件必须属于当前学习线程。")
    tab = raw.get("tab")
    if tab not in _CENTRAL_TABS:
        raise validation_failed("context.centralWorkbench.tab 不是受支持的中央视图。")
    raw_artifact = raw.get("artifact")
    if raw_artifact is None:
        artifact = None
    else:
        if not isinstance(raw_artifact, Mapping):
            raise validation_failed(
                "context.centralWorkbench.artifact 必须是对象或 null。"
            )
        artifact_id = _bounded_text(
            raw_artifact.get("artifactId"),
            "context.centralWorkbench.artifact.artifactId",
            200,
        )
        title = _bounded_text(
            raw_artifact.get("title"), "context.centralWorkbench.artifact.title", 200
        )
        kind = _bounded_text(
            raw_artifact.get("kind"), "context.centralWorkbench.artifact.kind", 80
        )
        revision = raw_artifact.get("revision")
        if revision is not None and (
            not isinstance(revision, int) or isinstance(revision, bool) or revision < 1
        ):
            raise validation_failed(
                "context.centralWorkbench.artifact.revision 必须是正整数或 null。"
            )
        summary = _bounded_text(
            raw_artifact.get("summary"),
            "context.centralWorkbench.artifact.summary",
            4_000,
            required=False,
        )
        raw_step = raw_artifact.get("currentStep")
        if raw_step is None:
            current_step = None
        else:
            if not isinstance(raw_step, Mapping):
                raise validation_failed(
                    "context.centralWorkbench.artifact.currentStep 必须是对象或 null。"
                )
            step = raw_step.get("step")
            total = raw_step.get("total")
            if (
                not isinstance(step, int)
                or isinstance(step, bool)
                or step < 0
                or not isinstance(total, int)
                or isinstance(total, bool)
                or total < 1
                or step > total
            ):
                raise validation_failed("当前可视化步骤必须位于有效范围内。")
            label = _bounded_text(
                raw_step.get("label"),
                "context.centralWorkbench.artifact.currentStep.label",
                200,
            )
            text = _bounded_text(
                raw_step.get("text"),
                "context.centralWorkbench.artifact.currentStep.text",
                2_000,
            )
            page = raw_step.get("page")
            if page is not None and (
                not isinstance(page, int) or isinstance(page, bool) or page < 0
            ):
                raise validation_failed("当前可视化步骤的页码必须是非负整数或 null。")
            current_step = {
                "step": step,
                "total": total,
                "label": label,
                "text": text,
                "page": page,
            }
        artifact = {
            "artifactId": artifact_id,
            "revision": revision,
            "title": title,
            "kind": kind,
            "summary": summary,
            "currentStep": current_step,
        }
    practice_item = _validate_central_practice_item(raw.get("practiceItem"))
    result: dict[str, object] = {
        "threadId": thread_id,
        "tab": tab,
        "artifact": artifact,
    }
    if practice_item is not None:
        result["practiceItem"] = practice_item
    return result


def central_workbench_extra(
    context: Mapping[str, object] | None,
    thread: object = None,
    *,
    thread_id: str | None = None,
) -> dict[str, object] | None:
    """Validate the optional central workbench and wrap it for run extra context."""

    if thread_id is None and thread is not None:
        candidate = getattr(thread, "id", None)
        thread_id = candidate if isinstance(candidate, str) else None
    central = central_workbench(context, expected_thread_id=thread_id)
    return {"centralWorkbench": central} if central is not None else None


_CONTEXT_ID_KEYS = (
    ("goalId", "goal_id"),
    ("documentId", "document_id"),
    ("learningUnitId", "learning_unit_id"),
    ("studyThreadId", "study_thread_id"),
    ("noteId", "note_id"),
    ("submissionObservationId", "submission_observation_id"),
    ("submissionArtifactId", "submission_artifact_id"),
)
_STAMP_KEYS = (
    "goalIntentVersionNo",
    "contentRevisionId",
    "materialFingerprint",
    "materialSegmentIndex",
    "materialSegmentCount",
    "materialReadingFingerprint",
    "contextFingerprint",
    "submissionFingerprint",
    "recalledIds",
    "recallFingerprint",
    "threadRevision",
    "objectiveVersionId",
    "noteRevision",
    "noteFingerprint",
    "selectionFingerprint",
    "selectionDocumentId",
    "selectionLearningUnitId",
    "selectionRevisionId",
    "selectionBlockId",
    "workspaceProjectionWorkspaceId",
    "workspaceProjectionRevision",
    "workspaceProjectionStamp",
    "snapshotAt",
)
SELECTION_KEYS = frozenset(
    {
        "documentId",
        "learningUnitId",
        "contentRevisionId",
        "blockId",
        "charStart",
        "charEnd",
        "quote",
    }
)


def validation_failed(
    message: str, details: dict[str, object] | None = None
) -> HTTPException:
    detail: dict[str, object] = {"code": "VALIDATION_FAILED", "message": message}
    if details is not None:
        detail["details"] = details
    return HTTPException(status_code=422, detail=detail)


def is_iso_timestamp(value: object) -> bool:
    if not isinstance(value, str) or not value or len(value) > 64:
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _text_identifier(raw: Mapping[str, object], key: str, label: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise validation_failed(f"{label}.{key} 必须是非空标识。")
    return value.strip()


def _context_selection(context: Mapping[str, object]) -> dict[str, object] | None:
    raw = context.get("selection")
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise validation_failed("context.selection 必须是对象。")
    unknown = sorted(str(key) for key in raw if key not in SELECTION_KEYS)
    if unknown:
        raise validation_failed(
            "context.selection 只接受选段标识与原文，不接受其他字段。",
            {"invalidFields": [f"selection.{key}" for key in unknown]},
        )
    parsed: dict[str, object] = {}
    for key in ("documentId", "learningUnitId", "contentRevisionId", "blockId"):
        parsed[key] = _text_identifier(raw, key, "context.selection")
    quote = raw.get("quote")
    if not isinstance(quote, str):
        raise validation_failed("context.selection.quote 必须是文本。")
    parsed["quote"] = quote
    for key in ("charStart", "charEnd"):
        if key in raw:
            value = raw.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise validation_failed(f"context.selection.{key} 必须是非负整数。")
            parsed[key] = value
    if ("charStart" in parsed) != ("charEnd" in parsed):
        raise validation_failed("context.selection 的起止位置必须成对提供。")
    return parsed


def learning_selection(
    context: Mapping[str, object] | None,
) -> LearningSelection:
    """Accept identifiers + stamp (+ one bounded selection descriptor) only."""

    if not isinstance(context, Mapping) or not context:
        return LearningSelection(ids={}, stamp={})
    raw_scope = context.get("scope")
    if raw_scope is not None and raw_scope != "global":
        raise validation_failed("context.scope 只支持 global。")
    global_scope = raw_scope == "global"
    ids: dict[str, str] = {}
    for wire_key, keyword in _CONTEXT_ID_KEYS:
        value = context.get(wire_key)
        if value is None:
            continue
        if not isinstance(value, str) or not value.strip() or len(value) > 200:
            raise validation_failed(f"context.{wire_key} 必须是非空标识。")
        ids[keyword] = value.strip()
    selection = _context_selection(context)
    if global_scope and (ids or selection is not None):
        raise validation_failed(
            "context.scope=global 不能同时携带目标、资料、线程或选段。"
        )
    if "document_id" in ids and "learning_unit_id" not in ids:
        raise validation_failed(
            "context.documentId 与 context.learningUnitId 必须成对提供。"
        )
    if context.get("submissionFingerprint") is not None and not ids:
        raise validation_failed("作答引用缺少标识。")
    stamp: dict[str, object] = {}
    for key in _STAMP_KEYS:
        if key in context:
            stamp[key] = context.get(key)
    if "goal_id" in ids:
        stamp.setdefault("goalId", ids["goal_id"])
    global_stamped = global_scope and (
        stamp.get("snapshotAt") is not None
        or stamp.get("contextFingerprint") is not None
    )
    if global_stamped:
        snapshot_at = stamp.get("snapshotAt")
        if snapshot_at is not None and not is_iso_timestamp(snapshot_at):
            raise validation_failed(
                "全局预览凭证的 snapshotAt 不是有效的时间戳。",
                {"invalidFields": ["snapshotAt"]},
            )
        missing = [
            key
            for key in ("contextFingerprint", "snapshotAt")
            if stamp.get(key) is None
        ]
        if missing:
            raise validation_failed(
                "全局学习上下文缺少预览凭证，请先查看将要发送的内容再发送。",
                {"missingFields": missing},
            )
    if ids:
        snapshot_at = stamp.get("snapshotAt")
        if snapshot_at is not None and not is_iso_timestamp(snapshot_at):
            raise validation_failed(
                "预览凭证的 snapshotAt 不是有效的时间戳，"
                "请重新查看将要发送的内容再发送。",
                {"invalidFields": ["snapshotAt"]},
            )
        if stamp.get("contextFingerprint") is None or stamp.get("snapshotAt") is None:
            missing = [
                key
                for key in ("contextFingerprint", "snapshotAt")
                if stamp.get(key) is None
            ]
            raise validation_failed(
                "选择的学习上下文缺少预览凭证，请先查看将要发送的内容再发送。",
                {"missingFields": missing},
            )
    if selection is not None:
        missing = [
            key
            for key in ("contextFingerprint", "selectionFingerprint")
            if stamp.get(key) is None
        ]
        if missing:
            raise validation_failed(
                "选择的选段缺少预览凭证，请先查看将要发送的内容再发送。",
                {"missingFields": missing},
            )
    if "document_id" in ids:
        stamp.setdefault("documentId", ids["document_id"])
        stamp.setdefault("learningUnitId", ids["learning_unit_id"])
        missing = [
            key
            for key in ("contentRevisionId", "materialFingerprint")
            if stamp.get(key) is None
        ]
        if missing:
            raise validation_failed(
                "选择的学习材料缺少预览凭证，请先查看将要发送的内容再发送。",
                {"missingFields": missing},
            )
    if "goal_id" in ids and stamp.get("goalIntentVersionNo") is None:
        raise validation_failed(
            "选择的学习目标缺少意图版本，请先查看将要发送的内容再发送。",
            {"missingFields": ["goalIntentVersionNo"]},
        )
    if "note_id" in ids and "study_thread_id" not in ids:
        raise validation_failed(
            "context.noteId 只能与 context.studyThreadId 一起使用。",
            {"invalidFields": ["noteId"]},
        )
    if "study_thread_id" in ids:
        stamp.setdefault("studyThreadId", ids["study_thread_id"])
        if ids.get("note_id") is not None:
            stamp.setdefault("noteId", ids["note_id"])
        if stamp.get("threadRevision") is None:
            raise validation_failed(
                "选择的学习线程缺少预览凭证，请先查看将要发送的内容再发送。",
                {"missingFields": ["threadRevision"]},
            )
    return LearningSelection(
        ids=ids, stamp=stamp, global_scope=global_scope, selection=selection
    )


def selection_request_from_query(
    *,
    document_id: str | None,
    learning_unit_id: str | None,
    content_revision_id: str | None,
    block_id: str | None,
    char_start: int | None,
    char_end: int | None,
    quote: str | None,
) -> dict[str, object] | None:
    """Build the preview selection descriptor from its query parameters."""

    values = {
        "documentId": document_id,
        "learningUnitId": learning_unit_id,
        "contentRevisionId": content_revision_id,
        "blockId": block_id,
    }
    if (
        all(value is None for value in values.values())
        and char_start is None
        and char_end is None
        and quote is None
    ):
        return None
    missing = [key for key, value in values.items() if value is None]
    if quote is None:
        missing.append("quote")
    if missing:
        raise validation_failed(
            "选段预览缺少必要字段。",
            {"missingFields": missing},
        )
    if (char_start is None) != (char_end is None):
        raise validation_failed("选段预览的起止位置必须成对提供。")
    if (char_start is not None and char_start < 0) or (
        char_end is not None and char_end < 0
    ):
        raise validation_failed("选段预览的起止位置必须是非负整数。")
    selection: dict[str, object] = {
        "documentId": str(document_id),
        "learningUnitId": str(learning_unit_id),
        "contentRevisionId": str(content_revision_id),
        "blockId": str(block_id),
        "quote": quote,
    }
    if char_start is not None and char_end is not None:
        selection["charStart"] = char_start
        selection["charEnd"] = char_end
    return selection


__all__ = [
    "SELECTION_KEYS",
    "LearningSelection",
    "is_iso_timestamp",
    "learning_selection",
    "selection_request_from_query",
    "validation_failed",
]
