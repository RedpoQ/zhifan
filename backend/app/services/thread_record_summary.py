"""Read-only task summary over a study thread's saved records.

This projection groups the thread's existing challenges, practice-pack item
receipts and non-challenge checkpoints by task, and reports evidence-backed
progress, remaining help needs and items still to verify. It reads the owners'
records without writing, re-judging or deriving a mastery score, and traces each
item back to the stored attempt, challenge response or checkpoint it came from.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.models.hint_state import (
    HINT_STATE_NOT_RECORDED,
    HINT_STATE_SHOWN,
    HINT_STATE_UNKNOWN,
)
from app.services import review_session_service
from app.services.agent.memory_control import read_global_revoked_refs
from app.services.answer_review_service import attempt_review_projection_in_connection
from app.services.hint_state_projection import practice_pack_hint_state
from app.services.study_thread_challenge_projection import (
    challenge_is_answerable,
    saved_submission,
)
from app.services.study_thread_common import StudyThreadError, load_json
from app.storage.activity_repository import get_answer_attempt_locator
from app.storage.repositories import get_question
from app.storage.review_session_repository import get_prompt
from app.storage.study_thread_repository import (
    list_challenges,
    list_checkpoints,
    list_thread_receipt_results,
)

SUMMARY_VERSION = "thread_record_summary_v1"
CATEGORY_INDEPENDENT = "independent"
CATEGORY_ASSISTED = "assisted"
CATEGORY_SELF_REPORTED = "self_reported"
CATEGORY_UNKNOWN = "unknown"
CATEGORY_LABELS = {
    CATEGORY_INDEPENDENT: "独立完成",
    CATEGORY_ASSISTED: "辅助完成",
    CATEGORY_SELF_REPORTED: "自述",
    CATEGORY_UNKNOWN: "未知",
}
BUCKET_PROGRESS = "progress"
BUCKET_NEEDS_HELP = "needs_help"
BUCKET_TO_VERIFY = "to_verify"
STATE_READY = "ready"
STATE_NO_RECORDS = "no_records"
STATE_WITHDRAWN = "withdrawn"
PACK_SUBMIT_COMMAND = "submit_practice_pack_item"
MAX_TASK_LABEL_CHARS = 160
APPEARANCE_RECORD_LIMIT = 200
WITHDRAWN = object()
JUDGED_RESULTS = ("correct", "partial", "wrong")

LIMITATION_APP_ONLY = "应用内记录不能证明外部无辅助，明确未记录不等于完全独立"
LIMITATION_NO_MASTERY = "只展示已有记录，不代表长期能力或掌握结论"
LIMITATION_SELF_REPORT = "学习者自述只是主张，未经正式验证"


def load_revoked_refs(*, db_path: Path | str) -> frozenset[str]:
    """Read global revocations; a failed read must not fake an empty history."""

    try:
        return read_global_revoked_refs(db_path=db_path)
    except Exception as exc:
        raise StudyThreadError(
            "SOURCE_UNAVAILABLE",
            "读取已撤回记录失败，暂不能生成学习摘要。",
            503,
        ) from exc


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text or None


def _bounded_label(value: object, fallback: str) -> str:
    text = _text(value)
    if text is None:
        return fallback
    if len(text) <= MAX_TASK_LABEL_CHARS:
        return text
    return text[: MAX_TASK_LABEL_CHARS - 1] + "…"


def _category_label(category: str) -> str:
    return CATEGORY_LABELS[category]


def _base_limitations(category: str) -> list[str]:
    if category == CATEGORY_INDEPENDENT:
        return [LIMITATION_APP_ONLY, LIMITATION_NO_MASTERY]
    if category == CATEGORY_ASSISTED:
        return ["在应用内提示或帮助下完成，不直接宣称独立能力", LIMITATION_NO_MASTERY]
    if category == CATEGORY_SELF_REPORTED:
        return [LIMITATION_SELF_REPORT, LIMITATION_NO_MASTERY]
    return [LIMITATION_NO_MASTERY]


def _record_ref(
    *,
    kind: str,
    record_id: str | None,
    thread_id: str,
    attempt_id: str | None = None,
    prompt_id: str | None = None,
    response_id: str | None = None,
    question_id: str | None = None,
    checkpoint_id: str | None = None,
    document_id: str | None = None,
    learning_unit_id: str | None = None,
    observation_id: str | None = None,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "id": record_id,
        "threadId": thread_id,
        "attemptId": attempt_id,
        "promptId": prompt_id,
        "responseId": response_id,
        "questionId": question_id,
        "checkpointId": checkpoint_id,
        "documentId": document_id,
        "learningUnitId": learning_unit_id,
        "observationId": observation_id,
    }


def _item(
    *,
    thread_id: str,
    task_key: str,
    task_label: str,
    category: str,
    bucket: str,
    basis: str,
    limitations: Sequence[str],
    occurred_at: str | None,
    record: Mapping[str, Any],
    record_id: str,
) -> dict[str, Any]:
    merged = list(_base_limitations(category))
    for limitation in limitations:
        if limitation and limitation not in merged:
            merged.append(limitation)
    return {
        "threadId": thread_id,
        "taskKey": task_key,
        "taskLabel": task_label,
        "category": category,
        "categoryLabel": _category_label(category),
        "bucket": bucket,
        "basis": basis,
        "limitations": merged,
        "occurredAt": occurred_at,
        "record": dict(record),
        "recordId": record_id,
    }


def _review_conflict(conn: sqlite3.Connection, attempt_id: str | None) -> str | None:
    if attempt_id is None:
        return None
    projection = attempt_review_projection_in_connection(conn, attempt_id)
    latest = projection.get("latestReview")
    if not isinstance(latest, Mapping):
        return None
    verdict = _text(latest.get("verdict"))
    if verdict in {"overturned", "ambiguous"}:
        reason = _text(latest.get("reason")) or ""
        suffix = f"：{reason}" if reason else ""
        return f"复核结论为 {verdict}{suffix}；原判不用于显示进展"
    return None


def _self_assessment_conflict(result: str, assessment: str | None) -> str | None:
    if assessment is None:
        return None
    if result == "correct" and assessment in {"partial", "unsure"}:
        return f"系统判定为正确，但学习者自评为 {assessment}，证据不一致"
    if result in {"wrong", "partial"} and assessment == "understood":
        return f"系统判定为 {result}，但学习者自评为 understood，证据不一致"
    return None


def _classify_judged(
    *,
    result: str,
    hint_state: str,
    self_assessment: str | None,
    review_conflict: str | None,
    attempt_id: str | None,
    source_label: str,
) -> tuple[str, str, str, list[str]]:
    limitations: list[str] = []
    if review_conflict is not None:
        return (
            CATEGORY_UNKNOWN,
            BUCKET_TO_VERIFY,
            f"{source_label}判定为 {result}，但{review_conflict}",
            [review_conflict],
        )
    assessment_conflict = _self_assessment_conflict(result, self_assessment)
    if assessment_conflict is not None:
        return (
            CATEGORY_UNKNOWN,
            BUCKET_TO_VERIFY,
            f"{source_label}判定为 {result}，{assessment_conflict}",
            [assessment_conflict],
        )
    if result == "correct":
        if hint_state == HINT_STATE_NOT_RECORDED:
            basis = (
                f"{source_label} {attempt_id} 结果正确，"
                "作答前应用内未展示提示"
            )
            return CATEGORY_INDEPENDENT, BUCKET_PROGRESS, basis, limitations
        if hint_state == HINT_STATE_SHOWN:
            basis = (
                f"{source_label} {attempt_id} 结果正确，"
                "作答前应用内已展示提示"
            )
            return CATEGORY_ASSISTED, BUCKET_PROGRESS, basis, limitations
        limitations.append("提示可见性未知，无法区分独立完成或辅助完成")
        return (
            CATEGORY_UNKNOWN,
            BUCKET_TO_VERIFY,
            f"{source_label} {attempt_id} 结果正确，但提示可见性未知",
            limitations,
        )
    if result in {"wrong", "partial"}:
        label = "错误" if result == "wrong" else "部分正确"
        basis = f"{source_label} {attempt_id} 结果{label}，仍需帮助或再次验证"
        if hint_state == HINT_STATE_SHOWN:
            basis += "（作答前有应用内提示记录）"
        elif hint_state == HINT_STATE_UNKNOWN:
            limitations.append("提示可见性未知")
        return CATEGORY_UNKNOWN, BUCKET_NEEDS_HELP, basis, limitations
    return (
        CATEGORY_UNKNOWN,
        BUCKET_TO_VERIFY,
        f"{source_label} {attempt_id} 尚无可用判定",
        ["结果未知，不能据此判定完成"],
    )


def _challenge_record(
    conn: sqlite3.Connection,
    thread: sqlite3.Row,
    challenge: sqlite3.Row,
    revoked_refs: frozenset[str],
) -> dict[str, Any] | object | None:
    thread_id = str(thread["id"])
    state = str(challenge["state"])
    prompt_id = (
        str(challenge["prompt_id"]) if challenge["prompt_id"] is not None else None
    )
    challenge_id = str(challenge["id"])
    if state == "abandoned":
        return None
    if state != "submitted":
        if not challenge_is_answerable(conn, challenge):
            return None
        prompt = get_prompt(conn, prompt_id) if prompt_id is not None else None
        label = _bounded_label(
            None if prompt is None else prompt["body"],
            f"演练题 {challenge_id}",
        )
        record = _record_ref(
            kind="challenge",
            record_id=challenge_id,
            thread_id=thread_id,
            prompt_id=prompt_id,
            question_id=None
            if challenge["practice_question_id"] is None
            else str(challenge["practice_question_id"]),
        )
        return {
            "taskKey": f"challenge:{challenge_id}",
            "taskLabel": label,
            "category": CATEGORY_UNKNOWN,
            "bucket": BUCKET_TO_VERIFY,
            "basis": f"演练题 {challenge_id} 已布置、尚未提交作答",
            "limitations": ["尚无作答记录，不能据此判定完成或未完成"],
            "occurredAt": str(challenge["created_at"]),
            "record": record,
            "recordId": challenge_id,
        }
    try:
        session = review_session_service.get_session_in_tx(
            conn, str(challenge["review_session_id"]), include_records=False
        )
    except review_session_service.ReviewSessionError:
        session = None
    if session is not None and session.get("state") == "abandoned":
        return WITHDRAWN
    snapshot = saved_submission(conn, thread, challenge)
    if snapshot is None:
        record = _record_ref(
            kind="challenge",
            record_id=challenge_id,
            thread_id=thread_id,
            prompt_id=prompt_id,
            question_id=None
            if challenge["practice_question_id"] is None
            else str(challenge["practice_question_id"]),
        )
        return {
            "taskKey": f"challenge:{challenge_id}",
            "taskLabel": _bounded_label(None, f"演练题 {challenge_id}"),
            "category": CATEGORY_UNKNOWN,
            "bucket": BUCKET_TO_VERIFY,
            "basis": f"演练题 {challenge_id} 标记已提交，但没有可读取的作答记录",
            "limitations": ["作答原文或会话记录缺失，不能据此判定进展"],
            "occurredAt": str(challenge["updated_at"]),
            "record": record,
            "recordId": challenge_id,
        }
    formal = snapshot.get("formalJudgement")
    judgement = formal if isinstance(formal, Mapping) else {}
    attempt_id = _text(judgement.get("attemptId"))
    if attempt_id is not None and f"answer_attempts:{attempt_id}" in revoked_refs:
        return WITHDRAWN
    response = snapshot.get("response")
    response_map = response if isinstance(response, Mapping) else {}
    response_id = _text(snapshot.get("responseId"))
    self_assessment = _text(response_map.get("selfAssessment"))
    hint_state_map = snapshot.get("hintState")
    hint_state = (
        _text(hint_state_map.get("state"))
        if isinstance(hint_state_map, Mapping)
        else HINT_STATE_UNKNOWN
    ) or HINT_STATE_UNKNOWN
    question_id = (
        str(challenge["practice_question_id"])
        if challenge["practice_question_id"] is not None
        else None
    )
    if question_id is not None:
        task_key = f"question:{question_id}"
    else:
        task_key = f"prompt:{prompt_id or challenge_id}"
    label = _bounded_label(snapshot.get("promptBody"), f"演练题 {challenge_id}")
    locator = (
        get_answer_attempt_locator(conn, attempt_id)
        if attempt_id is not None
        else None
    )
    record = _record_ref(
        kind="challenge",
        record_id=response_id or challenge_id,
        thread_id=thread_id,
        attempt_id=attempt_id,
        prompt_id=prompt_id,
        response_id=response_id,
        question_id=question_id,
        document_id=None if locator is None else locator.get("documentId"),
        learning_unit_id=None if locator is None else locator.get("learningUnitId"),
    )
    result = _text(judgement.get("result")) or "unknown"
    source = _text(judgement.get("source")) or "not_judged"
    occurred_at = _text(snapshot.get("submittedAt")) or str(challenge["updated_at"])
    if source == "app_judged" and result in JUDGED_RESULTS:
        conflict = _review_conflict(conn, attempt_id)
        category, bucket, basis, limitations = _classify_judged(
            result=result,
            hint_state=hint_state,
            self_assessment=self_assessment,
            review_conflict=conflict,
            attempt_id=attempt_id,
            source_label="正式作答",
        )
    else:
        category = CATEGORY_UNKNOWN
        bucket = BUCKET_TO_VERIFY
        reason = _text(judgement.get("reason"))
        suffix = f"（{reason}）" if reason else ""
        basis = f"演练题 {challenge_id} 已保存作答，但没有形成正式判定{suffix}"
        limitations = ["开放练习或缺少可用标准，未形成正式判定"]
    return {
        "taskKey": task_key,
        "taskLabel": label,
        "category": category,
        "bucket": bucket,
        "basis": basis,
        "limitations": limitations,
        "occurredAt": occurred_at,
        "record": record,
        "recordId": record["id"] or challenge_id,
    }


def _pack_record(
    conn: sqlite3.Connection,
    thread_id: str,
    row: sqlite3.Row,
    revoked_refs: frozenset[str],
) -> dict[str, Any] | object | None:
    result = load_json(row["result_json"], None)
    if not isinstance(result, Mapping):
        return None
    item_id = _text(result.get("itemId"))
    if item_id is None:
        return None
    attempt_id = _text(result.get("attemptId"))
    if attempt_id is not None and f"answer_attempts:{attempt_id}" in revoked_refs:
        return WITHDRAWN
    question_id = _text(result.get("questionId"))
    pack_id = _text(result.get("packId"))
    hint_map = practice_pack_hint_state(
        result,
        thread_id=thread_id,
        item_id=item_id,
        pack_id=pack_id,
    )
    hint_state = _text(hint_map.get("state")) or HINT_STATE_UNKNOWN
    judged = result.get("judged") is not False
    outcome = _text(result.get("result")) or "unknown"
    task_key = (
        f"question:{question_id}" if question_id is not None else f"pack_item:{item_id}"
    )
    question = get_question(conn, question_id) if question_id is not None else None
    label = _bounded_label(
        result.get("prompt")
        or result.get("stem")
        or result.get("taskLabel")
        or (None if question is None else question["stem"]),
        f"题包题目 {item_id}",
    )
    record = _record_ref(
        kind="practice_pack",
        record_id=item_id,
        thread_id=thread_id,
        attempt_id=attempt_id,
        question_id=question_id,
        observation_id=_text(result.get("observationId")),
    )
    occurred_at = str(row["created_at"]) if row["created_at"] is not None else None
    if not judged:
        category = CATEGORY_UNKNOWN
        bucket = BUCKET_TO_VERIFY
        basis = f"题包题目 {item_id} 已提交开放作答，未形成正式判定"
        limitations = ["开放练习记录不作为正式证据"]
    elif outcome in JUDGED_RESULTS:
        category, bucket, basis, limitations = _classify_judged(
            result=outcome,
            hint_state=hint_state,
            self_assessment=None,
            review_conflict=_review_conflict(conn, attempt_id),
            attempt_id=item_id,
            source_label="题包作答",
        )
    else:
        category = CATEGORY_UNKNOWN
        bucket = BUCKET_TO_VERIFY
        basis = f"题包题目 {item_id} 结果未知，尚无可用判定"
        limitations = ["结果未知，不能据此判定完成"]
    return {
        "taskKey": task_key,
        "taskLabel": label,
        "category": category,
        "bucket": bucket,
        "basis": basis,
        "limitations": limitations,
        "occurredAt": occurred_at,
        "record": record,
        "recordId": item_id,
    }


def _checkpoint_record(
    thread_id: str, checkpoint: sqlite3.Row, revoked_refs: frozenset[str]
) -> dict[str, Any] | None:
    checkpoint_id = str(checkpoint["id"])
    if f"study_thread_checkpoints:{checkpoint_id}" in revoked_refs:
        return None
    entry_kind = str(checkpoint["entry_kind"])
    if entry_kind in {"challenge_result", "next_action"}:
        return None
    quote = _text(checkpoint["learner_quote"])
    summary = _text(checkpoint["checkpoint_summary"])
    if quote is None and summary is None:
        return None
    label = _bounded_label(quote or summary, f"学习记录 {checkpoint_id}")
    record = _record_ref(
        kind="checkpoint",
        record_id=checkpoint_id,
        thread_id=thread_id,
        checkpoint_id=checkpoint_id,
        prompt_id=_text(checkpoint["prompt_id"]),
        response_id=_text(checkpoint["response_id"]),
    )
    if entry_kind == "open_question":
        return {
            "taskKey": f"checkpoint:{checkpoint_id}",
            "taskLabel": label,
            "category": CATEGORY_UNKNOWN,
            "bucket": BUCKET_TO_VERIFY,
            "basis": f"搁置疑问 {checkpoint_id} 尚未验证",
            "limitations": ["疑问已记录但还没有返回或验证记录"],
            "occurredAt": str(checkpoint["created_at"]),
            "record": record,
            "recordId": checkpoint_id,
        }
    return {
        "taskKey": f"checkpoint:{checkpoint_id}",
        "taskLabel": label,
        "category": CATEGORY_SELF_REPORTED,
        "bucket": BUCKET_TO_VERIFY,
        "basis": f"学习者自述记录 {checkpoint_id}，没有对应正式判定",
        "limitations": [],
        "occurredAt": str(checkpoint["created_at"]),
        "record": record,
        "recordId": checkpoint_id,
    }


def _records_for_thread(
    conn: sqlite3.Connection,
    thread: sqlite3.Row,
    revoked_refs: frozenset[str],
) -> tuple[list[dict[str, Any]], int]:
    thread_id = str(thread["id"])
    records: list[dict[str, Any]] = []
    withdrawn = 0
    for challenge in list_challenges(conn, thread_id):
        record = _challenge_record(conn, thread, challenge, revoked_refs)
        if record is WITHDRAWN:
            withdrawn += 1
            continue
        if isinstance(record, dict):
            records.append(record)
    for row in list_thread_receipt_results(conn, thread_id):
        if str(row["command"]) != PACK_SUBMIT_COMMAND:
            continue
        record = _pack_record(conn, thread_id, row, revoked_refs)
        if record is WITHDRAWN:
            withdrawn += 1
            continue
        if record is not None:
            records.append(record)
    for checkpoint in list_checkpoints(conn, thread_id):
        record = _checkpoint_record(thread_id, checkpoint, revoked_refs)
        if record is not None:
            records.append(record)
    return records[:APPEARANCE_RECORD_LIMIT], withdrawn


def _sort_key(record: Mapping[str, Any]) -> tuple[str, str]:
    return (str(record.get("occurredAt") or ""), str(record.get("recordId") or ""))


def _group_latest(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        grouped.setdefault(str(record["taskKey"]), []).append(record)
    items: list[dict[str, Any]] = []
    for group in grouped.values():
        ordered = sorted(group, key=_sort_key)
        latest = ordered[-1]
        earlier = ordered[:-1]
        limitations = list(latest.get("limitations") or [])
        basis = str(latest["basis"])
        if earlier:
            earlier_outcomes = {
                str(entry.get("bucket") or "") for entry in earlier
            }
            basis += f"；同一任务另有 {len(earlier)} 条较早记录"
            has_change = (
                BUCKET_NEEDS_HELP in earlier_outcomes
                or BUCKET_TO_VERIFY in earlier_outcomes
            )
            if latest["bucket"] == BUCKET_PROGRESS and has_change:
                limitations.append("与此前记录相比有变化，但只说明这次记录，不代表长期趋势")
        item = _item(
            thread_id=str(latest["record"]["threadId"]),
            task_key=str(latest["taskKey"]),
            task_label=str(latest["taskLabel"]),
            category=str(latest["category"]),
            bucket=str(latest["bucket"]),
            basis=basis,
            limitations=limitations,
            occurred_at=latest.get("occurredAt"),
            record=latest["record"],
            record_id=str(latest["recordId"]),
        )
        item["earlierRecordCount"] = len(earlier)
        items.append(item)
    items.sort(
        key=lambda item: (str(item.get("occurredAt") or ""), item["taskKey"]),
        reverse=True,
    )
    return items


def attach_record_summaries(
    conn: sqlite3.Connection,
    rows: Sequence[sqlite3.Row],
    summaries: Sequence[dict[str, Any]],
    *,
    db_path: Path | str,
) -> None:
    """Attach one read-only summary to each listed thread row in place."""

    revoked_refs = load_revoked_refs(db_path=db_path)
    for row, summary in zip(rows, summaries, strict=True):
        summary["recordSummary"] = build_thread_record_summary(
            conn, row, revoked_refs=revoked_refs
        )


def build_thread_record_summary(
    conn: sqlite3.Connection,
    thread: sqlite3.Row,
    *,
    revoked_refs: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Group one thread's saved records by task into the three summary buckets."""

    thread_id = str(thread["id"])
    if f"study_threads:{thread_id}" in revoked_refs:
        return {
            "version": SUMMARY_VERSION,
            "threadId": thread_id,
            "state": STATE_WITHDRAWN,
            "items": [],
            "progress": [],
            "needsHelp": [],
            "toVerify": [],
            "withdrawnCount": 0,
            "counts": {"progress": 0, "needsHelp": 0, "toVerify": 0},
            "limitations": ["这条学习记录已撤回，不再据此显示进展或能力状态"],
        }
    records, withdrawn = _records_for_thread(conn, thread, revoked_refs)
    items = _group_latest(records)
    progress = [item for item in items if item["bucket"] == BUCKET_PROGRESS]
    needs_help = [item for item in items if item["bucket"] == BUCKET_NEEDS_HELP]
    to_verify = [item for item in items if item["bucket"] == BUCKET_TO_VERIFY]
    limitations = [LIMITATION_NO_MASTERY]
    if withdrawn:
        limitations.append(f"有 {withdrawn} 条记录已撤回，未计入进展")
    return {
        "version": SUMMARY_VERSION,
        "threadId": thread_id,
        "state": STATE_READY if items else STATE_NO_RECORDS,
        "items": items,
        "progress": progress,
        "needsHelp": needs_help,
        "toVerify": to_verify,
        "withdrawnCount": withdrawn,
        "counts": {
            "progress": len(progress),
            "needsHelp": len(needs_help),
            "toVerify": len(to_verify),
        },
        "limitations": limitations,
    }


__all__ = [
    "BUCKET_NEEDS_HELP",
    "BUCKET_PROGRESS",
    "BUCKET_TO_VERIFY",
    "CATEGORY_ASSISTED",
    "CATEGORY_INDEPENDENT",
    "CATEGORY_LABELS",
    "CATEGORY_SELF_REPORTED",
    "CATEGORY_UNKNOWN",
    "STATE_NO_RECORDS",
    "STATE_READY",
    "STATE_WITHDRAWN",
    "SUMMARY_VERSION",
    "attach_record_summaries",
    "build_thread_record_summary",
    "load_revoked_refs",
]
