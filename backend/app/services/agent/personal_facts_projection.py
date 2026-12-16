"""Read-only personalized facts projected from existing owners (B01).

Projects background, confirmed learning records, superseded attempt judgments,
opposite new evidence and user corrections with source/authorization. Every item
is explicitly not formal Evidence or mastery. Revocation is filtered before
projection: the state owners clean the bounded state this module deep-copies,
the facts drop revoked source refs read through A14, and a revoked parent thread
drops its checkpoint facts. Dependency read failures leave as typed AgentErrors
(``ContextSourceUnavailable`` 503), never a bare 500.
"""

from __future__ import annotations

import copy
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from app.services import goal_intent_service
from app.services.agent.learning_context import ContextSourceUnavailable
from app.services.agent.learning_state_projection import EXTERNAL_PRACTICE_SOURCE
from app.services.agent.personal_facts_authorization import (
    FactAuthorizationPolicy,
    build_policy,
)
from app.services.agent.run_errors import AgentError

if TYPE_CHECKING:
    from app.services.agent.learning_context import LearningContext

FACT_TEXT_LIMIT = 240
MAX_FACT_ITEMS = 5
PERSONAL_FACT_SOURCE = (
    "app.services.agent.personal_facts_projection.project_personal_facts"
)
_RESULT_LABELS = {
    "correct": "正确",
    "partial": "部分正确",
    "wrong": "错误",
    "unknown": "未判定",
}
_ATTEMPT_RESULTS = frozenset({"correct", "partial", "wrong"})


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _text(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _clip(value: object, limit: int = FACT_TEXT_LIMIT) -> str:
    text = "" if value is None else str(value).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _items(value: object) -> list[Mapping[str, object]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _source(
    domain: str, identifier: str, owner: str, timestamp: str | None
) -> dict[str, object]:
    return {
        "domain": domain,
        "id": identifier,
        "owner": owner,
        "timestamp": timestamp,
    }


def _source_ref(domain: str, identifier: str) -> str:
    return f"{domain}:{identifier}"


@contextmanager
def _read_errors() -> Iterator[None]:
    """Map a dependency read failure onto the Agent API's typed 503 error."""

    try:
        yield
    except AgentError:
        raise
    except goal_intent_service.GoalError as exc:
        raise ContextSourceUnavailable(
            "读取个人化事实依赖的记录失败，本次请求没有发送。",
            detail={"reason": str(getattr(exc, "code", "goal_error"))},
        ) from exc
    except sqlite3.Error as exc:
        raise ContextSourceUnavailable(
            "读取个人化事实依赖的记录失败（数据库不可用），本次请求没有发送。",
            detail={
                "reason": "storage_unavailable",
                "error": type(exc).__name__,
            },
        ) from exc


def _scope(context: object) -> dict[str, object]:
    goal = getattr(context, "goal", None)
    material = getattr(context, "material", None)
    thread = getattr(context, "thread", None)
    return {
        "goalId": None if goal is None else getattr(goal, "id", None),
        "goalIntentVersionNo": (
            None if goal is None else getattr(goal, "intent_version_no", None)
        ),
        "documentId": (
            None if material is None else getattr(material, "document_id", None)
        ),
        "learningUnitId": (
            None if material is None else getattr(material, "learning_unit_id", None)
        ),
        "contentRevisionId": (
            None if material is None else getattr(material, "content_revision_id", None)
        ),
        "studyThreadId": None if thread is None else getattr(thread, "id", None),
    }


def _fact(
    *,
    kind: str,
    text: str,
    source: dict[str, object],
    authorization: dict[str, object],
    verification: str,
) -> dict[str, object]:
    return {
        "kind": kind,
        "text": _clip(text),
        "source": source,
        "sourceRef": _source_ref(
            str(source["domain"]), str(source["id"])
        ),
        "authorization": authorization,
        "verification": verification,
    }


def _group(
    items: list[dict[str, object]],
    *,
    empty_state: str,
    empty_reason: str,
    unknown_reason: str | None = None,
    extra: Mapping[str, object] | None = None,
) -> dict[str, object]:
    if not items:
        state = unknown_reason is not None
        group: dict[str, object] = {
            "state": "unknown" if state else empty_state,
            "reason": unknown_reason if state and unknown_reason else empty_reason,
            "items": [],
            "omitted": 0,
            "limitItems": MAX_FACT_ITEMS,
            "limitCharsPerItem": FACT_TEXT_LIMIT,
        }
        if extra is not None:
            for key, value in extra.items():
                group[str(key)] = value
        return group
    visible = items[:MAX_FACT_ITEMS]
    omitted = len(items) - len(visible)
    provided: dict[str, object] = {
        "state": "provided",
        "reason": None,
        "items": visible,
        "omitted": omitted,
        "limitItems": MAX_FACT_ITEMS,
        "limitCharsPerItem": FACT_TEXT_LIMIT,
    }
    if extra is not None:
        for key, value in extra.items():
            provided[str(key)] = value
    return provided


def _checkpoint_mapping(checkpoint: object) -> dict[str, object]:
    return {
        "id": getattr(checkpoint, "id", None),
        "entryKind": getattr(checkpoint, "entry_kind", None),
        "learnerQuote": getattr(checkpoint, "learner_quote", None),
        "evidenceQuote": getattr(checkpoint, "evidence_quote", None),
        "checkpointSummary": getattr(checkpoint, "checkpoint_summary", None),
        "nextAction": getattr(checkpoint, "next_action", None),
        "createdAt": getattr(checkpoint, "created_at", None),
    }


def _checkpoints(context: object) -> list[dict[str, object]]:
    thread = getattr(context, "thread", None)
    raw = getattr(thread, "checkpoints", ()) if thread is not None else ()
    if not isinstance(raw, (list, tuple)):
        return []
    return [_checkpoint_mapping(item) for item in raw]


def _goal_intent_version_id(goal: object, db_path: Path | str) -> str | None:
    detail = goal_intent_service.get_goal(str(getattr(goal, "id", "")), db_path=db_path)
    intent = detail.get("intent")
    if not isinstance(intent, Mapping):
        return None
    return _text(intent.get("id"))


def _background(
    context: object,
    state: Mapping[str, object],
    authorization: FactAuthorizationPolicy,
    revoked_refs: frozenset[str],
    *,
    db_path: Path | str,
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    goal = getattr(context, "goal", None)
    if goal is not None:
        intent_version_id = _goal_intent_version_id(goal, db_path)
        user_reported = _mapping(state.get("user_reported"))
        timestamp = _text(user_reported.get("timestamp")) or _now()
        criteria = _text(user_reported.get("completionCriteria"))
        if intent_version_id is not None:
            auth = authorization.for_source("goal_intent_versions", intent_version_id)
            if criteria is not None:
                items.append(
                    _fact(
                        kind="goal_completion_criteria",
                        text=f"用户声明的完成条件：{criteria}",
                        source=_source(
                            "goal_intent_versions",
                            intent_version_id,
                            "goal_intent_service.get_goal",
                            timestamp,
                        ),
                        authorization=auth,
                        verification="user_declared_goal",
                    )
                )
            description = _text(getattr(goal, "description", None))
            if description is not None:
                items.append(
                    _fact(
                        kind="goal_description",
                        text=f"用户填写的目标说明：{description}",
                        source=_source(
                            "goal_intent_versions",
                            intent_version_id,
                            "goal_intent_service.get_goal",
                            timestamp,
                        ),
                        authorization=auth,
                        verification="user_declared_goal",
                    )
                )
    observed = _mapping(state.get("observed"))
    notes = _mapping(observed.get("relatedNotes"))
    for note in _items(notes.get("items")):
        note_id = _text(note.get("noteId"))
        if note_id is None:
            continue
        if _source_ref("notes", note_id) in revoked_refs:
            continue
        title = _text(note.get("title")) or "未命名笔记"
        summary = _text(note.get("summary")) or "（无摘要）"
        note_timestamp = _text(note.get("timestamp"))
        items.append(
            _fact(
                kind="linked_note",
                text=f"用户相关笔记「{title}」：{summary}",
                source=_source(
                    "notes", note_id, "note_service.list_notes", note_timestamp
                ),
                authorization=authorization.for_source("notes", note_id),
                verification="user_authored_note",
            )
        )
    practice = _mapping(observed.get("externalPractice"))
    for row in _items(practice.get("items")):
        record_id = _text(row.get("recordId"))
        if record_id is None:
            continue
        if _source_ref("external_learning_records", record_id) in revoked_refs:
            continue
        summary = _text(row.get("summary")) or "（无摘要）"
        practice_timestamp = _text(row.get("timestamp")) or _text(
            row.get("reportedAt")
        )
        items.append(
            _fact(
                kind="external_practice_report",
                text=f"用户自报的外部学习记录（未核实）：{summary}",
                source=_source(
                    "external_learning_records",
                    record_id,
                    EXTERNAL_PRACTICE_SOURCE,
                    practice_timestamp,
                ),
                authorization=authorization.for_source(
                    "external_learning_records", record_id
                ),
                verification="user_report_not_verified",
            )
        )
    return [
        item for item in items
        if str(item.get("sourceRef") or "") not in revoked_refs
    ]


def _prerequisites(
    context: object,
    authorization: FactAuthorizationPolicy,
    *,
    include_thread_facts: bool,
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    if not include_thread_facts:
        return items
    for checkpoint in _checkpoints(context):
        if checkpoint.get("entryKind") != "learning_record":
            continue
        checkpoint_id = _text(checkpoint.get("id"))
        if checkpoint_id is None:
            continue
        quote = (
            _text(checkpoint.get("learnerQuote"))
            or _text(checkpoint.get("checkpointSummary"))
            or _text(checkpoint.get("nextAction"))
        )
        if quote is None:
            continue
        timestamp = _text(checkpoint.get("createdAt"))
        items.append(
            _fact(
                kind="confirmed_learning_record",
                text=f"用户已确认的学习记录（不等于已掌握前置知识）：{quote}",
                source=_source(
                    "study_thread_checkpoints",
                    checkpoint_id,
                    "study_thread_service.append_checkpoint",
                    timestamp,
                ),
                authorization=authorization.for_source(
                    "study_thread_checkpoints", checkpoint_id
                ),
                verification="user_confirmed_record_not_mastery",
            )
        )
    return items


def _corrections(
    context: object,
    authorization: FactAuthorizationPolicy,
    *,
    include_thread_facts: bool,
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    if not include_thread_facts:
        return items
    for checkpoint in _checkpoints(context):
        if checkpoint.get("entryKind") != "correction":
            continue
        checkpoint_id = _text(checkpoint.get("id"))
        if checkpoint_id is None:
            continue
        quote = (
            _text(checkpoint.get("learnerQuote"))
            or _text(checkpoint.get("checkpointSummary"))
            or _text(checkpoint.get("nextAction"))
        )
        if quote is None:
            continue
        evidence = _text(checkpoint.get("evidenceQuote"))
        text = f"用户纠正：{quote}"
        if evidence is not None:
            text += f"（用户引用的依据：{evidence}）"
        timestamp = _text(checkpoint.get("createdAt"))
        fact = _fact(
            kind="user_confirmed_correction",
            text=text,
            source=_source(
                "study_thread_checkpoints",
                checkpoint_id,
                "study_thread_service.append_checkpoint",
                timestamp,
            ),
            authorization=authorization.for_source(
                "study_thread_checkpoints", checkpoint_id
            ),
            verification="user_confirmed_correction",
        )
        fact["stance"] = "correction"
        items.append(fact)
    return items


def _attempt_items(
    state: Mapping[str, object], revoked_refs: frozenset[str]
) -> tuple[list[dict[str, object]], bool]:
    observed = _mapping(state.get("observed"))
    group = _mapping(observed.get("recentAttempts"))
    attempts: list[dict[str, object]] = []
    for item in _items(group.get("items")):
        attempt_id = _text(item.get("attemptId"))
        question_id = _text(item.get("questionId"))
        result = _text(item.get("result"))
        if attempt_id is None or question_id is None or result is None:
            continue
        if _source_ref("answer_attempts", attempt_id) in revoked_refs:
            continue
        attempts.append(
            {
                "attemptId": attempt_id,
                "questionId": question_id,
                "result": result,
                "occurredAt": _text(item.get("occurredAt"))
                or _text(item.get("timestamp"))
                or "",
                "stem": _text(item.get("stem")) or "",
            }
        )
    attempts.sort(key=lambda row: (str(row["occurredAt"]), str(row["attemptId"])))
    return attempts, bool(group)


def _result_label(result: object) -> str:
    return _RESULT_LABELS.get(str(result), str(result))


def _attempt_source(
    attempt: Mapping[str, object], authorization: FactAuthorizationPolicy
) -> tuple[dict[str, object], dict[str, object]]:
    attempt_id = str(attempt["attemptId"])
    source = _source(
        "answer_attempts",
        attempt_id,
        "answer_service.submit_answer",
        _text(attempt.get("occurredAt")),
    )
    return source, authorization.for_source("answer_attempts", attempt_id)


def _prior_and_counter(
    attempts: list[dict[str, object]],
    authorization: FactAuthorizationPolicy,
) -> tuple[list[dict[str, object]], list[dict[str, object]], bool]:
    by_question: dict[str, list[dict[str, object]]] = {}
    for attempt in attempts:
        by_question.setdefault(str(attempt["questionId"]), []).append(attempt)
    prior: list[dict[str, object]] = []
    counter: list[dict[str, object]] = []
    for question_id in sorted(by_question):
        previous: dict[str, object] | None = None
        used_for_contradiction: set[str] = set()
        for attempt in by_question[question_id]:
            result = str(attempt["result"])
            if result not in _ATTEMPT_RESULTS:
                continue
            attempt_id = str(attempt["attemptId"])
            source, auth = _attempt_source(attempt, authorization)
            if previous is not None and str(previous["result"]) != result:
                previous_id = str(previous["attemptId"])
                previous_source, previous_auth = _attempt_source(
                    previous, authorization
                )
                old_label = _result_label(previous["result"])
                new_label = _result_label(result)
                old_ref = _source_ref("answer_attempts", previous_id)
                prior.append(
                    {
                        "kind": "superseded_attempt_judgment",
                        "text": _clip(
                            f"题目 {question_id} 先前作答判定为「{old_label}」，"
                            f"现已被更新的「{new_label}」结果取代。"
                        ),
                        "source": previous_source,
                        "sourceRef": old_ref,
                        "authorization": previous_auth,
                        "verification": "observed_attempt_not_mastery",
                        "state": "superseded",
                        "supersededBy": {
                            "sourceRef": _source_ref("answer_attempts", attempt_id),
                            "result": result,
                            "occurredAt": attempt["occurredAt"],
                            "reason": "newer_contradicting_evidence",
                        },
                        "timestamp": previous.get("occurredAt"),
                    }
                )
                counter.append(
                    {
                        "kind": "new_evidence_contradicts_prior_judgment",
                        "stance": "contradicts_prior_judgment",
                        "contradictsRef": old_ref,
                        "text": _clip(
                            f"题目 {question_id} 的新作答「{new_label}」与旧判断"
                            f"「{old_label}」相反；这是一条解题表现，不是掌握结论。"
                        ),
                        "source": source,
                        "sourceRef": _source_ref("answer_attempts", attempt_id),
                        "authorization": auth,
                        "verification": "observed_attempt_evidence",
                        "timestamp": attempt["occurredAt"],
                    }
                )
                used_for_contradiction.add(attempt_id)
            elif (
                result in {"wrong", "partial"}
                and attempt_id not in used_for_contradiction
            ):
                counter.append(
                    {
                        "kind": "observed_attempt_counter",
                        "stance": "counter",
                        "text": _clip(
                            f"题目 {question_id} 最近一次作答判定为"
                            f"「{_result_label(result)}」；"
                            "这是观察到的作答结果，不是长期能力结论。"
                        ),
                        "source": source,
                        "sourceRef": _source_ref("answer_attempts", attempt_id),
                        "authorization": auth,
                        "verification": "observed_attempt_not_mastery",
                        "timestamp": attempt["occurredAt"],
                    }
                )
            previous = attempt
    return prior, counter, bool(attempts)


def _objective_counter(
    state: Mapping[str, object],
    authorization: FactAuthorizationPolicy,
    revoked_refs: frozenset[str],
) -> list[dict[str, object]]:
    observed = _mapping(state.get("observed"))
    evidence = _mapping(observed.get("objectiveEvidence"))
    if evidence.get("state") != "ready":
        return []
    counter_count = evidence.get("counterCount")
    if not isinstance(counter_count, int) or isinstance(counter_count, bool):
        return []
    if counter_count <= 0:
        return []
    version_id = _text(evidence.get("objectiveVersionId"))
    if version_id is None:
        return []
    if _source_ref("objective_versions", version_id) in revoked_refs:
        return []
    return [
        {
            "kind": "objective_counter_evidence_projection",
            "stance": "counter",
            "text": _clip(
                f"当前目标版本有 {counter_count} 条反证作答记录"
                "（只读证据聚合投影，不等于能力结论）。"
            ),
            "source": _source(
                "objective_versions",
                version_id,
                "objective_evidence_projection.project_objective_evidence",
                _text(evidence.get("timestamp")),
            ),
            "sourceRef": _source_ref("objective_versions", version_id),
            "authorization": authorization.for_source(
                "objective_versions", version_id
            ),
            "verification": "evidence_projection_not_mastery",
            "timestamp": evidence.get("timestamp"),
        }
    ]


def project_personal_facts(
    context: LearningContext,
    *,
    learning_state: object,
    db_path: Path | str,
    revoked_refs: frozenset[str] = frozenset(),
    read_at: str | None = None,
) -> dict[str, object]:
    """Build the bounded factual projection; pure read, no row is written."""
    state = learning_state if isinstance(learning_state, Mapping) else {}
    scope = _scope(context)
    with _read_errors():
        authorization = build_policy(
            context, db_path=db_path, read_controls=bool(state)
        )
    thread = getattr(context, "thread", None)
    include_thread_facts = not (
        thread is not None
        and _source_ref("study_threads", str(getattr(thread, "id", "")))
        in revoked_refs
    )
    with _read_errors():
        background_items = _background(
            context,
            state,
            authorization,
            revoked_refs,
            db_path=db_path,
        )
    prerequisite_items = _prerequisites(
        context, authorization, include_thread_facts=include_thread_facts
    )
    correction_items = _corrections(
        context, authorization, include_thread_facts=include_thread_facts
    )
    attempts, attempts_present = _attempt_items(state, revoked_refs)
    prior_items, counter_items, has_attempts = _prior_and_counter(
        attempts, authorization
    )
    if include_thread_facts:
        counter_items.extend(
            _objective_counter(state, authorization, revoked_refs)
        )
    return {
        "source": PERSONAL_FACT_SOURCE,
        "timestamp": read_at or _now(),
        "scope": scope,
        "readOnly": True,
        "notEvidence": True,
        "limitations": [
            "个人化事实只引用现有所有者记录，不会写成正式证据、弱点或复习安排。",
            "单次作答或用户自述不等于长期掌握；相反新证据只触发修正判断。",
            "没有来源或授权的字段保持 unknown，不推测、不补写。",
            "不得把模型假设当作事实，也不得默认上传或外推。",
        ],
        "background": _group(
            background_items,
            empty_state="unknown",
            empty_reason="no_authorized_source",
            unknown_reason=(
                "no_authorized_source"
                if any(
                    scope.get(key)
                    for key in ("goalId", "documentId", "studyThreadId")
                )
                else "no_scope_selected"
            ),
        ),
        "prerequisites": _group(
            prerequisite_items,
            empty_state="unknown",
            empty_reason="no_structured_prerequisite_source",
            unknown_reason="no_structured_prerequisite_source",
            extra={"qualification": "confirmed_records_are_not_prerequisite_mastery"},
        ),
        "priorJudgments": _group(
            prior_items,
            empty_state="none",
            empty_reason="no_superseded_judgment",
            unknown_reason=(
                "no_observed_attempts"
                if not attempts_present or not has_attempts
                else None
            ),
        ),
        "counterEvidence": _group(
            counter_items,
            empty_state="none",
            empty_reason="no_counter_evidence",
            unknown_reason=(
                "no_observed_attempts"
                if not attempts_present or not has_attempts
                else None
            ),
        ),
        "corrections": _group(
            correction_items,
            empty_state="none",
            empty_reason="no_correction_recorded",
            unknown_reason=(
                "no_selected_thread"
                if thread is None
                else None
            ),
        ),
    }


def resolve_personal_facts(
    context: LearningContext,
    *,
    recall: object,
    db_path: Path | str,
) -> tuple[dict[str, object] | None, dict[str, object]]:
    """Read revocations through A14 and project facts from the owner-cleaned state."""
    revoked: frozenset[str] = frozenset()
    raw_state = getattr(context, "learning_state", None)
    if raw_state is not None:
        from app.services.agent import memory_control

        revoked = memory_control.read_global_revoked_refs(db_path=db_path)
    state = copy.deepcopy(dict(raw_state)) if isinstance(raw_state, Mapping) else None
    read_at = _text(getattr(context, "snapshot_at", None)) or _text(
        getattr(recall, "read_at", None)
    )
    facts = project_personal_facts(
        context,
        learning_state=state,
        db_path=db_path,
        revoked_refs=revoked,
        read_at=read_at,
    )
    return state, facts


__all__ = [
    "FACT_TEXT_LIMIT",
    "MAX_FACT_ITEMS",
    "PERSONAL_FACT_SOURCE",
    "project_personal_facts",
    "resolve_personal_facts",
]
