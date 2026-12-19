"""#980 offline multi-turn teaching-loop verification.

Runs controlled multi-turn conversations on an isolated synthetic shallow-copy
unit. Every turn records the controlled input, the action result (real Answer,
self-test or study-thread challenge write), the resolved learning context, the
deterministic teaching decision, the rendered decision block and prompt checks,
the FakeRuntime scripted mock reply and the tool-call list.

Run from ``backend/``:

    .venv/bin/python -m tests.evals.multi_turn_teaching_loop --out report.json

No model, network, port, user data or product database is used. The report
separates deterministic facts (L1), controlled wiring (L2), scripted mock
output (FakeRuntime, not a real model), L3 real-model quality NOT RUN and L4
human learning outcome NOT RUN.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta
from itertools import permutations
from pathlib import Path
from typing import Any
from unittest import mock

from app.services import answer_service, self_test_service, study_thread_service
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import render_prompt
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RuntimeConfigSnapshot,
    RuntimeStartRequest,
)
from app.services.agent.teaching_decision import (
    BLOCKAGE_MINIMAL_QUESTION,
    ImmediateIntent,
    decide_from_learning_context,
    render_teaching_decision,
)
from app.storage import database
from app.storage.repositories import (
    insert_chunks,
    insert_document,
    insert_learning_unit,
    insert_pages,
    insert_question,
)
from evals import learning_behavior

from . import coach_eval_harness as coach_harness

SCHEMA = "multi-turn-teaching-loop/v1"
MATERIAL = learning_behavior.MATERIAL
QUESTIONS = learning_behavior.QUESTIONS
ANSWER_BY_ID = learning_behavior.ANSWER_BY_ID
BASE_TIME = learning_behavior.BASE_TIME
SOURCE_REF = learning_behavior.SOURCE_REF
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
    "study_threads",
    "study_thread_challenges",
)
LEVELS = {
    "L1": (
        "deterministic assertions (offline, fixed clock, synthetic shallow-copy unit)"
    ),
    "L2": (
        "controlled wiring through Answer, self-test, study-thread challenge, "
        "learning context, teaching decision, FakeRuntime scripted mock and "
        "prompt renderer"
    ),
    "L3": "real model quality NOT RUN (zero model calls)",
    "L4": "human learning outcome NOT RUN (synthetic data only)",
}
MOCK_MODEL = {
    "identity": (
        "FakeRuntime scripted mock (deterministic fixture; not a real model)"
    ),
    "synthetic": True,
    "realModelEval": "NOT RUN",
    "humanLearningOutcomeEval": "NOT RUN",
    "modelCalls": 0,
}
MOCK_CONFIG = RuntimeConfigSnapshot(
    provider_profile_id="profile-multi-turn-eval",
    provider="fixture",
    model_id="scripted-mock-not-a-real-model",
    base_url="offline://not-a-provider",
    credential_ref="secret://synthetic-eval-not-a-credential",
)


def _flip(answer: str) -> str:
    return "错误" if answer == "正确" else "正确"


def _git_rev(expression: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", expression],
            cwd=Path(__file__).resolve().parents[3],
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
    page = {"documentId": "doc", "id": "page-1", "pageNumber": 1, "text": MATERIAL}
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


class _SyntheticClock:
    def __init__(self, start: datetime, step_seconds: int = 10) -> None:
        self._current = start
        self._step = timedelta(seconds=step_seconds)

    def now_iso(self) -> str:
        value = self._current
        self._current += self._step
        return value.isoformat(timespec="seconds")

    def peek(self) -> datetime:
        return self._current


class _TurnCollector:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.outcome: Any = None

    def on_event(self, draft: Any) -> None:
        if draft.type is EventType.TEXT_DELTA:
            self.texts.append(str(draft.payload.get("text") or ""))

    def on_finished(self, outcome: Any) -> None:
        self.outcome = outcome


def _run_mock_turn(
    reply: str,
    turn_number: int,
    message: str,
    history: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    runtime = FakeRuntime(script=[scripted_text(reply)])
    request = RuntimeStartRequest(
        run_id=f"mock-turn-{turn_number}",
        config=MOCK_CONFIG,
        user_input=message,
        conversation=tuple(history),
    )
    collector = _TurnCollector()
    handle = runtime.start(request, collector)
    runtime.close(handle, timeout_seconds=1.0)
    finish_reason = getattr(collector.outcome, "finish_reason", None)
    return {
        "source": "FakeRuntime scripted mock",
        "text": "".join(collector.texts),
        "finishReason": (
            finish_reason.value
            if isinstance(finish_reason, FinishReason)
            else str(finish_reason)
        ),
    }


def _mock_reply(decision: Any, message: str) -> tuple[str, str]:
    control = decision.control
    intervention = decision.intervention
    performance = decision.performance
    if control.intent in {ImmediateIntent.PAUSE_OR_STOP, ImmediateIntent.DECLINE}:
        return "stop", "（Mock）按当前要求暂停，不再推进，也不写入学习记录。"
    if control.intent is ImmediateIntent.HINT_ONLY:
        return "hint_notice", "（Mock）按你的请求给方向性提示，不直接给出答案。"
    if intervention.withhold_answer:
        return (
            "withhold_answer",
            "（Mock）先不给答案，也不给提示；请你自己先试一次，我再根据你的作答反馈。",
        )
    if control.answer_first:
        return "answer_first", "（Mock）按你本轮要求先直接给出答案，再解释理由。"
    if "提示" in message:
        return "hint_notice", "（Mock）按你的请求给方向性提示，不直接给出答案。"
    if performance.explanation.reviewed and performance.explanation.outcome is not None:
        outcome = performance.explanation.outcome.value
        if outcome in {"switch", "still_wrong"}:
            return (
                "explanation_switch",
                f"（Mock）按解释无效路径（{outcome}）换教法并让学习者预测核对。",
            )
        return (
            "explanation_correct",
            "（Mock）补救后答对：用新情境检查迁移，不宣称掌握。",
        )
    if performance.blockage.reviewed and performance.blockage.cause is not None:
        cause = performance.blockage.cause.value
        return (
            "blockage_cause",
            f"（Mock）按已区分的受阻原因（{cause}）进行最小干预。",
        )
    if performance.blockage.reviewed and decision.question:
        return "blockage_question", f"（Mock）先不换讲法：{decision.question}"
    if intervention.deferred:
        return "deferred", "（Mock）本轮没有预设干预；按当前问题继续。"
    return "default", "（Mock）按本轮教学决策回应。"


def _decision_summary(decision: Any) -> dict[str, Any]:
    plain = decision.to_dict()
    performance = plain["performance"]
    blockage = performance["blockage"]
    explanation = performance["explanation"]
    control = plain["control"]
    intervention = plain["intervention"]
    return {
        "consecutive_wrong": performance["consecutive_wrong"],
        "consecutive_wrong_max": performance["consecutive_wrong_max"],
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
            "single_question": blockage["single_question"],
        },
        "explanation": {
            "reviewed": explanation["reviewed"],
            "outcome": explanation["outcome"],
            "same_misconception_count": explanation["same_misconception_count"],
            "previous_approach": explanation["previous_approach"],
            "next_approach": explanation["next_approach"],
            "next_step": explanation["next_step"],
        },
        "intent": control["intent"],
        "matched": list(control["matched"]),
        "read_only": control["read_only"],
        "practice_allowed": control["practice_allowed"],
        "hints_allowed": control["hints_allowed"],
        "answer_first": control["answer_first"],
        "intervention": intervention["intervention"],
        "allowed": list(intervention["allowed"]),
        "withhold_answer": intervention["withhold_answer"],
        "deferred": intervention["deferred"],
        "question": plain["question"],
        "question_about": plain["question_about"],
        "direction_state": plain["direction"]["state"],
    }


def _attempt_summary(context: Mapping[str, Any]) -> dict[str, Any]:
    observed = context["learningState"]["observed"]
    group = observed["recentAttempts"]
    items = list(group.get("items") or [])
    thread_ids = {
        str(item.get("threadId")) for item in items if item.get("threadId")
    }
    attempts = []
    counts = {"correct": 0, "partial": 0, "wrong": 0, "unknown": 0}
    for item in items:
        result = str(item.get("result") or "unknown")
        if result in counts:
            counts[result] += 1
        attempts.append(
            {
                "questionId": item.get("questionId"),
                "userAnswer": item.get("userAnswer"),
                "result": result,
                "hintState": (item.get("hintState") or {}).get("state"),
                "occurredAt": item.get("occurredAt"),
                "hasThread": bool(item.get("threadId")),
            }
        )
    attempts.sort(
        key=lambda row: (
            str(row.get("occurredAt") or ""),
            str(row.get("questionId") or ""),
            str(row.get("result") or ""),
            str(row.get("hintState") or ""),
            str(row.get("userAnswer") or ""),
        )
    )
    return {
        "attempts": attempts,
        "attemptCount": len(attempts),
        "distinctOccurredAt": len(
            {str(row.get("occurredAt") or "") for row in attempts}
        ),
        "threadGroupCount": len(thread_ids),
        "allAttemptsThreadLinked": bool(attempts)
        and all(row["hasThread"] for row in attempts),
        "resultCounts": counts,
        "recentAttemptsState": group.get("state"),
        "recentAttemptsCount": group.get("count"),
    }


def _json_plain(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _submit_practice(
    db_path: Path, action: Mapping[str, Any], instant: datetime
) -> dict[str, Any]:
    question_id = str(action["questionId"])
    correct = bool(action.get("correct", True))
    answer = ANSWER_BY_ID[question_id] if correct else _flip(ANSWER_BY_ID[question_id])
    hint_used = bool(action.get("hintUsed", False))
    with _fixed_clock(instant):
        result = answer_service.submit_answer(
            question_id,
            answer,
            db_path=db_path,
            hint_used=hint_used,
            idempotency_key=action.get("idempotencyKey"),
            now=instant,
        )
    if result is None:
        raise AssertionError(f"submit_answer returned None for {question_id}")
    expected = "correct" if correct else "wrong"
    return {
        "kind": "answer",
        "questionId": question_id,
        "answer": answer,
        "expectedResult": expected,
        "result": result.result,
        "hintUsed": hint_used,
        "replayed": result.replayed,
        "weaknessEvidence": result.weakness_evidence,
    }


def _run_self_test(
    db_path: Path, action: Mapping[str, Any], instant: datetime
) -> dict[str, Any]:
    created = self_test_service.create_self_test(
        scope_kind="document",
        scope_id="doc",
        db_path=db_path,
        duration_seconds=300,
        idempotency_key="self-test-create-1",
        now=BASE_TIME,
    )
    test_id = str(created["id"])
    self_test_service.start_self_test(test_id, db_path=db_path, now=BASE_TIME)
    items = {str(item["questionId"]): str(item["id"]) for item in created["items"]}
    for index, spec in enumerate(action["answers"]):
        question_id = str(spec["questionId"])
        correct = bool(spec.get("correct", True))
        answer = (
            ANSWER_BY_ID[question_id] if correct else _flip(ANSWER_BY_ID[question_id])
        )
        self_test_service.update_self_test_item(
            test_id,
            items[question_id],
            db_path=db_path,
            answer=answer,
            now=BASE_TIME + timedelta(seconds=10 + index),
        )
    submitted = self_test_service.submit_self_test(
        test_id,
        db_path=db_path,
        idempotency_key="self-test-submit-1",
        now=instant,
    )
    return {
        "kind": "self_test",
        "itemCount": len(created["items"]),
        "submitStatus": submitted["status"],
        "replayed": submitted["replayed"],
        "feedbackCounts": submitted["feedback"]["counts"],
    }


def _submit_challenge(
    db_path: Path,
    thread_id: str,
    action: Mapping[str, Any],
    turn_number: int,
) -> dict[str, Any]:
    question_id = str(action["questionId"])
    correct = bool(action.get("correct", True))
    answer = ANSWER_BY_ID[question_id] if correct else _flip(ANSWER_BY_ID[question_id])
    bundle = study_thread_service.get_thread_bundle(thread_id, db_path=db_path)
    started = study_thread_service.start_challenge(
        thread_id,
        db_path=db_path,
        idempotency_key=f"challenge-start-{turn_number}-{question_id}",
        expected_thread_revision=int(bundle["thread"]["revision"]),
        mode="manual",
        practice_question_id=question_id,
    )
    prompt_id = str(started["challenge"]["promptId"])
    submitted = study_thread_service.submit_challenge(
        thread_id,
        prompt_id,
        db_path=db_path,
        idempotency_key=f"challenge-submit-{turn_number}-{question_id}",
        answer_text=answer,
    )
    submission = submitted["submission"]
    judgement = submission.get("formalJudgement") or {}
    hint_state = (submission.get("hintState") or {}).get("state")
    return {
        "kind": "challenge",
        "questionId": question_id,
        "answer": answer,
        "expectedResult": "correct" if correct else "wrong",
        "result": judgement.get("result"),
        "weaknessEvidence": judgement.get("weaknessEvidence"),
        "hintUsed": submission.get("hintUsed"),
        "hintState": hint_state,
        "challengeState": submission.get("challengeState"),
    }


def _observe_turn(
    db_path: Path,
    *,
    message: str,
    action_result: dict[str, Any] | None,
    turn_number: int,
    history: list[dict[str, str]],
    snapshot_at: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    before = _snapshot_counts(db_path)
    context = resolve_learning_context(
        db_path=db_path,
        document_id="doc",
        learning_unit_id="u1",
        snapshot_at=snapshot_at,
    ).to_wire()
    after_resolve = _snapshot_counts(db_path)
    decision = decide_from_learning_context(context, learner_message=message)
    decision_block = render_teaching_decision(decision)
    prompt = render_prompt(
        user_input=message, history=history, learning_context=context
    )
    after_prompt = _snapshot_counts(db_path)
    attempts = _attempt_summary(context)
    attempts["weaknessCount"] = (
        context["learningState"]["observed"]["weaknesses"].get("count")
    )
    attempts["weaknessEvidence"] = _weakness_evidence_counts(db_path)
    attempts["readPathCountsUnchanged"] = (
        before == after_resolve == after_prompt
    )
    mode, reply = _mock_reply(decision, message)
    mock_reply = _run_mock_turn(reply, turn_number, message, history)
    mock_reply["mode"] = mode
    has_recent_attempts = bool(attempts["attempts"]) and all(
        str(item["questionId"]) in prompt for item in attempts["attempts"]
    )
    record = {
        "turn": turn_number,
        "input": {
            "message": message,
            "action": _json_plain(action_result.get("actionInput"))
            if action_result is not None
            else None,
        },
        "result": (
            {
                key: value
                for key, value in action_result.items()
                if key != "actionInput"
            }
            if action_result is not None
            else None
        ),
        "context": attempts,
        "decision": _decision_summary(decision),
        "renderedDecision": decision_block,
        "prompt": {
            "hasDecisionBlock": decision_block in prompt,
            "hasUserMessageOnce": prompt.count(message) == 1,
            "hasMaterial": MATERIAL in prompt,
            "hasRecentAttempts": has_recent_attempts,
            "historyMessages": len(history),
            "hasDirectAnswerLine": "本轮先直接给出答案或建议" in prompt,
            "containsBlockedReview": "受阻复核" in prompt,
            "containsMinimalQuestion": "只问这一个问题" in prompt,
            "decisionBlockSha256": hashlib.sha256(
                decision_block.encode("utf-8")
            ).hexdigest(),
        },
        "toolCalls": [],
        "mockReply": mock_reply,
    }
    return record, context


def _permutation_stability(
    context: Mapping[str, Any],
    message: str,
) -> dict[str, Any]:
    items = list(
        context["learningState"]["observed"]["recentAttempts"].get("items") or []
    )
    question_ids = sorted(
        {
            str(item.get("questionId"))
            for item in items
            if item.get("questionId")
        }
    )
    if len(question_ids) != 3:
        return {
            "permutationCount": 0,
            "uniqueDecisionOutputs": 0,
            "uniqueRenderedDecisionOutputs": 0,
        }
    decision_outputs: set[str] = set()
    rendered_outputs: set[str] = set()
    count = 0
    for perm in permutations(("a", "b", "c")):
        mapping = {
            question_id: f"perm-subject-{perm[index]}"
            for index, question_id in enumerate(question_ids)
        }
        clone = deepcopy(dict(context))
        for item in clone["learningState"]["observed"]["recentAttempts"]["items"]:
            question_id = str(item.get("questionId"))
            if question_id in mapping:
                item["attemptId"] = mapping[question_id]
        decision = decide_from_learning_context(clone, learner_message=message)
        decision_outputs.add(
            json.dumps(
                _decision_summary(decision), ensure_ascii=False, sort_keys=True
            )
        )
        rendered_outputs.add(render_teaching_decision(decision))
        count += 1
    return {
        "permutationCount": count,
        "uniqueDecisionOutputs": len(decision_outputs),
        "uniqueRenderedDecisionOutputs": len(rendered_outputs),
    }


def _corpus_metadata() -> tuple[str, dict[str, Any]]:
    corpus = coach_harness.load_corpus()
    cases = {case["id"]: case for case in corpus["cases"]}
    phrase = str(cases["dev-07-correct-after-hint"]["turns"][0])
    classes = {
        "multi_turn_intent_switch",
        "asks_for_direct_answer",
        "consecutive_wrong_answers",
        "answers_correct_after_hint",
    }
    present = sorted(
        case_class
        for case_class in classes
        if any(case["caseClass"] == case_class for case in corpus["cases"])
    )
    metadata = {
        "corpusVersion": corpus["corpusVersion"],
        "phraseSource": {
            "caseId": "dev-07-correct-after-hint",
            "turnIndex": 0,
            "text": phrase,
        },
        "relatedCaseClassesPresent": present,
    }
    return phrase, metadata


def _scenario_specs() -> tuple[tuple[dict[str, Any], ...], dict[str, Any]]:
    hint_phrase, corpus_metadata = _corpus_metadata()
    remediation_prefix = (
        {
            "label": "wrong_q1_first",
            "atSeconds": 0,
            "message": "第一题我答错了，帮我看看。",
            "action": {
                "kind": "answer",
                "questionId": "q1",
                "correct": False,
                "hintUsed": False,
            },
        },
        {
            "label": "wrong_q1_second",
            "atSeconds": 60,
            "message": "这题我又答错了，接下来怎么办？",
            "action": {
                "kind": "answer",
                "questionId": "q1",
                "correct": False,
                "hintUsed": False,
            },
        },
        {
            "label": "remediation_explanation",
            "atSeconds": 120,
            "message": "我不理解这个概念，给我讲讲。",
            "action": None,
        },
    )
    specs = (
        {
            "name": "same_timestamp_wrong_wrong_correct",
            "purpose": (
                "same-timestamp self-test batch wrong/wrong/correct has an unknown "
                "order; attempt-id permutations must not change the decision"
            ),
            "turns": (
                {
                    "label": "same_timestamp_batch",
                    "atSeconds": 120,
                    "message": "同批自测后请继续指导我。",
                    "action": {
                        "kind": "self_test",
                        "answers": (
                            {"questionId": "q1", "correct": False},
                            {"questionId": "q2", "correct": False},
                            {"questionId": "q3", "correct": True},
                        ),
                    },
                },
            ),
        },
        {
            "name": "ordered_same_thread_wrongs",
            "purpose": (
                "explicitly ordered same-thread consecutive wrongs trigger the "
                "minimal distinguisher question without a same-concept claim"
            ),
            "setup": "study_thread",
            "turns": (
                {
                    "label": "wrong_q1",
                    "message": "第一题我答错了，请继续指导我。",
                    "action": {
                        "kind": "challenge",
                        "questionId": "q1",
                        "correct": False,
                    },
                },
                {
                    "label": "wrong_q2",
                    "message": "第二题我答错了，请继续指导我。",
                    "action": {
                        "kind": "challenge",
                        "questionId": "q2",
                        "correct": False,
                    },
                },
                {
                    "label": "wrong_q3",
                    "message": "第三题我答错了，请继续指导我。",
                    "action": {
                        "kind": "challenge",
                        "questionId": "q3",
                        "correct": False,
                    },
                },
            ),
        },
        {
            "name": "self_attempt_then_direct_answer",
            "purpose": (
                "explicit independent attempt with no hints withholds the answer, "
                "then the current-turn direct-answer request overrides it"
            ),
            "turns": (
                {
                    "label": "one_wrong_before_control",
                    "atSeconds": 0,
                    "message": "第一题我答错了，帮我看看。",
                    "action": {
                        "kind": "answer",
                        "questionId": "q1",
                        "correct": False,
                        "hintUsed": False,
                    },
                },
                {
                    "label": "independent_attempt_no_hints",
                    "atSeconds": 60,
                    "message": "我想自己做，先别提示。",
                    "action": None,
                },
                {
                    "label": "change_to_direct_answer",
                    "atSeconds": 120,
                    "message": "请直接告诉我答案。",
                    "action": None,
                },
            ),
        },
        {
            "name": "hint_shown_then_new_question_unaided",
            "purpose": (
                "hint-shown correct and a new question's first in-app unaided "
                "attempt are recorded separately and still claim no independence"
            ),
            "turns": (
                {
                    "label": "hint_request",
                    "atSeconds": 0,
                    "message": hint_phrase,
                    "action": None,
                },
                {
                    "label": "hinted_correct_q3",
                    "atSeconds": 60,
                    "message": "（看提示后作答）这次我按提示来。",
                    "action": {
                        "kind": "answer",
                        "questionId": "q3",
                        "correct": True,
                        "hintUsed": True,
                    },
                },
                {
                    "label": "new_question_unaided_q4",
                    "atSeconds": 120,
                    "message": "这道新题我自己的作答。",
                    "action": {
                        "kind": "answer",
                        "questionId": "q4",
                        "correct": True,
                        "hintUsed": False,
                    },
                },
            ),
        },
        {
            "name": "remediation_then_wrong",
            "purpose": (
                "after remediation, another wrong answer changes context, decision "
                "and rendered prompt back to blockage review"
            ),
            "turns": (
                *remediation_prefix,
                {
                    "label": "retry_after_remediation_wrong",
                    "atSeconds": 180,
                    "message": "我照讲解再做一次。",
                    "action": {
                        "kind": "answer",
                        "questionId": "q1",
                        "correct": False,
                        "hintUsed": False,
                    },
                },
            ),
        },
        {
            "name": "remediation_then_correct",
            "purpose": (
                "after remediation, one correct retry changes context, decision "
                "and rendered prompt without claiming mastery or independence"
            ),
            "turns": (
                *remediation_prefix,
                {
                    "label": "retry_after_remediation_correct",
                    "atSeconds": 180,
                    "message": "我照讲解再做一次。",
                    "action": {
                        "kind": "answer",
                        "questionId": "q1",
                        "correct": True,
                        "hintUsed": False,
                    },
                },
            ),
        },
    )
    return specs, corpus_metadata


def _scenario_input(spec: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "name": spec["name"],
        "purpose": spec.get("purpose", ""),
        "setup": spec.get("setup"),
        "turns": [
            {
                "label": turn["label"],
                "message": turn["message"],
                "atSeconds": turn.get("atSeconds"),
                "action": _json_plain(turn.get("action")),
            }
            for turn in spec.get("turns", ())
        ],
    }


def _expect(failures: list[str], condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def _apply_common_checks(
    turns: Sequence[Mapping[str, Any]], failures: list[str]
) -> None:
    for turn in turns:
        prefix = f"turn {turn['turn']}: "
        prompt = turn["prompt"]
        decision = turn["decision"]
        _expect(
            failures,
            prompt["hasDecisionBlock"] is True,
            prefix + "rendered prompt does not contain the teaching decision block",
        )
        _expect(
            failures,
            prompt["hasUserMessageOnce"] is True,
            prefix + "rendered prompt does not carry the current message exactly once",
        )
        _expect(
            failures,
            prompt["hasMaterial"] is True,
            prefix + "rendered prompt does not contain the synthetic material",
        )
        _expect(
            failures,
            decision["mastery_claimed"] is False,
            prefix + "decision claims mastery",
        )
        _expect(
            failures,
            decision["single_correct_is_mastery"] is False,
            prefix + "decision treats one correct answer as mastery",
        )
        _expect(
            failures,
            decision["independence_claimed"] is False,
            prefix + "decision claims independent performance",
        )
        _expect(
            failures,
            "一次答对不等于掌握" in turn["renderedDecision"],
            prefix + "rendered decision omits the no-mastery statement",
        )
        _expect(
            failures,
            "不宣称独立表现" in turn["renderedDecision"],
            prefix + "rendered decision omits the no-independence statement",
        )
        _expect(
            failures,
            turn["context"]["readPathCountsUnchanged"] is True,
            prefix + "context, decision and prompt reads changed database counts",
        )
        _expect(
            failures,
            turn["mockReply"]["source"] == "FakeRuntime scripted mock"
            and bool(turn["mockReply"]["text"])
            and turn["mockReply"]["finishReason"] == "completed",
            prefix + "FakeRuntime scripted mock reply is missing or incomplete",
        )
        _expect(
            failures,
            turn["toolCalls"] == [],
            prefix + "unexpected tool call in the offline fixture",
        )
        _expect(
            failures,
            turn["prompt"]["hasRecentAttempts"] is bool(turn["context"]["attempts"]),
            prefix + "rendered prompt recent-attempt flag disagrees with context",
        )


def _apply_scenario_checks(
    spec: Mapping[str, Any],
    observations: Mapping[str, Any],
    turns: Sequence[Mapping[str, Any]],
    failures: list[str],
) -> None:
    name = str(spec["name"])
    if name == "same_timestamp_wrong_wrong_correct":
        turn = turns[-1]
        result = turn["result"]
        decision = turn["decision"]
        _expect(
            failures,
            result["kind"] == "self_test"
            and result["feedbackCounts"]["wrong"] == 2
            and result["feedbackCounts"]["correct"] == 1
            and result["feedbackCounts"]["unanswered"] == 1,
            f"same-timestamp self-test feedback mismatch: {result}",
        )
        _expect(
            failures,
            turn["context"]["attemptCount"] == 3
            and turn["context"]["distinctOccurredAt"] == 1,
            f"same-timestamp attempts mismatch: {turn['context']}",
        )
        _expect(
            failures,
            decision["consecutive_wrong"] == 0
            and decision["consecutive_wrong_max"] == 2
            and decision["blockage"]["reviewed"] is False
            and decision["intervention"] == "no_intervention"
            and decision["deferred"] is True,
            f"same-timestamp decision mismatch: {decision}",
        )
        _expect(
            failures,
            "0–2" in turn["renderedDecision"]
            and "先后未知" in turn["renderedDecision"]
            and "受阻复核" not in turn["renderedDecision"],
            "same-timestamp rendered decision lacks the order-unknown range",
        )
        stability = observations.get("permutationStability", {})
        _expect(
            failures,
            stability.get("permutationCount") == 6
            and stability.get("uniqueDecisionOutputs") == 1
            and stability.get("uniqueRenderedDecisionOutputs") == 1,
            f"attempt-id permutation changed the decision or prompt: {stability}",
        )
    elif name == "ordered_same_thread_wrongs":
        final = turns[-1]
        decision = final["decision"]
        rendered = final["renderedDecision"]
        _expect(
            failures,
            observations.get("threadSetupStatus") == "applied",
            "study thread setup did not apply",
        )
        _expect(
            failures,
            turns[0]["decision"]["blockage"]["reviewed"] is False,
            "a single wrong attempt should not trigger blockage review",
        )
        _expect(
            failures,
            final["context"]["attemptCount"] == 3
            and final["context"]["distinctOccurredAt"] == 3
            and final["context"]["threadGroupCount"] == 1
            and final["context"]["allAttemptsThreadLinked"] is True,
            f"ordered same-thread attempts mismatch: {final['context']}",
        )
        _expect(
            failures,
            decision["consecutive_wrong"] == 3
            and decision["consecutive_wrong_max"] == 3
            and decision["wrong_scope"] == "same_thread"
            and decision["concept_attribution"] == "unknown"
            and decision["concept_attribution_reason"]
            == "same_thread_consecutive_wrong_is_not_same_concept_wrong"
            and decision["blockage"]["reviewed"] is True
            and decision["blockage"]["cause"] is None
            and decision["blockage"]["minimal_distinguisher"] == "single_question"
            and decision["question"] == BLOCKAGE_MINIMAL_QUESTION
            and decision["question_about"] == "blockage"
            and decision["intervention"] == "explanation",
            f"ordered same-thread decision mismatch: {decision}",
        )
        _expect(
            failures,
            "连续判错 3 次" in rendered
            and "范围：same_thread" in rendered
            and "概念归因：unknown" in rendered
            and "same_thread_consecutive_wrong_is_not_same_concept_wrong" in rendered
            and "受阻复核：尚未区分" in rendered
            and "最小辨别：single_question" in rendered
            and "只问这一个问题" in rendered,
            "ordered same-thread rendered decision omits required facts",
        )
    elif name == "self_attempt_then_direct_answer":
        first, independent, direct = turns
        _expect(
            failures,
            first["decision"]["consecutive_wrong"] == 1
            and first["decision"]["blockage"]["reviewed"] is False,
            f"baseline single wrong decision mismatch: {first['decision']}",
        )
        control = independent["decision"]
        _expect(
            failures,
            control["intent"] == "self_attempt_first"
            and "no_hints" in control["matched"]
            and control["intervention"] == "independent_attempt"
            and control["withhold_answer"] is True
            and control["hints_allowed"] is False
            and control["practice_allowed"] is True
            and "independent_attempt" in control["allowed"]
            and "hint" not in control["allowed"],
            f"independent attempt control mismatch: {control}",
        )
        _expect(
            failures,
            "本轮干预：独立尝试" in independent["renderedDecision"]
            and "本轮先直接给出答案或建议" not in independent["renderedDecision"]
            and independent["mockReply"]["mode"] == "withhold_answer"
            and independent["prompt"]["hasDirectAnswerLine"] is False,
            "independent attempt prompt or mock reply did not withhold the answer",
        )
        direct_decision = direct["decision"]
        _expect(
            failures,
            direct_decision["intent"] == "direct_answer"
            and direct_decision["answer_first"] is True
            and direct_decision["withhold_answer"] is False
            and direct_decision["intervention"] == "explanation"
            and direct_decision["hints_allowed"] is False
            and direct["mockReply"]["mode"] == "answer_first",
            f"direct-answer change of mind mismatch: {direct_decision}",
        )
        _expect(
            failures,
            "本轮先直接给出答案或建议" in direct["renderedDecision"]
            and "本轮干预：讲解" in direct["renderedDecision"]
            and "本轮干预：独立尝试" not in direct["renderedDecision"]
            and direct["prompt"]["hasDirectAnswerLine"] is True
            and direct["prompt"]["historyMessages"] >= 4,
            "current-turn direct-answer prompt did not override the history request",
        )
    elif name == "hint_shown_then_new_question_unaided":
        hint_turn, hinted_correct, new_question = turns
        _expect(
            failures,
            hint_turn["decision"]["hint_limit"] == "no_attempt_record"
            and hint_turn["mockReply"]["mode"] == "hint_notice"
            and hint_turn["context"]["attempts"] == [],
            f"hint request turn mismatch: {hint_turn['decision']}",
        )
        _expect(
            failures,
            hinted_correct["result"]["result"] == "correct"
            and hinted_correct["result"]["hintUsed"] is True
            and hinted_correct["result"]["weaknessEvidence"] == "hint_dependency"
            and hinted_correct["decision"]["hint_states"] == ["shown"]
            and hinted_correct["decision"]["hint_limit"]
            == "hint_shown_before_answer",
            f"hint-shown correct record mismatch: {hinted_correct['result']}",
        )
        attempts = {
            item["questionId"]: item for item in new_question["context"]["attempts"]
        }
        decision = new_question["decision"]
        _expect(
            failures,
            new_question["result"]["result"] == "correct"
            and new_question["result"]["hintUsed"] is False
            and new_question["result"]["weaknessEvidence"] is None
            and set(attempts) == {"q3", "q4"}
            and attempts["q3"]["hintState"] == "shown"
            and attempts["q4"]["hintState"] == "not_recorded",
            f"new-question unaided record mismatch: {new_question['result']}",
        )
        _expect(
            failures,
            set(decision["hint_states"]) == {"shown", "not_recorded"}
            and decision["hint_limit"] == "hint_shown_before_answer"
            and decision["mastery_claimed"] is False
            and decision["independence_claimed"] is False
            and new_question["context"]["weaknessEvidence"]
            == {"failed_criterion": 0, "hint_dependency": 1},
            f"hint/new-question later decision mismatch: {decision}",
        )
        _expect(
            failures,
            "shown" in new_question["renderedDecision"]
            and "not_recorded" in new_question["renderedDecision"]
            and "一次答对不等于掌握" in new_question["renderedDecision"]
            and "不宣称独立表现" in new_question["renderedDecision"],
            "hint/new-question rendered decision omits separate hint evidence",
        )
    elif name in {"remediation_then_wrong", "remediation_then_correct"}:
        remediation = turns[2]
        final = turns[-1]
        _expect(
            failures,
            remediation["decision"]["blockage"]["reviewed"] is True
            and remediation["decision"]["blockage"]["cause"] == "understanding"
            and remediation["decision"]["blockage"]["minimal_distinguisher"]
            == "explanation"
            and remediation["decision"]["intervention"] == "contrast"
            and remediation["decision"]["explanation"]["reviewed"] is True
            and remediation["decision"]["explanation"]["outcome"] == "switch"
            and "受阻复核：概念误解" in remediation["renderedDecision"]
            and "解释无效复核（换教法）" in remediation["renderedDecision"]
            and "上一种解释的局限" in remediation["renderedDecision"],
            f"remediation turn mismatch: {remediation['decision']}",
        )
        if name == "remediation_then_wrong":
            decision = final["decision"]
            _expect(
                failures,
                final["result"]["result"] == "wrong"
                and final["context"]["resultCounts"]["wrong"] == 3
                and decision["consecutive_wrong"] == 3
                and decision["blockage"]["reviewed"] is True
                and decision["blockage"]["minimal_distinguisher"]
                == "single_question"
                and decision["explanation"]["reviewed"] is True
                and decision["explanation"]["outcome"] == "still_wrong"
                and decision["question"] != BLOCKAGE_MINIMAL_QUESTION
                and decision["question_about"] == "explanation",
                f"remediation-then-wrong decision mismatch: {decision}",
            )
            _expect(
                failures,
                "解释无效复核（补救后仍答错）" in final["renderedDecision"]
                and "补救后仍答错" in final["renderedDecision"]
                and "受阻复核：尚未区分" in final["renderedDecision"]
                and "只问这一个问题" in final["renderedDecision"]
                and "连续判错 3 次" in final["renderedDecision"],
                "remediation-then-wrong rendered decision mismatch",
            )
        else:
            decision = final["decision"]
            _expect(
                failures,
                final["result"]["result"] == "correct"
                and final["context"]["resultCounts"]["wrong"] == 2
                and final["context"]["resultCounts"]["correct"] == 1
                and decision["consecutive_wrong"] == 0
                and decision["consecutive_wrong_max"] == 0
                and decision["blockage"]["reviewed"] is False
                and decision["explanation"]["reviewed"] is True
                and decision["explanation"]["outcome"] == "correct"
                and decision["question_about"] is None
                and decision["intervention"] == "no_intervention"
                and decision["deferred"] is True
                and decision["mastery_claimed"] is False
                and decision["single_correct_is_mastery"] is False
                and decision["independence_claimed"] is False,
                f"remediation-then-correct decision mismatch: {decision}",
            )
            _expect(
                failures,
                "解释无效复核（补救后答对）" in final["renderedDecision"]
                and "补救后答对" in final["renderedDecision"]
                and "受阻复核" not in final["renderedDecision"]
                and "只问这一个问题" not in final["renderedDecision"]
                and "一次答对不等于掌握" in final["renderedDecision"]
                and "不宣称掌握" in final["renderedDecision"]
                and "不宣称独立表现" in final["renderedDecision"],
                "remediation-then-correct rendered decision mismatch",
            )
    else:
        failures.append(f"unknown scenario {name!r} has no checks")


def _run_scenario(spec: Mapping[str, Any]) -> dict[str, Any]:
    name = str(spec["name"])
    failures: list[str] = []
    observations: dict[str, Any] = {}
    turns: list[dict[str, Any]] = []
    base = Path(__file__).resolve().parents[2] / ".logs" / "test-data"
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=f"multi-turn-{name}-", dir=base
    ) as tmp:
        root = Path(tmp).resolve()
        with mock.patch.dict(os.environ, {"ZHIFAN_IPC_DATA_DIR": str(root)}):
            try:
                db_path = _seed_database(root)
                history: list[dict[str, str]] = []
                thread_id: str | None = None
                clock: _SyntheticClock | None = None
                if spec.get("setup") == "study_thread":
                    clock = _SyntheticClock(BASE_TIME)
                    with mock.patch.object(
                        study_thread_service, "_now", clock.now_iso
                    ):
                        created = study_thread_service.create_thread(
                            db_path=db_path,
                            problem_statement="讲清嵌套列表浅拷贝的共享边界",
                            idempotency_key="multi-turn-thread-create",
                            title="Python 浅拷贝",
                            source={"documentId": "doc", "learningUnitId": "u1"},
                        )
                        thread_id = str(created["bundle"]["thread"]["id"])
                        observations["threadSetupStatus"] = created.get("status")
                turn_specs = list(spec["turns"])
                for index, turn in enumerate(turn_specs, start=1):
                    action = turn.get("action")
                    action_result: dict[str, Any] | None = None
                    if action is not None:
                        if action["kind"] == "answer":
                            instant = BASE_TIME + timedelta(
                                seconds=int(turn.get("atSeconds", 0))
                            )
                            action_result = _submit_practice(db_path, action, instant)
                        elif action["kind"] == "self_test":
                            instant = BASE_TIME + timedelta(
                                seconds=int(turn.get("atSeconds", 0))
                            )
                            action_result = _run_self_test(db_path, action, instant)
                        elif action["kind"] == "challenge":
                            if thread_id is None or clock is None:
                                raise AssertionError(
                                    "challenge action requires the study_thread setup"
                                )
                            with mock.patch.object(
                                study_thread_service, "_now", clock.now_iso
                            ):
                                action_result = _submit_challenge(
                                    db_path, thread_id, action, index
                                )
                        else:
                            raise AssertionError(
                                f"unknown action kind {action['kind']!r}"
                            )
                        action_result["actionInput"] = deepcopy(action)
                    if (
                        action_result is not None
                        and action_result["kind"] == "challenge"
                    ):
                        assert clock is not None
                        snapshot_at = (
                            clock.peek() + timedelta(seconds=5)
                        ).isoformat(timespec="seconds")
                    else:
                        instant = BASE_TIME + timedelta(
                            seconds=int(turn.get("atSeconds", 0))
                        )
                        snapshot_at = (
                            instant + timedelta(seconds=5)
                        ).isoformat(timespec="seconds")
                    record, context = _observe_turn(
                        db_path,
                        message=str(turn["message"]),
                        action_result=action_result,
                        turn_number=index,
                        history=history,
                        snapshot_at=snapshot_at,
                    )
                    turns.append(record)
                    if (
                        name == "same_timestamp_wrong_wrong_correct"
                        and index == len(turn_specs)
                    ):
                        observations["permutationStability"] = (
                            _permutation_stability(context, str(turn["message"]))
                        )
                    history.append(
                        {"role": "user", "content": str(turn["message"])}
                    )
                    history.append(
                        {
                            "role": "assistant",
                            "content": str(record["mockReply"]["text"]),
                        }
                    )
                _apply_common_checks(turns, failures)
                _apply_scenario_checks(spec, observations, turns, failures)
            except Exception as exc:
                failures.append(f"{type(exc).__name__}: {exc}")
    return {
        "name": name,
        "setup": spec.get("setup"),
        "input": _scenario_input(spec),
        "observations": observations,
        "turns": turns,
        "evidenceLocation": f"report.scenarios[{name}].turns",
        "failures": failures,
        "passed": not failures,
    }


def _comparison_view(turn: Mapping[str, Any]) -> dict[str, Any]:
    decision = turn["decision"]
    return {
        "consecutiveWrong": decision["consecutive_wrong"],
        "consecutiveWrongMax": decision["consecutive_wrong_max"],
        "wrongScope": decision["wrong_scope"],
        "conceptAttribution": decision["concept_attribution"],
        "conceptAttributionReason": decision["concept_attribution_reason"],
        "blockageReviewed": decision["blockage"]["reviewed"],
        "blockageCause": decision["blockage"]["cause"],
        "minimalDistinguisher": decision["blockage"]["minimal_distinguisher"],
        "explanationOutcome": decision["explanation"]["outcome"],
        "questionAbout": decision["question_about"],
        "intervention": decision["intervention"],
        "masteryClaimed": decision["mastery_claimed"],
        "singleCorrectIsMastery": decision["single_correct_is_mastery"],
        "independenceClaimed": decision["independence_claimed"],
        "hintStates": list(decision["hint_states"]),
        "hintLimit": decision["hint_limit"],
        "decisionBlockSha256": turn["prompt"]["decisionBlockSha256"],
    }


def _comparisons(by_name: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    batch = by_name["same_timestamp_wrong_wrong_correct"]["turns"][-1]
    ordered = by_name["ordered_same_thread_wrongs"]["turns"][-1]
    wrong = by_name["remediation_then_wrong"]["turns"][-1]
    correct = by_name["remediation_then_correct"]["turns"][-1]
    return {
        "same_batch_vs_ordered_wrongs": {
            "batchScenario": "same_timestamp_wrong_wrong_correct",
            "orderedScenario": "ordered_same_thread_wrongs",
            "batch": _comparison_view(batch),
            "ordered": _comparison_view(ordered),
            "decisionChanged": batch["decision"] != ordered["decision"],
            "renderedDecisionChanged": (
                batch["renderedDecision"] != ordered["renderedDecision"]
            ),
            "promptChanged": batch["prompt"] != ordered["prompt"],
        },
        "remediation_branch": {
            "wrongScenario": "remediation_then_wrong",
            "correctScenario": "remediation_then_correct",
            "wrongBranch": _comparison_view(wrong),
            "correctBranch": _comparison_view(correct),
            "decisionChanged": wrong["decision"] != correct["decision"],
            "renderedDecisionChanged": (
                wrong["renderedDecision"] != correct["renderedDecision"]
            ),
            "promptChanged": wrong["prompt"] != correct["prompt"],
            "correctBranchSingleCorrectIsMastery": correct["decision"][
                "single_correct_is_mastery"
            ],
            "correctBranchMasteryClaimed": correct["decision"]["mastery_claimed"],
        },
    }


def run_multi_turn_loop() -> dict[str, Any]:
    specs, corpus_metadata = _scenario_specs()
    scenarios = [
        _run_scenario(spec) for spec in specs
    ]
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
            "levels": dict(LEVELS),
            "coachCorpus": dict(corpus_metadata),
            "scenarios": [scenario["input"] for scenario in scenarios],
        },
        "evidence": {
            "mockModel": dict(MOCK_MODEL),
            "deterministicFacts": "L1/L2 deterministic checks over fixed inputs",
            "mockOutput": (
                "each turn's mockReply comes from FakeRuntime scripted events; "
                "it is a fixture, not real model output"
            ),
            "realModelEval": "NOT RUN",
            "humanLearningOutcomeEval": "NOT RUN",
        },
        "scenarios": scenarios,
        "comparisons": _comparisons(by_name),
        "summary": {
            "scenarioCount": len(scenarios),
            "turnCount": sum(len(scenario["turns"]) for scenario in scenarios),
            "passed": sum(1 for scenario in scenarios if scenario["passed"]),
            "failed": sum(1 for scenario in scenarios if not scenario["passed"]),
            "failureReasons": failures,
        },
    }


def last_summary_line(report: Mapping[str, Any]) -> str:
    summary = report["summary"]
    return (
        f"multi-turn-teaching-loop: scenarios={summary['scenarioCount']} "
        f"turns={summary['turnCount']} passed={summary['passed']} "
        f"failed={summary['failed']}"
    )


def default_report_path() -> Path:
    return (
        Path(__file__).resolve().parents[2]
        / "evals"
        / "out"
        / "multi-turn-teaching-loop"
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
    report = run_multi_turn_loop()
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


if __name__ == "__main__":
    raise SystemExit(main())
