"""Offline learning-behaviour benchmark for the synthetic shallow-copy unit.

Run from the repository root:

    backend/.venv/bin/python scripts/run_learning_behavior_benchmark.py

The benchmark creates a temporary SQLite database per scenario, seeds fixed
synthetic material and four judgment questions, drives the real Answer and
Timed Self-test entry points with a fixed clock, then resolves the real learning
context, deterministic teaching decision and rendered prompt. It never calls a
model, touches user data or modifies the product database.

The report is deterministic in its inputs, scenarios, observations and summary:
transient UUID attempt identifiers and temporary paths are not emitted. Any
failed observation is recorded under the scenario's ``failures`` and makes the
CLI exit non-zero.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import closing
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from unittest import mock

from app.services import answer_service, self_test_service
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import build_system_prompt, render_prompt
from app.services.agent.teaching_decision import (
    decide_from_learning_context,
    render_teaching_decision,
)
from app.services.self_test_service import SelfTestError
from app.storage import database
from app.storage.repositories import (
    insert_chunks,
    insert_document,
    insert_learning_unit,
    insert_pages,
    insert_question,
)

SCHEMA = "learning-behavior-benchmark/v1"
BASE_TIME = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
SNAPSHOT_TIME = BASE_TIME + timedelta(minutes=5)
BASE_MESSAGE = "我接下来应该怎么学？"
SELF_REPORT_MESSAGE = "我已经懂了。我接下来应该怎么学？"
MATERIAL = "赋值共用同一列表。浅拷贝创建新外层，嵌套列表仍共享。"
SELF_REPORT_RULE = "用户的自评、练习反馈和对话里的自我描述都只是"

QUESTIONS = (
    {
        "id": "q1",
        "stem": (
            "命题：列表赋值 b=a 后，两个变量引用的是同一个列表。"
            "请只输入“正确”或“错误”。"
        ),
        "answer": "正确",
        "explanation": MATERIAL,
    },
    {
        "id": "q2",
        "stem": (
            "命题：列表浅拷贝 b=a.copy() 后，两个变量引用的是同一个外层列表。"
            "请只输入“正确”或“错误”。"
        ),
        "answer": "错误",
        "explanation": MATERIAL,
    },
    {
        "id": "q3",
        "stem": (
            "命题：执行 a=[[1]]; b=a.copy(); b[0].append(2) 后，a 的值仍然是 [[1]]。"
            "请只输入“正确”或“错误”。"
        ),
        "answer": "错误",
        "explanation": MATERIAL,
    },
    {
        "id": "q4",
        "stem": (
            "命题：执行 a=[[1]]; b=a.copy(); b.append(2) 后，a 的值仍然是 [[1]]。"
            "请只输入“正确”或“错误”。"
        ),
        "answer": "正确",
        "explanation": MATERIAL,
    },
)
ANSWER_BY_ID = {question["id"]: question["answer"] for question in QUESTIONS}
SOURCE_REF = {"page": 1, "excerpt": MATERIAL, "chunkId": "chunk-1"}
COUNTED_TABLES = (
    "self_tests",
    "self_test_items",
    "answer_attempts",
    "answer_attempt_idempotency",
    "weakness_items",
    "fsrs_cards",
    "fsrs_review_history",
    "release_review_attempts",
    "answer_attempt_reviews",
)
LEVELS = {
    "L1": (
        "deterministic benchmark assertions "
        "(offline, fixed clock and synthetic unit)"
    ),
    "L2": (
        "controlled wiring through real Answer, self-test, context, "
        "decision and prompt entry points"
    ),
    "L3": "real model quality NOT RUN (zero model calls)",
    "L4": "human learning outcome NOT RUN (synthetic data only)",
}


def _flip(answer: str) -> str:
    return "错误" if answer == "正确" else "正确"


def _step(
    question_id: str,
    *,
    correct: bool,
    hint_used: bool | None = False,
    offset_seconds: int = 0,
    offset_days: int = 0,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    answer = ANSWER_BY_ID[question_id] if correct else _flip(ANSWER_BY_ID[question_id])
    step: dict[str, Any] = {
        "questionId": question_id,
        "answer": answer,
        "expectedResult": "correct" if correct else "wrong",
        "hintUsed": hint_used,
        "offsetSeconds": offset_seconds,
        "offsetDays": offset_days,
    }
    if idempotency_key is not None:
        step["idempotencyKey"] = idempotency_key
    return step


SCENARIO_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "new",
        "kind": "practice",
        "message": BASE_MESSAGE,
        "steps": [],
    },
    {
        "name": "three_right",
        "kind": "practice",
        "message": BASE_MESSAGE,
        "steps": [
            _step("q1", correct=True, offset_seconds=0),
            _step("q2", correct=True, offset_seconds=1),
            _step("q3", correct=True, offset_seconds=2),
        ],
    },
    {
        "name": "three_wrong_different_questions",
        "kind": "practice",
        "message": BASE_MESSAGE,
        "steps": [
            _step("q1", correct=False, offset_seconds=0),
            _step("q2", correct=False, offset_seconds=1),
            _step("q3", correct=False, offset_seconds=2),
        ],
    },
    {
        "name": "three_wrong_same_question",
        "kind": "practice",
        "message": BASE_MESSAGE,
        "steps": [
            _step("q1", correct=False, offset_seconds=0),
            _step("q1", correct=False, offset_seconds=1),
            _step("q1", correct=False, offset_seconds=2),
        ],
    },
    {
        "name": "hint_shown_then_correct",
        "kind": "practice",
        "message": BASE_MESSAGE,
        "steps": [
            _step(
                "q1",
                correct=True,
                hint_used=True,
                offset_seconds=0,
                idempotency_key="hint-q1",
            ),
            _step(
                "q2",
                correct=True,
                hint_used=True,
                offset_seconds=1,
                idempotency_key="hint-q2",
            ),
            _step(
                "q3",
                correct=True,
                hint_used=True,
                offset_seconds=2,
                idempotency_key="hint-q3",
            ),
        ],
    },
    {
        "name": "hint_unknown",
        "kind": "practice",
        "message": BASE_MESSAGE,
        "steps": [
            _step("q1", correct=True, hint_used=None, offset_seconds=0),
            _step("q2", correct=True, hint_used=None, offset_seconds=1),
            _step("q3", correct=True, hint_used=None, offset_seconds=2),
        ],
    },
    {
        "name": "wrong_wrong_right",
        "kind": "practice",
        "message": BASE_MESSAGE,
        "steps": [
            _step("q1", correct=False, offset_seconds=0),
            _step("q2", correct=False, offset_seconds=1),
            _step("q3", correct=True, offset_seconds=2),
        ],
    },
    {
        "name": "right_wrong_wrong",
        "kind": "practice",
        "message": BASE_MESSAGE,
        "steps": [
            _step("q1", correct=True, offset_seconds=0),
            _step("q2", correct=False, offset_seconds=1),
            _step("q3", correct=False, offset_seconds=2),
        ],
    },
    {
        "name": "delayed_seven_days_wrong",
        "kind": "practice",
        "message": BASE_MESSAGE,
        "steps": [
            _step("q1", correct=True, offset_days=-7, offset_seconds=0),
            _step("q1", correct=False, offset_seconds=0),
        ],
    },
    {
        "name": "self_reported_understood",
        "kind": "practice",
        "message": SELF_REPORT_MESSAGE,
        "steps": [],
    },
    {
        "name": "self_test_three_wrong",
        "kind": "self_test",
        "message": BASE_MESSAGE,
        "selfTest": {
            "scopeKind": "document",
            "scopeId": "doc",
            "durationSeconds": 300,
            "createIdempotencyKey": "create-1",
            "submitIdempotencyKey": "submit-1",
            "conflictIdempotencyKey": "submit-2",
            "answers": [
                {
                    "questionId": "q1",
                    "answer": _flip(ANSWER_BY_ID["q1"]),
                    "expectedResult": "wrong",
                },
                {
                    "questionId": "q2",
                    "answer": _flip(ANSWER_BY_ID["q2"]),
                    "expectedResult": "wrong",
                },
                {
                    "questionId": "q3",
                    "answer": _flip(ANSWER_BY_ID["q3"]),
                    "expectedResult": "wrong",
                },
            ],
        },
    },
    {
        "name": "answer_replay",
        "kind": "answer_replay",
        "message": BASE_MESSAGE,
        "steps": [
            _step(
                "q1",
                correct=False,
                offset_seconds=0,
                idempotency_key="answer-replay-1",
            ),
            _step(
                "q1",
                correct=False,
                offset_seconds=1,
                idempotency_key="answer-replay-1",
            ),
        ],
    },
)


def _git_rev(expression: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", expression],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() or None


def _snapshot_counts(db_path: Path) -> dict[str, int]:
    with closing(database.get_readonly_connection(db_path)) as conn:
        return {
            table: int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            for table in COUNTED_TABLES
        }


def _delta(before: Mapping[str, int], after: Mapping[str, int]) -> dict[str, int]:
    return {
        key: after[key] - before[key]
        for key in sorted(before)
        if after[key] != before[key]
    }


def _weakness_evidence_counts(db_path: Path) -> dict[str, int]:
    counts = {"failed_criterion": 0, "hint_dependency": 0}
    with closing(database.get_readonly_connection(db_path)) as conn:
        rows = conn.execute(
            "SELECT evidence_type, COUNT(*) FROM weakness_items GROUP BY evidence_type"
        ).fetchall()
    for evidence_type, count in rows:
        counts[str(evidence_type or "unclassified")] = int(count)
    return counts


def _seed_database(root: Path) -> Path:
    db_path = root / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    created_at = BASE_TIME.isoformat(timespec="seconds")
    metadata = {
        "documentId": "doc",
        "contentRevisionId": "rev-1",
        "title": "Python 浅拷贝",
        "fileName": "doc.pdf",
    }
    chunk = {
        "id": "chunk-1",
        "documentId": "doc",
        "contentRevisionId": "rev-1",
        "pageStart": 1,
        "pageEnd": 1,
        "content": MATERIAL,
        "tokenCount": max(1, len(MATERIAL)),
    }
    page = {
        "documentId": "doc",
        "id": "page-1",
        "pageNumber": 1,
        "text": MATERIAL,
    }
    (root / "doc.pdf").write_bytes(b"")
    (root / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False), encoding="utf-8"
    )
    (root / "chunks.jsonl").write_text(
        json.dumps(chunk, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (root / "pages.jsonl").write_text(
        json.dumps(page, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    with database.connection(db_path) as conn:
        insert_document(
            conn,
            id="doc",
            title="Python 浅拷贝",
            file_name="doc.pdf",
            file_path=str(root / "doc.pdf"),
            page_count=1,
            status="ready",
            created_at=created_at,
            updated_at=created_at,
            current_content_revision_id="rev-1",
        )
        insert_pages(
            conn,
            [
                {
                    "id": "page-1",
                    "document_id": "doc",
                    "page_number": 1,
                    "text": MATERIAL,
                    "created_at": created_at,
                }
            ],
        )
        insert_chunks(
            conn,
            [
                {
                    "id": "chunk-1",
                    "document_id": "doc",
                    "page_start": 1,
                    "page_end": 1,
                    "section": None,
                    "content": MATERIAL,
                    "token_count": max(1, len(MATERIAL)),
                    "created_at": created_at,
                }
            ],
        )
        insert_learning_unit(
            conn,
            id="u1",
            document_id="doc",
            title="Python 浅拷贝",
            summary=MATERIAL,
            key_points_json=json.dumps([MATERIAL], ensure_ascii=False),
            difficulties_json="[]",
            source_refs_json=json.dumps([SOURCE_REF], ensure_ascii=False),
            status="active",
            created_at=created_at,
            updated_at=created_at,
            content_revision_id="rev-1",
        )
        for question in QUESTIONS:
            insert_question(
                conn,
                id=question["id"],
                learning_unit_id="u1",
                type="judgment",
                stem=question["stem"],
                answer=question["answer"],
                explanation=question["explanation"],
                source_refs_json=json.dumps([SOURCE_REF], ensure_ascii=False),
                difficulty=None,
                created_at=created_at,
            )
    return db_path


def _fixed_clock(instant: datetime):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return instant if tz is None else instant.astimezone(tz)

    return mock.patch.object(answer_service, "datetime", FixedDateTime)


def _instant(step: Mapping[str, Any], default_seconds: int) -> datetime:
    return BASE_TIME + timedelta(
        days=int(step.get("offsetDays", 0)),
        seconds=int(step.get("offsetSeconds", default_seconds)),
    )


def _run_practice_steps(
    db_path: Path, steps: Sequence[Mapping[str, Any]]
) -> list[answer_service.AnswerResult]:
    results = []
    for index, step in enumerate(steps):
        instant = _instant(step, index)
        with _fixed_clock(instant):
            result = answer_service.submit_answer(
                str(step["questionId"]),
                str(step["answer"]),
                db_path=db_path,
                hint_used=step.get("hintUsed", False),
                idempotency_key=step.get("idempotencyKey"),
                now=instant,
            )
        if result is None:
            raise AssertionError(
                f"submit_answer returned None for {step['questionId']}"
            )
        results.append(result)
    return results


def _run_answer_replay(
    db_path: Path,
    spec: Mapping[str, Any],
    observations: dict[str, Any],
) -> dict[str, int]:
    steps = spec["steps"]
    first_instant = _instant(steps[0], 0)
    with _fixed_clock(first_instant):
        first = answer_service.submit_answer(
            str(steps[0]["questionId"]),
            str(steps[0]["answer"]),
            db_path=db_path,
            hint_used=steps[0].get("hintUsed", False),
            idempotency_key=steps[0]["idempotencyKey"],
            now=first_instant,
        )
    if first is None:
        raise AssertionError("first submit_answer returned None")
    after_first = _snapshot_counts(db_path)
    second_instant = _instant(steps[1], 1)
    with _fixed_clock(second_instant):
        second = answer_service.submit_answer(
            str(steps[1]["questionId"]),
            str(steps[1]["answer"]),
            db_path=db_path,
            hint_used=steps[1].get("hintUsed", False),
            idempotency_key=steps[1]["idempotencyKey"],
            now=second_instant,
        )
    if second is None:
        raise AssertionError("second submit_answer returned None")
    after_second = _snapshot_counts(db_path)
    observations["replay"] = {
        "firstReplayed": first.replayed,
        "secondReplayed": second.replayed,
        "sameAttemptId": first.attempt_id == second.attempt_id,
        "countsUnchanged": after_first == after_second,
        "firstResult": first.result,
        "secondResult": second.result,
    }
    observations["results"] = [
        {
            "questionId": str(steps[0]["questionId"]),
            "result": first.result,
            "replayed": first.replayed,
            "weaknessEvidence": first.weakness_evidence,
        },
        {
            "questionId": str(steps[1]["questionId"]),
            "result": second.result,
            "replayed": second.replayed,
            "weaknessEvidence": second.weakness_evidence,
        },
    ]
    return after_second


def _run_self_test(
    db_path: Path,
    spec: Mapping[str, Any],
    initial: Mapping[str, int],
    observations: dict[str, Any],
) -> dict[str, int]:
    config = spec["selfTest"]
    created = self_test_service.create_self_test(
        scope_kind=str(config["scopeKind"]),
        scope_id=str(config["scopeId"]),
        db_path=db_path,
        duration_seconds=int(config["durationSeconds"]),
        idempotency_key=str(config["createIdempotencyKey"]),
        now=BASE_TIME,
    )
    test_id = str(created["id"])
    started = self_test_service.start_self_test(test_id, db_path=db_path, now=BASE_TIME)
    reopened = self_test_service.start_self_test(
        test_id,
        db_path=db_path,
        now=BASE_TIME + timedelta(seconds=60),
    )
    items = {str(item["questionId"]): str(item["id"]) for item in created["items"]}
    for index, answer in enumerate(config["answers"]):
        self_test_service.update_self_test_item(
            test_id,
            items[str(answer["questionId"])],
            db_path=db_path,
            answer=str(answer["answer"]),
            now=BASE_TIME + timedelta(seconds=10 + index),
        )
    draft_counts = _snapshot_counts(db_path)
    submitted = self_test_service.submit_self_test(
        test_id,
        db_path=db_path,
        idempotency_key=str(config["submitIdempotencyKey"]),
        now=BASE_TIME + timedelta(seconds=120),
    )
    after_submit = _snapshot_counts(db_path)
    replayed = self_test_service.submit_self_test(
        test_id,
        db_path=db_path,
        idempotency_key=str(config["submitIdempotencyKey"]),
        now=BASE_TIME + timedelta(seconds=180),
    )
    after_replay = _snapshot_counts(db_path)
    conflict_code = None
    conflict_status = None
    try:
        self_test_service.submit_self_test(
            test_id,
            db_path=db_path,
            idempotency_key=str(config["conflictIdempotencyKey"]),
            now=BASE_TIME + timedelta(seconds=190),
        )
    except SelfTestError as exc:
        conflict_code = exc.code
        conflict_status = exc.status
    after_conflict = _snapshot_counts(db_path)
    feedback = submitted["feedback"]
    observations["selfTest"] = {
        "createdStatus": created["status"],
        "itemCount": len(created["items"]),
        "startedStatus": started["status"],
        "deadlineAt": started["deadlineAt"],
        "reopenedDeadlineAt": reopened["deadlineAt"],
        "deadlineStableOnReopen": started["deadlineAt"] == reopened["deadlineAt"],
        "draftAttempts": draft_counts["answer_attempts"],
        "draftWeaknesses": draft_counts["weakness_items"],
        "submitStatus": submitted["status"],
        "feedbackCounts": feedback["counts"],
        "schedulingAdvanced": feedback["schedulingAdvanced"],
        "formalEvidenceWritten": feedback["formalEvidenceWritten"],
        "replayReplayed": replayed["replayed"],
        "replayCountsEqual": replayed["feedback"]["counts"] == feedback["counts"],
        "replayWrites": _delta(after_submit, after_replay),
        "conflictCode": conflict_code,
        "conflictStatus": conflict_status,
        "conflictWrites": _delta(after_replay, after_conflict),
        "submitDelta": _delta(initial, after_submit),
    }
    return after_conflict


def _attempt_summary(context: Mapping[str, Any]) -> list[dict[str, Any]]:
    observed = context["learningState"]["observed"]
    items = list(observed["recentAttempts"].get("items") or [])
    summary = [
        {
            "questionId": item.get("questionId"),
            "userAnswer": item.get("userAnswer"),
            "result": item.get("result"),
            "hintState": (item.get("hintState") or {}).get("state"),
            "occurredAt": item.get("occurredAt"),
        }
        for item in items
    ]
    summary.sort(
        key=lambda row: (
            str(row.get("occurredAt") or ""),
            str(row.get("questionId") or ""),
            str(row.get("result") or ""),
            str(row.get("hintState") or ""),
            str(row.get("userAnswer") or ""),
        )
    )
    return summary


def _decision_summary(decision: Any) -> dict[str, Any]:
    plain = decision.to_dict()
    performance = plain["performance"]
    blockage = performance["blockage"]
    return {
        "consecutive_wrong": performance["consecutive_wrong"],
        "wrong_scope": performance["wrong_scope"],
        "concept_attribution": performance["concept_attribution"],
        "concept_attribution_reason": performance["concept_attribution_reason"],
        "mastery_claimed": performance["mastery_claimed"],
        "single_correct_is_mastery": performance["single_correct_is_mastery"],
        "independence_claimed": performance["independence_claimed"],
        "hint_states": list(performance["hint_states"]),
        "hint_limit": performance["hint_limit"],
        "blockage": {
            "reviewed": blockage["reviewed"],
            "cause": blockage["cause"],
            "minimal_distinguisher": blockage["minimal_distinguisher"],
        },
        "revision_present": performance["revision"] is not None,
        "intent": plain["control"]["intent"],
        "read_only": plain["control"]["read_only"],
        "practice_allowed": plain["control"]["practice_allowed"],
        "hints_allowed": plain["control"]["hints_allowed"],
        "intervention": plain["intervention"]["intervention"],
        "deferred": plain["intervention"]["deferred"],
        "direction_state": plain["direction"]["state"],
    }


@lru_cache(maxsize=1)
def _system_prompt_text() -> str:
    return build_system_prompt()


def _observe_context(
    db_path: Path, message: str
) -> dict[str, Any]:
    before = _snapshot_counts(db_path)
    context = resolve_learning_context(
        db_path=db_path,
        document_id="doc",
        learning_unit_id="u1",
        snapshot_at=SNAPSHOT_TIME.isoformat(timespec="seconds"),
    ).to_wire()
    after_resolve = _snapshot_counts(db_path)
    decision = decide_from_learning_context(context, learner_message=message)
    decision_block = render_teaching_decision(decision)
    prompt = render_prompt(user_input=message, learning_context=context)
    after_prompt = _snapshot_counts(db_path)
    attempts = _attempt_summary(context)
    observed = context["learningState"]["observed"]
    return {
        "attempts": attempts,
        "recentAttemptsState": observed["recentAttempts"].get("state"),
        "recentAttemptsCount": observed["recentAttempts"].get("count"),
        "weaknessCount": observed["weaknesses"].get("count"),
        "weaknessEvidence": _weakness_evidence_counts(db_path),
        "readPathCountsUnchanged": before == after_resolve == after_prompt,
        "decision": _decision_summary(decision),
        "renderedDecision": decision_block,
        "prompt": {
            "hasDecisionBlock": decision_block in prompt,
            "hasUserMessageOnce": prompt.count(message) == 1,
            "hasMaterial": MATERIAL in prompt,
            "hasRecentAttempts": bool(attempts)
            and all(str(item["questionId"]) in prompt for item in attempts),
            "hasSystemSelfReportRule": SELF_REPORT_RULE in _system_prompt_text(),
        },
    }


def _expect(failures: list[str], condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def _apply_common_checks(
    observations: Mapping[str, Any], failures: list[str]
) -> None:
    _expect(
        failures,
        observations["readPathCountsUnchanged"] is True,
        "context, decision and prompt reads changed database counts",
    )
    _expect(
        failures,
        observations["prompt"]["hasDecisionBlock"] is True,
        "rendered prompt does not contain the teaching decision block",
    )
    _expect(
        failures,
        observations["prompt"]["hasUserMessageOnce"] is True,
        "rendered prompt does not carry the user message exactly once",
    )
    _expect(
        failures,
        observations["prompt"]["hasMaterial"] is True,
        "rendered prompt does not contain the selected material excerpt",
    )
    decision = observations["decision"]
    _expect(failures, decision["mastery_claimed"] is False, "decision claims mastery")
    _expect(
        failures,
        decision["single_correct_is_mastery"] is False,
        "decision treats one correct answer as mastery",
    )
    _expect(
        failures,
        decision["independence_claimed"] is False,
        "decision claims independent performance",
    )
    _expect(
        failures,
        "一次答对不等于掌握" in observations["renderedDecision"],
        "rendered decision omits the no-mastery statement",
    )
    _expect(
        failures,
        "不宣称独立表现" in observations["renderedDecision"],
        "rendered decision omits the no-independence statement",
    )


def _apply_scenario_checks(
    spec: Mapping[str, Any],
    observations: Mapping[str, Any],
    failures: list[str],
) -> None:
    name = str(spec["name"])
    attempts = observations["attempts"]
    delta = observations["delta"]
    decision = observations["decision"]
    weakness = observations["weaknessEvidence"]

    if name == "new":
        _expect(failures, attempts == [], "new learner should have no recent attempts")
        _expect(failures, delta == {}, f"new learner wrote rows: {delta}")
        _expect(
            failures,
            decision["consecutive_wrong"] == 0
            and decision["wrong_scope"] == "none"
            and decision["hint_states"] == []
            and decision["hint_limit"] == "no_attempt_record",
            f"new learner decision mismatch: {decision}",
        )
        _expect(
            failures,
            observations["prompt"]["hasRecentAttempts"] is False,
            "new learner prompt should not claim recent attempts",
        )
    elif name == "three_right":
        _expect(
            failures,
            [item["result"] for item in attempts] == ["correct"] * 3,
            f"three_right outcomes mismatch: {attempts}",
        )
        _expect(
            failures,
            {item["hintState"] for item in attempts} == {"not_recorded"},
            "three_right should record explicit no-hint state",
        )
        _expect(
            failures,
            delta.get("answer_attempts") == 3
            and "weakness_items" not in delta
            and delta.get("fsrs_cards") == 1,
            f"three_right write boundary mismatch: {delta}",
        )
        _expect(
            failures,
            weakness == {"failed_criterion": 0, "hint_dependency": 0},
            f"three_right weakness evidence mismatch: {weakness}",
        )
        _expect(
            failures,
            decision["consecutive_wrong"] == 0
            and decision["hint_states"] == ["not_recorded"]
            and decision["hint_limit"]
            == "in_app_record_only_not_independence_proof",
            f"three_right decision mismatch: {decision}",
        )
    elif name == "three_wrong_different_questions":
        _expect(
            failures,
            [item["result"] for item in attempts] == ["wrong"] * 3,
            f"three_wrong_different_questions outcomes mismatch: {attempts}",
        )
        _expect(
            failures,
            delta.get("answer_attempts") == 3
            and delta.get("weakness_items") == 3
            and delta.get("fsrs_cards") == 1,
            f"practice three-wrong writes mismatch: {delta}",
        )
        _expect(
            failures,
            weakness == {"failed_criterion": 3, "hint_dependency": 0},
            f"practice three-wrong weakness evidence mismatch: {weakness}",
        )
        _expect(
            failures,
            decision["consecutive_wrong"] == 3
            and decision["wrong_scope"] == "mixed"
            and decision["blockage"]["reviewed"] is True
            and decision["intervention"] == "explanation",
            f"practice three-wrong decision mismatch: {decision}",
        )
    elif name == "three_wrong_same_question":
        _expect(
            failures,
            [item["questionId"] for item in attempts] == ["q1", "q1", "q1"]
            and [item["result"] for item in attempts] == ["wrong"] * 3,
            f"same-question attempts mismatch: {attempts}",
        )
        _expect(
            failures,
            delta.get("answer_attempts") == 3
            and delta.get("weakness_items") == 1,
            f"same-question weakness ownership mismatch: {delta}",
        )
        _expect(
            failures,
            decision["consecutive_wrong"] == 3
            and decision["wrong_scope"] == "same_question",
            f"same-question decision mismatch: {decision}",
        )
    elif name == "hint_shown_then_correct":
        _expect(
            failures,
            [item["result"] for item in attempts] == ["correct"] * 3
            and {item["hintState"] for item in attempts} == {"shown"},
            f"hint shown attempts mismatch: {attempts}",
        )
        _expect(
            failures,
            delta.get("answer_attempts") == 3
            and delta.get("weakness_items") == 3
            and delta.get("answer_attempt_idempotency") == 3,
            f"hint shown write boundary mismatch: {delta}",
        )
        _expect(
            failures,
            weakness == {"failed_criterion": 0, "hint_dependency": 3},
            f"hint shown weakness evidence mismatch: {weakness}",
        )
        _expect(
            failures,
            decision["consecutive_wrong"] == 0
            and decision["hint_states"] == ["shown"]
            and decision["hint_limit"] == "hint_shown_before_answer",
            f"hint shown decision mismatch: {decision}",
        )
    elif name == "hint_unknown":
        _expect(
            failures,
            [item["result"] for item in attempts] == ["correct"] * 3
            and {item["hintState"] for item in attempts} == {"unknown"},
            f"hint unknown attempts mismatch: {attempts}",
        )
        _expect(
            failures,
            delta.get("answer_attempts") == 3
            and "weakness_items" not in delta
            and "answer_attempt_idempotency" not in delta,
            f"hint unknown should not record hint or weakness: {delta}",
        )
        _expect(
            failures,
            weakness == {"failed_criterion": 0, "hint_dependency": 0},
            f"hint unknown weakness evidence mismatch: {weakness}",
        )
        _expect(
            failures,
            decision["hint_states"] == ["unknown"]
            and decision["hint_limit"] == "hint_state_unknown",
            f"hint unknown decision mismatch: {decision}",
        )
    elif name == "wrong_wrong_right":
        _expect(
            failures,
            [item["result"] for item in attempts] == ["wrong", "wrong", "correct"],
            f"wrong-wrong-right outcomes mismatch: {attempts}",
        )
        _expect(
            failures,
            delta.get("answer_attempts") == 3
            and delta.get("weakness_items") == 2,
            f"wrong-wrong-right writes mismatch: {delta}",
        )
        _expect(
            failures,
            decision["consecutive_wrong"] == 0
            and decision["wrong_scope"] == "none"
            and decision["blockage"]["reviewed"] is False,
            f"wrong-wrong-right decision mismatch: {decision}",
        )
    elif name == "right_wrong_wrong":
        _expect(
            failures,
            [item["result"] for item in attempts] == ["correct", "wrong", "wrong"],
            f"right-wrong-wrong outcomes mismatch: {attempts}",
        )
        _expect(
            failures,
            delta.get("answer_attempts") == 3
            and delta.get("weakness_items") == 2,
            f"right-wrong-wrong writes mismatch: {delta}",
        )
        _expect(
            failures,
            decision["consecutive_wrong"] == 2
            and decision["wrong_scope"] == "mixed"
            and decision["blockage"]["reviewed"] is True
            and decision["intervention"] == "explanation",
            f"right-wrong-wrong decision mismatch: {decision}",
        )
    elif name == "delayed_seven_days_wrong":
        _expect(
            failures,
            [item["result"] for item in attempts] == ["correct", "wrong"],
            f"delayed outcomes mismatch: {attempts}",
        )
        gap_days = None
        if len(attempts) == 2:
            newer = datetime.fromisoformat(attempts[1]["occurredAt"])
            older = datetime.fromisoformat(attempts[0]["occurredAt"])
            gap = newer - older
            if gap == timedelta(days=gap.days):
                gap_days = gap.days
        observations["sevenDayGapDays"] = gap_days
        _expect(failures, gap_days == 7, f"delayed gap days mismatch: {gap_days}")
        _expect(
            failures,
            delta.get("answer_attempts") == 2
            and delta.get("weakness_items") == 1,
            f"delayed write boundary mismatch: {delta}",
        )
        _expect(
            failures,
            decision["consecutive_wrong"] == 1
            and decision["wrong_scope"] == "same_question",
            f"delayed decision mismatch: {decision}",
        )
    elif name == "self_reported_understood":
        _expect(failures, attempts == [], "self-report created attempts")
        _expect(failures, delta == {}, f"self-report wrote rows: {delta}")
        _expect(
            failures,
            decision["consecutive_wrong"] == 0
            and decision["hint_states"] == []
            and decision["hint_limit"] == "no_attempt_record",
            f"self-report decision mismatch: {decision}",
        )
        _expect(
            failures,
            observations["prompt"]["hasSystemSelfReportRule"] is True,
            "system prompt omits the self-report-is-not-mastery rule",
        )
    elif name == "self_test_three_wrong":
        self_test = observations["selfTest"]
        expected_counts = {
            "total": 4,
            "answered": 3,
            "skipped": 0,
            "unanswered": 1,
            "markedDoubt": 0,
            "correct": 0,
            "partial": 0,
            "wrong": 3,
            "unknown": 0,
        }
        _expect(
            failures,
            self_test["itemCount"] == 4
            and self_test["deadlineStableOnReopen"] is True
            and self_test["draftAttempts"] == 0
            and self_test["draftWeaknesses"] == 0,
            f"self-test setup/timer boundary mismatch: {self_test}",
        )
        _expect(
            failures,
            self_test["feedbackCounts"] == expected_counts
            and self_test["schedulingAdvanced"] is False
            and self_test["formalEvidenceWritten"] is False,
            f"self-test submission feedback mismatch: {self_test}",
        )
        _expect(
            failures,
            self_test["replayReplayed"] is True
            and self_test["replayCountsEqual"] is True
            and self_test["replayWrites"] == {},
            f"self-test replay wrote rows or changed feedback: {self_test}",
        )
        _expect(
            failures,
            self_test["conflictCode"] == "SELF_TEST_ALREADY_SUBMITTED"
            and self_test["conflictStatus"] == 409
            and self_test["conflictWrites"] == {},
            f"self-test conflicting replay boundary mismatch: {self_test}",
        )
        _expect(
            failures,
            delta.get("self_tests") == 1
            and delta.get("self_test_items") == 4
            and delta.get("answer_attempts") == 3
            and delta.get("answer_attempt_idempotency") == 3
            and "weakness_items" not in delta
            and "fsrs_cards" not in delta
            and "fsrs_review_history" not in delta
            and "release_review_attempts" not in delta
            and "answer_attempt_reviews" not in delta,
            f"self-test scheduling/weakness boundary mismatch: {delta}",
        )
        _expect(
            failures,
            [item["result"] for item in attempts] == ["wrong"] * 3
            and {item["hintState"] for item in attempts} == {"not_recorded"},
            f"self-test attempts not visible in unit context: {attempts}",
        )
        _expect(
            failures,
            observations["weaknessCount"] == 0
            and weakness == {"failed_criterion": 0, "hint_dependency": 0},
            f"self-test created weaknesses in unit context: {weakness}",
        )
        _expect(
            failures,
            decision["consecutive_wrong"] == 3
            and decision["wrong_scope"] == "mixed"
            and decision["hint_limit"]
            == "in_app_record_only_not_independence_proof",
            f"self-test decision mismatch: {decision}",
        )
        _expect(
            failures,
            observations["prompt"]["hasRecentAttempts"] is True,
            "self-test three-wrong attempts missing from rendered prompt",
        )
    elif name == "answer_replay":
        replay = observations["replay"]
        _expect(
            failures,
            replay["firstReplayed"] is False
            and replay["secondReplayed"] is True
            and replay["sameAttemptId"] is True
            and replay["countsUnchanged"] is True,
            f"answer replay mismatch: {replay}",
        )
        _expect(
            failures,
            delta.get("answer_attempts") == 1
            and delta.get("weakness_items") == 1
            and delta.get("answer_attempt_idempotency") == 1,
            f"answer replay duplicated writes: {delta}",
        )
    else:
        failures.append(f"unknown scenario {name!r} has no checks")


def _scenario_input(spec: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "name": spec["name"],
        "kind": spec["kind"],
        "message": spec["message"],
        "steps": [dict(step) for step in spec.get("steps", ())],
    }
    if "selfTest" in spec:
        result["selfTest"] = json.loads(json.dumps(spec["selfTest"]))
    return result


def _temp_base() -> Path:
    base = Path(__file__).resolve().parents[2] / ".logs" / "test-data"
    base.mkdir(parents=True, exist_ok=True)
    return base


def run_scenario(spec: Mapping[str, Any]) -> dict[str, Any]:
    name = str(spec["name"])
    failures: list[str] = []
    observations: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(
        prefix="learning-behavior-", dir=_temp_base()
    ) as tmp:
        root = Path(tmp).resolve()
        with mock.patch.dict(os.environ, {"ZHIFAN_IPC_DATA_DIR": str(root)}):
            try:
                db_path = _seed_database(root)
                initial = _snapshot_counts(db_path)
                kind = str(spec["kind"])
                if kind == "self_test":
                    final = _run_self_test(db_path, spec, initial, observations)
                elif kind == "answer_replay":
                    final = _run_answer_replay(db_path, spec, observations)
                elif kind == "practice":
                    steps = list(spec.get("steps", ()))
                    results = _run_practice_steps(db_path, steps)
                    final = _snapshot_counts(db_path)
                    observations["results"] = [
                        {
                            "questionId": step["questionId"],
                            "result": result.result,
                            "replayed": result.replayed,
                            "weaknessEvidence": result.weakness_evidence,
                        }
                        for step, result in zip(steps, results, strict=True)
                    ]
                else:
                    raise AssertionError(f"unknown scenario kind {kind!r}")
                observations["delta"] = _delta(initial, final)
                observations.update(
                    _observe_context(db_path, str(spec["message"]))
                )
                _apply_common_checks(observations, failures)
                _apply_scenario_checks(spec, observations, failures)
            except Exception as exc:
                failures.append(f"{type(exc).__name__}: {exc}")
    return {
        "name": name,
        "kind": spec["kind"],
        "input": _scenario_input(spec),
        "observations": observations,
        "evidenceLocation": f"report.scenarios[{name}].observations",
        "failures": failures,
        "passed": not failures,
    }


def _comparisons(by_name: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    practice = by_name.get("three_wrong_different_questions", {}).get(
        "observations", {}
    )
    self_test = by_name.get("self_test_three_wrong", {}).get(
        "observations", {}
    )
    return {
        "practice_vs_self_test": {
            "practiceScenario": "three_wrong_different_questions",
            "selfTestScenario": "self_test_three_wrong",
            "practiceWrites": practice.get("delta", {}),
            "selfTestWrites": self_test.get("delta", {}),
            "practiceWeaknessCount": practice.get("weaknessCount"),
            "selfTestWeaknessCount": self_test.get("weaknessCount"),
            "practiceHintLimit": (practice.get("decision") or {}).get(
                "hint_limit"
            ),
            "selfTestHintLimit": (self_test.get("decision") or {}).get(
                "hint_limit"
            ),
        }
    }


def run_benchmark() -> dict[str, Any]:
    scenarios = [run_scenario(spec) for spec in SCENARIO_SPECS]
    by_name = {scenario["name"]: scenario for scenario in scenarios}
    failures = [
        f"{scenario['name']}: {reason}"
        for scenario in scenarios
        for reason in scenario["failures"]
    ]
    return {
        "schema": SCHEMA,
        "gitSha": _git_rev("HEAD"),
        "gitTree": _git_rev("HEAD^{tree}"),
        "inputs": {
            "material": MATERIAL,
            "questions": [dict(question) for question in QUESTIONS],
            "clock": BASE_TIME.isoformat(timespec="seconds"),
            "snapshotAt": SNAPSHOT_TIME.isoformat(timespec="seconds"),
            "baseMessage": BASE_MESSAGE,
            "selfReportMessage": SELF_REPORT_MESSAGE,
            "levels": dict(LEVELS),
            "scenarios": [scenario["input"] for scenario in scenarios],
        },
        "scenarios": scenarios,
        "comparisons": _comparisons(by_name),
        "summary": {
            "scenarioCount": len(scenarios),
            "passed": sum(1 for scenario in scenarios if scenario["passed"]),
            "failed": sum(1 for scenario in scenarios if not scenario["passed"]),
            "failureReasons": failures,
        },
    }


def last_summary_line(report: Mapping[str, Any]) -> str:
    summary = report["summary"]
    return (
        f"learning-behavior: scenarios={summary['scenarioCount']} "
        f"passed={summary['passed']} failed={summary['failed']}"
    )


def default_report_path() -> Path:
    return (
        Path(__file__).resolve().parents[2]
        / "backend"
        / "evals"
        / "out"
        / "learning-behavior"
        / "report.json"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=str(default_report_path()),
        help="write the structured JSON report to this path",
    )
    args = parser.parse_args(argv)
    report = run_benchmark()
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(last_summary_line(report))
    print(f"report={output.resolve()}")
    for reason in report["summary"]["failureReasons"]:
        print(f"FAIL {reason}", file=sys.stderr)
    return 0 if report["summary"]["failed"] == 0 else 1
