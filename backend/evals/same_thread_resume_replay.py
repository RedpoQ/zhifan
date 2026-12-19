"""Offline same-thread resume replay (#998).

Run from the repository root:

    scripts/backend-python.sh -m evals.same_thread_resume_replay --out report.json

The script creates an isolated temporary database, drives the real study-thread
owner commands, ``resolve_learning_context`` and ``start_conversation_run`` with
a scripted FakeRuntime, and records pause/reopen/reopen, a direction change,
cross-thread isolation and revocation. It makes no provider or network call and
reads no user data; real-provider and human learning outcomes stay NOT RUN.
"""

from __future__ import annotations

import argparse
import itertools
import json
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services import study_thread_continuity, study_thread_service
from app.services.agent import memory_control
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import build_prompt, render_prompt
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.runtime_registry import ConfigurableRuntimeProvider
from app.services.agent.teaching import TeachingMode
from app.services.agent.teaching_decision import (
    decide_from_learning_context,
    render_teaching_decision,
)
from app.services.agent.usage_service import (
    ProviderProfile,
    ProviderProfileRegistry,
)
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.storage import database

SCHEMA = "same-thread-resume-replay/v1"
BACKGROUND = "我以前在实验课学过控制变量法"
QUESTION = "为什么乙的变化会滞后？"
MAINLINE_SUMMARY = "讲到图 3 的因果链"
MAINLINE_NEXT = "用图 3 再讲一次因果链"
SAVED_QUESTION = "图 3 中甲先变化还是乙先变化？"
SAVED_ANSWER = "甲先变化，乙后变化"
DIRECTION_MESSAGE = "暂停一下，先换个方向：保留刚才的疑问，先讲主线图 3。"
SNAPSHOT_DAY_1 = "2026-12-16T09:00:00+00:00"
SNAPSHOT_DAY_2 = "2026-12-16T18:00:00+00:00"
SNAPSHOT_DAY_3 = "2026-12-17T09:00:00+00:00"
BUDGET = {
    "providerCallsAuthorized": 0,
    "providerCallsMade": 0,
    "estimatedSpendUsd": 0,
    "note": "离线重放不调用 Provider，付费预算为 0。",
}
CHECKED_TABLES = (
    "answer_attempts",
    "answer_attempt_idempotency",
    "weakness_items",
    "fsrs_cards",
    "fsrs_review_history",
    "artifacts",
    "learning_observations",
    "study_thread_challenges",
    "review_session_responses",
    "review_sessions",
)


def _git(expression: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", expression],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return completed.stdout.strip() or None


def _table_counts(db_path: Path) -> dict[str, int]:
    with database.get_connection(db_path) as conn:
        existing = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        return {
            table: int(
                conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            )
            for table in CHECKED_TABLES
            if table in existing
        }


def _scripted_runtime(reply: str) -> FakeRuntime:
    return FakeRuntime(
        script=(scripted_text(reply),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=reply
        ),
    )


def _clock() -> datetime:
    return datetime(2026, 11, 5, 12, 0, 0, tzinfo=UTC)


def _services(db_path: Path):
    store = build_store(db_path)
    runtimes = ConfigurableRuntimeProvider()
    profiles = ProviderProfileRegistry()
    profiles.register(
        ProviderProfile(
            profile_id="profile-test",
            provider="deepseek-official",
            model_id="deepseek-v4-flash",
            base_url="https://api.deepseek.com",
            protocol="dsh-adapter",
            credential_ref="secret://deepseek/current",
            capabilities=frozenset({"tools"}),
            max_output_tokens=4096,
            timeout_seconds=600,
        )
    )
    counter = itertools.count(1)
    return build_services(
        store=store,
        db_path=db_path,
        clock=_clock,
        profiles=profiles,
        runtimes=runtimes,
        id_factory=lambda: f"id_{next(counter)}",
    )


def _seed_thread(
    db_path: Path, *, thread_id: str, problem: str, key: str, background: str
) -> dict[str, Any]:
    created = study_thread_service.create_thread(
        db_path=db_path,
        thread_id=thread_id,
        problem_statement=problem,
        title=f"课题 {key}",
        idempotency_key=f"replay-create-{key}",
    )["bundle"]["thread"]
    added = study_thread_service.append_checkpoint(
        thread_id,
        db_path=db_path,
        idempotency_key=f"replay-background-{key}",
        expected_thread_revision=int(created["revision"]),
        entry_kind="learning_record",
        learner_quote=background,
    )
    updated = study_thread_service.update_thread(
        thread_id,
        db_path=db_path,
        idempotency_key=f"replay-main-{key}",
        expected_thread_revision=int(added["thread"]["revision"]),
        checkpoint_summary=MAINLINE_SUMMARY,
        next_action=MAINLINE_NEXT,
    )
    return updated["thread"]


def _seed_attempt(thread_id: str, db_path: Path, key: str) -> int:
    thread = study_thread_service.get_thread_bundle(
        thread_id, db_path=db_path
    )["thread"]
    started = study_thread_service.start_challenge(
        thread_id,
        db_path=db_path,
        idempotency_key=f"replay-ask-{key}",
        expected_thread_revision=int(thread["revision"]),
        mode="manual",
        prompt_body=SAVED_QUESTION,
    )
    submitted = study_thread_service.submit_challenge(
        thread_id,
        str(started["challenge"]["promptId"]),
        db_path=db_path,
        idempotency_key=f"replay-answer-{key}",
        answer_text=SAVED_ANSWER,
    )
    return int(submitted["thread"]["revision"])


def _check(checks: list[dict[str, Any]], name: str, condition: bool) -> bool:
    checks.append({"name": name, "passed": bool(condition)})
    return bool(condition)


def _open_question_rows(db_path: Path) -> int:
    with database.get_connection(db_path) as conn:
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM study_thread_checkpoints "
                "WHERE entry_kind = 'open_question'"
            ).fetchone()[0]
        )


