"""Read-only personalized facts projected from existing owners (B01).

Projects background, confirmed learning records, superseded attempt judgments,
opposite new evidence and user corrections with source/authorization. Every item
is explicitly not formal Evidence or mastery, and revoked rows are scrubbed from
both the bounded state copy and the facts so summaries cannot resurrect them.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

FACT_TEXT_LIMIT = 240
MAX_FACT_ITEMS = 5
PERSONAL_FACT_SOURCE = (
    "app.services.agent.personal_facts_projection.project_personal_facts"
)
AUTH_BASIS = "selected_scope_only"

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


def _authorization(scope: Mapping[str, object]) -> dict[str, object]:
    return {
        "basis": AUTH_BASIS,
        "scope": dict(scope),
        "crossScopeRequiresExplicitGrant": True,
        "revocationApplies": True,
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


def _scrub_attempt_group(
    group: object, revoked_refs: frozenset[str]
) -> None:
    if not isinstance(group, dict):
        return
    raw_items = group.get("items")
    if not isinstance(raw_items, list):
        return
    kept: list[object] = []
    removed: list[Mapping[str, object]] = []
    for item in raw_items:
        ref = (
            _source_ref("answer_attempts", str(item.get("attemptId")))
            if isinstance(item, Mapping) and item.get("attemptId")
            else None
        )
        if ref is not None and ref in revoked_refs:
            if isinstance(item, Mapping):
                removed.append(item)
        else:
            kept.append(item)
    if not removed:
        return
    group["items"] = kept
    count = group.get("count")
    if isinstance(count, int) and not isinstance(count, bool):
        group["count"] = max(0, count - len(removed))
    result_counts = group.get("resultCounts")
    if isinstance(result_counts, dict):
        for item in removed:
            result = item.get("result")
            if isinstance(result, str) and result in result_counts:
                current = result_counts.get(result)
                if isinstance(current, int) and not isinstance(current, bool):
                    result_counts[result] = max(0, current - 1)
    if not kept and group.get("state") == "records":
        group["state"] = "no_records"


def _scrub_weakness_group(group: object, revoked_refs: frozenset[str]) -> None:
    if not isinstance(group, dict):
        return
    raw_items = group.get("items")
    if not isinstance(raw_items, list):
        return
    kept = [
        item
        for item in raw_items
        if not (
            isinstance(item, Mapping)
            and isinstance(item.get("sourceRef"), str)
            and str(item.get("sourceRef")) in revoked_refs
        )
    ]
    if len(kept) == len(raw_items):
        return
    group["items"] = kept
    count = group.get("count")
    if isinstance(count, int) and not isinstance(count, bool):
        group["count"] = max(0, count - (len(raw_items) - len(kept)))


def _scrub_related_notes(group: object, revoked_refs: frozenset[str]) -> None:
    if not isinstance(group, dict):
        return
    raw_items = group.get("items")
    if not isinstance(raw_items, list):
        return
    kept = [
        item
        for item in raw_items
        if not (
            isinstance(item, Mapping)
            and item.get("noteId")
            and _source_ref("notes", str(item.get("noteId"))) in revoked_refs
        )
    ]
    if len(kept) != len(raw_items):
        group["items"] = kept


def _scrub_thread_group(group: object, revoked_refs: frozenset[str]) -> None:
    if not isinstance(group, dict):
        return
    raw_items = group.get("items")
    if not isinstance(raw_items, list):
        return
    kept = [
        item
        for item in raw_items
        if not (
            isinstance(item, Mapping)
            and item.get("id")
            and _source_ref("study_threads", str(item.get("id"))) in revoked_refs
        )
    ]
    if len(kept) != len(raw_items):
        group["items"] = kept


def _scrub_scorer_results(
    state: dict[str, object], revoked_refs: frozenset[str]
) -> None:
    system = state.get("system_judged")
    if not isinstance(system, dict):
        return
    scorer = system.get("scorerResults")
    if not isinstance(scorer, dict):
        return
    raw_items = scorer.get("items")
    if not isinstance(raw_items, list):
        return
    kept = [
        item
        for item in raw_items
        if not (
            isinstance(item, Mapping)
            and item.get("attemptId")
            and _source_ref("answer_attempts", str(item.get("attemptId")))
            in revoked_refs
        )
    ]
    if len(kept) != len(raw_items):
        scorer["items"] = kept


def scrub_revoked_state(
    learning_state: object, revoked_refs: frozenset[str]
) -> dict[str, object] | None:
    """Copy the bounded state and remove revoked rows before it is sent."""

    if not isinstance(learning_state, Mapping):
        return None
    state = copy.deepcopy(dict(learning_state))
    if not revoked_refs:
        return state
    observed = state.get("observed")
    if isinstance(observed, dict):
        _scrub_attempt_group(observed.get("recentAttempts"), revoked_refs)
        _scrub_weakness_group(observed.get("weaknesses"), revoked_refs)
        _scrub_related_notes(observed.get("relatedNotes"), revoked_refs)
        _scrub_thread_group(observed.get("threads"), revoked_refs)
    _scrub_scorer_results(state, revoked_refs)
    return state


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


def _background(
    context: object,
    state: Mapping[str, object],
    authorization: dict[str, object],
    revoked_refs: frozenset[str],
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    goal = getattr(context, "goal", None)
    if goal is not None:
        goal_id = str(getattr(goal, "id", ""))
        intent_version = getattr(goal, "intent_version_no", None)
        version_label = (
            f"{goal_id}:v{intent_version}" if intent_version is not None else goal_id
        )
        user_reported = _mapping(state.get("user_reported"))
        timestamp = _text(user_reported.get("timestamp")) or _now()
        criteria = _text(user_reported.get("completionCriteria"))
        if criteria is not None:
            items.append(
                _fact(
                    kind="goal_completion_criteria",
                    text=f"用户声明的完成条件：{criteria}",
                    source=_source(
                        "goal_intent_versions",
                        version_label,
                        "goal_intent_service.get_goal",
                        timestamp,
                    ),
                    authorization=authorization,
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
                        version_label,
                        "goal_intent_service.get_goal",
                        timestamp,
                    ),
                    authorization=authorization,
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
        timestamp = _text(note.get("timestamp"))
        items.append(
            _fact(
                kind="linked_note",
                text=f"用户相关笔记「{title}」：{summary}",
                source=_source("notes", note_id, "note_service.list_notes", timestamp),
                authorization=authorization,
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
        timestamp = _text(row.get("timestamp")) or _text(row.get("reportedAt"))
        items.append(
            _fact(
                kind="external_practice_report",
                text=f"用户自报的外部学习记录（未核实）：{summary}",
                source=_source(
                    "external_learning_records",
                    record_id,
                    "activity_service.list_external_learning_records",
                    timestamp,
                ),
                authorization=authorization,
                verification="user_report_not_verified",
            )
        )
    return [
        item for item in items
        if str(item.get("sourceRef") or "") not in revoked_refs
    ]


def _prerequisites(
    context: object, authorization: dict[str, object]
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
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
                authorization=authorization,
                verification="user_confirmed_record_not_mastery",
            )
        )
    return items


def _corrections(
    context: object, authorization: dict[str, object]
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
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
            authorization=authorization,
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
    attempt: Mapping[str, object], authorization: dict[str, object]
) -> tuple[dict[str, object], dict[str, object]]:
    attempt_id = str(attempt["attemptId"])
    source = _source(
        "answer_attempts",
        attempt_id,
        "answer_service.submit_answer",
        _text(attempt.get("occurredAt")),
    )
    return source, authorization


def _prior_and_counter(
    attempts: list[dict[str, object]],
    authorization: dict[str, object],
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
                            f"已被更新的「{new_label}」结果取代；旧判断不再作为当前依据。"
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
    authorization: dict[str, object],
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
            "authorization": authorization,
            "verification": "evidence_projection_not_mastery",
            "timestamp": evidence.get("timestamp"),
        }
    ]


def project_personal_facts(
    context: object,
    *,
    learning_state: object,
    revoked_refs: frozenset[str] = frozenset(),
    read_at: str | None = None,
) -> dict[str, object]:
    """Build the bounded factual projection; pure read, no row is written."""
    state = learning_state if isinstance(learning_state, Mapping) else {}
    scope = _scope(context)
    authorization = _authorization(scope)
    background_items = _background(
        context, state, authorization, revoked_refs
    )
    prerequisite_items = _prerequisites(context, authorization)
    correction_items = _corrections(context, authorization)
    attempts, attempts_present = _attempt_items(state, revoked_refs)
    prior_items, counter_items, has_attempts = _prior_and_counter(
        attempts, authorization
    )
    counter_items.extend(_objective_counter(state, authorization, revoked_refs))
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
                if getattr(context, "thread", None) is None
                else None
            ),
        ),
    }


def resolve_personal_facts(
    context: object,
    *,
    recall: object,
    db_path: Path | str,
) -> tuple[dict[str, object] | None, dict[str, object]]:
    """Read revocations through A14, scrub state, and project personal facts."""
    revoked = frozenset()
    if getattr(context, "learning_state", None) is not None:
        from app.services.agent import memory_control

        revoked = memory_control.read_global_revoked_refs(db_path=db_path)
    state = scrub_revoked_state(getattr(context, "learning_state", None), revoked)
    read_at = _text(getattr(context, "snapshot_at", None)) or _text(
        getattr(recall, "read_at", None)
    )
    facts = project_personal_facts(
        context,
        learning_state=state,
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
    "scrub_revoked_state",
]