def _same_thread_scenario(db_path: Path) -> dict[str, Any]:
    thread = _seed_thread(
        db_path,
        thread_id="thread-998-replay",
        problem="解释图 3 的因果链",
        key="same",
        background=BACKGROUND,
    )
    thread_id = str(thread["id"])
    revision = _seed_attempt(thread_id, db_path, "same")
    shelved = study_thread_continuity.shelve_question(
        thread_id,
        db_path=db_path,
        idempotency_key="replay-shelve-same",
        expected_thread_revision=revision,
        question=QUESTION,
    )
    revision = int(shelved["thread"]["revision"])
    counts_before = _table_counts(db_path)
    checks: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []

    first = resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=SNAPSHOT_DAY_1
    )
    first_wire = first.to_wire()["thread"]
    first_message = "继续昨天的图 3"
    first_prompt = render_prompt(
        user_input=first_message, learning_context=first._model_view()
    )
    first_decision = decide_from_learning_context(
        first._model_view(), learner_message=first_message
    )
    first_checks_ok = [
        _check(
            checks,
            "paused.activeQuestionInWire",
            first_wire["continuityState"]["activeQuestion"]["question"] == QUESTION,
        ),
        _check(
            checks,
            "paused.savedAnswerInPrompt",
            SAVED_QUESTION in first_prompt and SAVED_ANSWER in first_prompt,
        ),
        _check(
            checks,
            "paused.backgroundInPrompt",
            BACKGROUND in first_prompt,
        ),
        _check(
            checks,
            "paused.questionAndReturnInPrompt",
            QUESTION in first_prompt
            and f"回到主线位置：{MAINLINE_NEXT}" in first_prompt,
        ),
        _check(
            checks,
            "paused.userMessageOnce",
            first_prompt.count(first_message) == 1,
        ),
        _check(
            checks,
            "paused.decisionQuestionIsNone",
            first_decision.question is None,
        ),
        _check(
            checks,
            "paused.learningFactCountsUnchanged",
            _table_counts(db_path) == counts_before,
        ),
    ]
    steps.append(
        {
            "step": "paused_shelved_question",
            "snapshotAt": SNAPSHOT_DAY_1,
            "threadRevision": first_wire["revision"],
            "userMessage": first_message,
            "promptFacts": {
                "hasActiveQuestion": QUESTION in first_prompt,
                "hasSavedQuestion": SAVED_QUESTION in first_prompt,
                "hasSavedAnswer": SAVED_ANSWER in first_prompt,
                "hasBackground": BACKGROUND in first_prompt,
                "hasReturnPosition": MAINLINE_NEXT in first_prompt,
                "hasUserMessageOnce": first_prompt.count(first_message) == 1,
            },
            "decision": {"question": first_decision.question},
            "learningFactCountsUnchanged": _table_counts(db_path) == counts_before,
            "passed": all(first_checks_ok),
        }
    )

    second = resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=SNAPSHOT_DAY_2
    )
    second_wire = second.to_wire()["thread"]
    second_prompt = render_prompt(
        user_input="继续", learning_context=second._model_view()
    )
    second_ok = [
        _check(
            checks,
            "reopened.questionStable",
            second_wire["continuityState"]["activeQuestion"]["question"] == QUESTION,
        ),
        _check(
            checks,
            "reopened.savedAnswerStable",
            second_wire["submission"]["answer"] == SAVED_ANSWER,
        ),
        _check(
            checks,
            "reopened.backgroundStable",
            BACKGROUND in second_prompt,
        ),
        _check(
            checks,
            "reopened.learningFactCountsUnchanged",
            _table_counts(db_path) == counts_before,
        ),
    ]
    steps.append(
        {
            "step": "reopened_before_direction_change",
            "snapshotAt": SNAPSHOT_DAY_2,
            "threadRevision": second_wire["revision"],
            "activeQuestion": second_wire["continuityState"]["activeQuestion"][
                "question"
            ],
            "savedAnswer": second_wire["submission"]["answer"],
            "learningFactCountsUnchanged": _table_counts(db_path) == counts_before,
            "passed": all(second_ok),
        }
    )

    services = _services(db_path)
    runtime = _scripted_runtime("先保留这个疑问，继续讲图 3 的主线。")
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=str(thread["conversationId"]),
        user_input=DIRECTION_MESSAGE,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=second,
        thread=second.thread,
    )
    run_prompt = build_prompt(runtime.start_requests[-1])
    run_ok = [
        _check(checks, "direction.questionInPrompt", QUESTION in run_prompt),
        _check(checks, "direction.savedAnswerInPrompt", SAVED_ANSWER in run_prompt),
        _check(checks, "direction.backgroundInPrompt", BACKGROUND in run_prompt),
        _check(
            checks,
            "direction.returnPositionInPrompt",
            MAINLINE_NEXT in run_prompt,
        ),
        _check(
            checks,
            "direction.userMessageOnce",
            run_prompt.count(DIRECTION_MESSAGE) == 1,
        ),
        _check(
            checks,
            "direction.learningFactCountsUnchanged",
            _table_counts(db_path) == counts_before,
        ),
    ]
    steps.append(
        {
            "step": "direction_change_turn",
            "userMessage": DIRECTION_MESSAGE,
            "controlledReply": {
                "text": "先保留这个疑问，继续讲图 3 的主线。",
                "synthetic": True,
                "isModelOutput": False,
            },
            "promptFacts": {
                "hasActiveQuestion": QUESTION in run_prompt,
                "hasSavedAnswer": SAVED_ANSWER in run_prompt,
                "hasBackground": BACKGROUND in run_prompt,
                "hasReturnPosition": MAINLINE_NEXT in run_prompt,
                "hasUserMessageOnce": run_prompt.count(DIRECTION_MESSAGE) == 1,
            },
            "learningFactCountsUnchanged": _table_counts(db_path) == counts_before,
            "passed": all(run_ok),
        }
    )

    returned = study_thread_continuity.return_to_mainline(
        thread_id,
        db_path=db_path,
        idempotency_key="replay-return-same",
        expected_thread_revision=revision,
        next_action=MAINLINE_NEXT,
    )
    revision = int(returned["thread"]["revision"])
    after_return = resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=SNAPSHOT_DAY_1
    )
    return_wire = after_return.to_wire()["thread"]
    return_prompt = render_prompt(
        user_input="继续", learning_context=after_return._model_view()
    )
    return_decision = decide_from_learning_context(
        after_return._model_view(), learner_message="继续"
    )
    return_ok = [
        _check(
            checks,
            "return.activeQuestionCleared",
            return_wire["continuityState"]["activeQuestion"] is None,
        ),
        _check(
            checks,
            "return.questionKeptInHistory",
            QUESTION in return_prompt,
        ),
        _check(
            checks,
            "return.savedAnswerAndBackgroundKept",
            SAVED_ANSWER in return_prompt and BACKGROUND in return_prompt,
        ),
        _check(
            checks,
            "return.decisionNoNewQuestion",
            return_decision.question is None,
        ),
        _check(
            checks,
            "return.learningFactCountsUnchanged",
            _table_counts(db_path) == counts_before,
        ),
    ]
    steps.append(
        {
            "step": "returned_to_mainline",
            "threadRevision": revision,
            "nextAction": return_wire["nextAction"],
            "activeQuestion": return_wire["continuityState"]["activeQuestion"],
            "promptFacts": {
                "hasQuestionInHistory": QUESTION in return_prompt,
                "hasSavedAnswer": SAVED_ANSWER in return_prompt,
                "hasBackground": BACKGROUND in return_prompt,
                "saysNoActiveQuestion": "当前没有记录的搁置疑问" in return_prompt,
            },
            "learningFactCountsUnchanged": _table_counts(db_path) == counts_before,
            "passed": all(return_ok),
        }
    )

    reopened_again = resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=SNAPSHOT_DAY_3
    )
    again_wire = reopened_again.to_wire()["thread"]
    again_ok = [
        _check(
            checks,
            "again.activeQuestionStillCleared",
            again_wire["continuityState"]["activeQuestion"] is None,
        ),
        _check(
            checks,
            "again.savedAnswerKept",
            again_wire["submission"]["answer"] == SAVED_ANSWER,
        ),
        _check(
            checks,
            "again.openQuestionRecordedOnce",
            _open_question_rows(db_path) == 1,
        ),
        _check(
            checks,
            "again.learningFactCountsUnchanged",
            _table_counts(db_path) == counts_before,
        ),
    ]
    steps.append(
        {
            "step": "reopened_again",
            "snapshotAt": SNAPSHOT_DAY_3,
            "threadRevision": again_wire["revision"],
            "activeQuestion": again_wire["continuityState"]["activeQuestion"],
            "savedAnswer": again_wire["submission"]["answer"],
            "openQuestionRows": _open_question_rows(db_path),
            "learningFactCountsUnchanged": _table_counts(db_path) == counts_before,
            "passed": all(again_ok),
        }
    )

    return {
        "threadId": thread_id,
        "steps": steps,
        "checks": checks,
        "learningFactCountsBefore": counts_before,
        "learningFactCountsAfter": _table_counts(db_path),
        "revocationSourceRef": f"study_threads:{thread_id}",
    }


def _cross_thread_and_revocation_scenario(
    db_path: Path, same_thread: Mapping[str, Any]
) -> dict[str, Any]:
    cross_checks: list[dict[str, Any]] = []
    revocation_checks: list[dict[str, Any]] = []
    other = _seed_thread(
        db_path,
        thread_id="thread-998-replay-other",
        problem="讲清图 4 的对照实验",
        key="other",
        background="我以前在物理课做过对照实验",
    )
    other_id = str(other["id"])
    context = resolve_learning_context(
        db_path=db_path, study_thread_id=other_id, snapshot_at=SNAPSHOT_DAY_1
    )
    prompt = render_prompt(
        user_input="继续", learning_context=context._model_view()
    )
    wire_text = json.dumps(context.to_wire()["thread"], ensure_ascii=False)
    _check(
        cross_checks,
        "crossThread.noLeakedQuestion",
        QUESTION not in prompt and QUESTION not in wire_text,
    )
    _check(
        cross_checks,
        "crossThread.noLeakedBackgroundOrAnswer",
        BACKGROUND not in prompt
        and BACKGROUND not in wire_text
        and SAVED_ANSWER not in prompt
        and SAVED_ANSWER not in wire_text,
    )

    thread_id = str(same_thread["threadId"])
    counts_before = _table_counts(db_path)
    memory_control.revoke_source(
        source_ref=f"study_threads:{thread_id}", db_path=db_path
    )
    revoked = resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=SNAPSHOT_DAY_1
    )
    revoked_wire = revoked.to_wire()["thread"]
    revoked_prompt = render_prompt(
        user_input="继续", learning_context=revoked._model_view()
    )
    revoked_decision = decide_from_learning_context(
        revoked._model_view(), learner_message="继续"
    )
    revoked_text = json.dumps(revoked_wire, ensure_ascii=False)
    _check(
        revocation_checks,
        "revocation.activeQuestionCleared",
        revoked_wire["continuityState"]["activeQuestion"] is None,
    )
    _check(
        revocation_checks,
        "revocation.checkpointsCleared",
        revoked_wire["checkpoints"] == [],
    )
    _check(
        revocation_checks,
        "revocation.questionBackgroundNotProjected",
        QUESTION not in revoked_prompt
        and QUESTION not in revoked_text
        and BACKGROUND not in revoked_prompt
        and BACKGROUND not in revoked_text
        and QUESTION not in render_teaching_decision(revoked_decision)
        and BACKGROUND not in render_teaching_decision(revoked_decision),
    )
    _check(
        revocation_checks,
        "revocation.learningFactCountsUnchanged",
        _table_counts(db_path) == counts_before,
    )
    return {
        "crossThread": {
            "threadId": other_id,
            "checks": cross_checks,
            "passed": all(item["passed"] for item in cross_checks),
        },
        "revocation": {
            "sourceRef": f"study_threads:{thread_id}",
            "checks": revocation_checks,
            "learningFactCountsUnchanged": _table_counts(db_path) == counts_before,
            "passed": all(item["passed"] for item in revocation_checks),
        },
    }


def run_replay() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="zf-998-replay-") as tmp:
        db_path = Path(tmp) / "zhifan.sqlite3"
        database.init_database(db_path)
        same_thread = _same_thread_scenario(db_path)
        extra = _cross_thread_and_revocation_scenario(db_path, same_thread)
    checks = [*same_thread["checks"]]
    checks.extend(extra["crossThread"]["checks"])
    checks.extend(extra["revocation"]["checks"])
    failed = [item["name"] for item in checks if not item["passed"]]
    passed = sum(1 for item in checks if item["passed"])
    scenarios = {
        "sameThread": {
            "threadId": same_thread["threadId"],
            "steps": same_thread["steps"],
            "learningFactCountsBefore": same_thread["learningFactCountsBefore"],
            "learningFactCountsAfter": same_thread["learningFactCountsAfter"],
            "passed": all(
                item["passed"] for item in same_thread["steps"]
            ),
        },
        "crossThread": extra["crossThread"],
        "revocation": extra["revocation"],
    }
    return {
        "schema": SCHEMA,
        "gitSha": _git("HEAD"),
        "gitTree": _git("HEAD^{tree}"),
        "inputs": {
            "controlledData": {
                "background": BACKGROUND,
                "savedQuestion": SAVED_QUESTION,
                "savedAnswer": SAVED_ANSWER,
                "mainlineSummary": MAINLINE_SUMMARY,
                "mainlineNextAction": MAINLINE_NEXT,
                "shelvedQuestion": QUESTION,
            },
            "snapshots": [
                SNAPSHOT_DAY_1,
                SNAPSHOT_DAY_2,
                SNAPSHOT_DAY_3,
            ],
            "levels": {
                "L1": "确定性断言：真实 context 投影、prompt 与 teaching_decision。",
                "L2": "受控数据真实入口：真实线程命令、resolve_learning_context、"
                "start_conversation_run + FakeRuntime；零学习事实写入。",
                "L3": (
                    "真实 Provider/模型恢复质量 NOT RUN"
                    "（zero model calls, zero network）"
                ),
            },
            "budget": dict(BUDGET),
        },
        "scenarios": scenarios,
        "evidence": {
            "synthetic": True,
            "isModelOutput": False,
            "providerCalls": 0,
            "networkRequests": 0,
            "userDataRead": False,
            "realModelEval": "NOT RUN",
            "humanLearningOutcomeEval": "NOT RUN",
            "realProviderVerified": "NOT RUN",
        },
        "summary": {
            "stepCount": len(same_thread["steps"]),
            "checkCount": len(checks),
            "passed": passed,
            "failed": len(failed),
            "failureReasons": failed,
        },
    }


def last_summary_line(report: Mapping[str, Any]) -> str:
    summary = report["summary"]
    return (
        f"same-thread-resume-replay: steps={summary['stepCount']} "
        f"checks={summary['checkCount']} passed={summary['passed']} "
        f"failed={summary['failed']}"
    )


def default_report_path() -> Path:
    return (
        Path(__file__).resolve().parent
        / "out"
        / "same-thread-resume"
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
    report = run_replay()
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(last_summary_line(report))
    print(f"report={output.resolve()}")
    for reason in report["summary"]["failureReasons"]:
        print(f"FAIL {reason}", file=sys.stderr)
    return 0 if report["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
