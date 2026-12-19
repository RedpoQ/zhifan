"""#997: complete Socratic tutoring inside the study thread.

L1 pins explicit-request activation and negative triggers on the real
deterministic teaching-decision and prompt owners. L2 drives the real
conversation run entry with a scripted FakeRuntime on an isolated synthetic
shallow-copy thread and proves the lesson, ordinary-Q&A contrast, direct-answer
pause/resume and exit right, with zero learning-fact writes. L3 real-model
quality and the four-group comparison stay NOT RUN.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.services import study_thread_service
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import build_prompt, build_system_prompt, render_prompt
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.teaching import TeachingMode
from app.services.agent.teaching_decision import (
    SocraticTutoringState,
    decide_from_learning_context,
    render_teaching_decision,
)
from app.services.agent_store_sqlite import build_store
from app.storage import database
from evals import socratic_tutor_replay as replay
from tests.agent_support import default_profile, make_services

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
LESSON_START = "带我真正理解浅拷贝"
ONE_OFF = "什么是浅拷贝"
CHECKED_TABLES = (
    "answer_attempts",
    "answer_attempt_idempotency",
    "weakness_items",
    "fsrs_cards",
    "fsrs_review_history",
    "artifacts",
    "learning_observations",
    "study_thread_challenges",
)


def _decision(message: str, history: tuple[dict[str, str], ...] = ()):
    return decide_from_learning_context(
        None, learner_message=message, history=history
    )


def test_explicit_request_activates_strategy_in_prompt_and_one_off_qa_does_not() -> None:
    decision = _decision(LESSON_START)
    assert decision.socratic.state is SocraticTutoringState.ACTIVE
    assert decision.socratic.active is True
    assert decision.socratic.branch == "predict"
    assert decision.socratic.resumed is False
    assert decision.socratic.forced_diagnostic is False
    assert decision.socratic.writes_levels_or_schedule is False
    rendered = render_teaching_decision(decision)
    assert replay.STRATEGY_HEADER in rendered
    prompt = render_prompt(user_input=LESSON_START)
    assert replay.STRATEGY_HEADER in prompt
    assert prompt.count(LESSON_START) == 1
    assert replay.STRATEGY_HEADER not in build_system_prompt()

    one_off = _decision(ONE_OFF)
    assert one_off.socratic.state is SocraticTutoringState.INACTIVE
    assert one_off.socratic.active is False
    assert one_off.socratic.forced_diagnostic is False
    assert one_off.question is None
    one_off_prompt = render_prompt(user_input=ONE_OFF)
    assert replay.STRATEGY_HEADER not in one_off_prompt
    assert "只问这一个问题" not in one_off_prompt
    assert replay.STRATEGY_HEADER not in render_teaching_decision(one_off)


def test_strategy_text_covers_cycle_branches_rights_and_no_grades_or_schedule() -> None:
    prompt = render_prompt(user_input=LESSON_START)
    for marker in (
        replay.STRATEGY_HEADER,
        "预测结果",
        "追问理由",
        "发现矛盾",
        "修正",
        "换情境检验",
        "每轮只问一个有用问题",
        "问完立即停下并等待回答",
        "不附参考答案",
        "答错时缩小问题",
        "受阻或不知道从哪开始时示范第一步",
        "答对但理由错误时用一个反例检验理由",
        "学习诊断",
        "引导讲解",
        "提取练习",
        "学习反思",
        "保留随时直答或退出权",
        "普通一次性问答",
        "不把模型或用户自评写成等级、分数、掌握度或复习排期",
        "一次答对不等于掌握",
    ):
        assert marker in prompt, marker


def test_branches_pause_resume_and_exit_follow_controlled_lesson_turns() -> None:
    start_history = ({"role": "user", "content": LESSON_START},)
    wrong = _decision(
        "我猜 a 还是 [[1]]，因为 b = a.copy() 已经复制了一份。", start_history
    )
    assert wrong.socratic.state is SocraticTutoringState.ACTIVE
    assert wrong.socratic.branch == "check_response"
    assert wrong.question is None
    wrong_prompt = render_prompt(
        user_input="我猜 a 还是 [[1]]，因为 b = a.copy() 已经复制了一份。",
        history=start_history,
    )
    assert "答错就缩小问题并指出矛盾" in wrong_prompt
    assert "答对但理由错误就用一个反例检验理由" in wrong_prompt

    right_wrong_reason = _decision(
        "a 会变成 [[1, 2]]，因为 b=a.copy() 把内层也复制了。", start_history
    )
    assert right_wrong_reason.socratic.branch == "check_response"
    assert "反例检验理由" in render_teaching_decision(right_wrong_reason)

    blocked = _decision("我不知道从哪开始了。", start_history)
    assert blocked.socratic.branch == "demonstrate"
    blocked_prompt = render_prompt(
        user_input="我不知道从哪开始了。", history=start_history
    )
    assert "先示范第一步并说明理由" in blocked_prompt
    assert "本轮分支：学习者受阻或不知道从哪开始" in blocked_prompt

    direct = _decision(
        "直接告诉我答案吧。",
        (
            {"role": "user", "content": LESSON_START},
            {"role": "assistant", "content": "先预测。"},
        ),
    )
    assert direct.socratic.state is SocraticTutoringState.PAUSED_DIRECT_ANSWER
    assert direct.socratic.active is False
    assert direct.control.answer_first is True
    assert direct.question is None
    direct_prompt = render_prompt(
        user_input="直接告诉我答案吧。",
        history=(
            {"role": "user", "content": LESSON_START},
            {"role": "assistant", "content": "先预测。"},
        ),
    )
    assert replay.PAUSE_MARKER in direct_prompt
    assert replay.STRATEGY_HEADER not in direct_prompt
    assert "本轮先直接给出答案或建议" in direct_prompt

    resume_message = "继续，换个情境检验我是不是真的会了。"
    resume_history = (
        {"role": "user", "content": LESSON_START},
        {"role": "user", "content": "直接告诉我答案吧。"},
    )
    resumed = _decision(resume_message, resume_history)
    assert resumed.socratic.state is SocraticTutoringState.ACTIVE
    assert resumed.socratic.branch == "transfer"
    assert resumed.socratic.resumed is True
    resumed_prompt = render_prompt(
        user_input=resume_message, history=resume_history
    )
    assert "本轮分支：换一个同知识点的新情境" in resumed_prompt
    assert "保留随时直答或退出权" in resumed_prompt

    stop_message = "先暂停一下，结束带教。"
    stopped = _decision(stop_message, start_history)
    assert stopped.socratic.state is SocraticTutoringState.PAUSED_OR_STOPPED
    assert stopped.socratic.active is False
    stopped_prompt = render_prompt(
        user_input=stop_message, history=start_history
    )
    assert replay.STOP_MARKER in stopped_prompt
    assert replay.STRATEGY_HEADER not in stopped_prompt
    assert "不追问" in stopped_prompt


@pytest.mark.parametrize(
    "message",
    [
        "什么是浅拷贝",
        "浅拷贝是什么？",
        "解释一下浅拷贝",
        "他说：“带我真正理解浅拷贝”，但我只想问什么是浅拷贝。",
        "不要带我理解，直接解释浅拷贝。",
        "带我真正理解浅拷贝？等等，别了，直接告诉我答案。",
    ],
)
def test_ordinary_negated_quoted_or_overridden_words_do_not_activate_lesson(
    message: str,
) -> None:
    decision = _decision(message)
    if "别了" in message or "直接告诉我答案" in message:
        assert decision.socratic.state is not SocraticTutoringState.ACTIVE
    else:
        assert decision.socratic.state is SocraticTutoringState.INACTIVE
        assert replay.STRATEGY_HEADER not in render_teaching_decision(decision)
    assert decision.socratic.forced_diagnostic is False


def test_assistant_or_quoted_history_does_not_activate_the_lesson() -> None:
    assistant_only = _decision(
        ONE_OFF,
        ({"role": "assistant", "content": LESSON_START},),
    )
    assert assistant_only.socratic.state is SocraticTutoringState.INACTIVE
    quoted_history = _decision(
        ONE_OFF,
        ({"role": "user", "content": "他说：“带我真正理解浅拷贝”？"},),
    )
    assert quoted_history.socratic.state is SocraticTutoringState.INACTIVE


def _learning_table_counts(db_path: Path) -> dict[str, int]:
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


def _run_turn(
    services,
    *,
    conversation_id: str,
    message: str,
    reply: str,
    learning=None,
) -> str:
    runtime = _scripted_runtime(reply)
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=conversation_id,
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
        thread=learning.thread if learning is not None else None,
    )
    return build_prompt(runtime.start_requests[-1])


def test_l2_study_thread_lesson_replays_and_writes_no_learning_facts(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="真正理解浅拷贝",
        idempotency_key="socratic-997-thread",
    )["bundle"]["thread"]
    learning = resolve_learning_context(
        db_path=db_path, study_thread_id=thread["id"]
    )
    store = build_store(db_path)
    services, _store, _clock = make_services(
        store=store,
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    conversation = services.conversations.create(
        title="socratic-997", conversation_id="conv-socratic-997"
    )
    services.conversations.create(
        title="one-off-997", conversation_id="conv-one-off-997"
    )
    before = _learning_table_counts(db_path)
    prefix_before = build_system_prompt()

    lesson_replies = (
        "先预测一个结果：执行 `a=[[1]]; b=a.copy(); b[0].append(2)` 后，"
        "`a` 会变成什么？",
        "先缩小到这一步：`b = a.copy()` 之后，`a[0]` 和 `b[0]` 是同一个内层列表吗？",
        "先示范第一步：打印 `a[0] is b[0]` 会是 `True`。现在你预测改 `b[0]` 后 `a` 会怎样？",
        "直接答案：`a` 会变成 `[[1, 2]]`，因为内层列表仍共享。",
        "换一个情境：`d={'x':[1]}; e=d.copy(); e['x'].append(2)` 后 `d['x']` 会变成什么？",
        "好，先结束这次带教，不再追问。",
    )
    messages = (
        LESSON_START,
        "我猜 a 还是 [[1]]，因为 b = a.copy() 已经复制了一份。",
        "我不知道从哪开始了。",
        "直接告诉我答案吧。",
        "继续，换个情境检验我是不是真的会了。",
        "先暂停一下，结束带教。",
    )
    prompts: list[str] = []
    for message, reply in zip(messages, lesson_replies, strict=True):
        prompts.append(
            _run_turn(
                services,
                conversation_id=conversation.id,
                message=message,
                reply=reply,
                learning=learning,
            )
        )
    assert _learning_table_counts(db_path) == before
    assert build_system_prompt() == prefix_before
    assert replay.STRATEGY_HEADER not in build_system_prompt()

    assert replay.STRATEGY_HEADER in prompts[0]
    assert "本轮分支：从预测一个具体结果开始" in prompts[0]
    assert replay.STRATEGY_HEADER in prompts[1]
    assert "本轮分支：核对学习者刚才的回答与理由" in prompts[1]
    assert LESSON_START in prompts[1]
    assert replay.STRATEGY_HEADER in prompts[2]
    assert "本轮分支：学习者受阻或不知道从哪开始" in prompts[2]
    assert replay.PAUSE_MARKER in prompts[3]
    assert replay.STRATEGY_HEADER not in prompts[3]
    assert "本轮先直接给出答案或建议" in prompts[3]
    assert replay.STRATEGY_HEADER in prompts[4]
    assert "本轮分支：换一个同知识点的新情境" in prompts[4]
    assert replay.STOP_MARKER in prompts[5]
    assert replay.STRATEGY_HEADER not in prompts[5]

    one_off_prompt = _run_turn(
        services,
        conversation_id="conv-one-off-997",
        message=ONE_OFF,
        reply="浅拷贝会创建新的外层列表，内层元素仍共享引用。",
        learning=learning,
    )
    assert replay.STRATEGY_HEADER not in one_off_prompt
    assert "只问这一个问题" not in one_off_prompt
    assert _learning_table_counts(db_path) == before


def test_offline_replay_reports_turn_evidence_contrast_and_not_run_boundary() -> None:
    report = replay.run_replay()
    assert report["schema"] == replay.SCHEMA
    assert report["gitSha"] and report["gitTree"]
    assert report["summary"]["failed"] == 0
    assert report["summary"]["failureReasons"] == []
    lesson = report["scenarios"]["socraticLesson"]
    one_off = report["scenarios"]["oneOffQa"]
    assert lesson["summary"]["turnCount"] == 7
    assert one_off["summary"]["turnCount"] == 1
    assert [turn["turn"] for turn in lesson["turns"]] == [
        "lesson_start",
        "wrong_prediction",
        "right_answer_wrong_reason",
        "blocked",
        "direct_answer",
        "resume_transfer",
        "exit_right",
    ]
    for turn in lesson["turns"]:
        assert turn["passed"] is True
        assert turn["prompt"]["hasDecisionBlock"] is True
        assert turn["prompt"]["hasUserMessageOnce"] is True
        assert turn["decision"]["forcedDiagnostic"] is False
        assert turn["decision"]["writesLevelsOrSchedule"] is False
        assert turn["controlledReply"]["synthetic"] is True
        assert turn["controlledReply"]["isModelOutput"] is False
    one_off_turn = one_off["turns"][0]
    assert one_off_turn["decision"]["socraticState"] == "inactive"
    assert one_off_turn["prompt"]["hasSocraticStrategy"] is False
    assert one_off_turn["decision"]["question"] is None

    comparison = report["comparison"]
    lesson_vs_one = comparison["lessonVsOneOff"]
    assert lesson_vs_one["oneOffStrategyTurns"] == 0
    assert lesson_vs_one["lessonStrategyTurns"] == 5
    assert lesson_vs_one["lessonForcedDiagnosticTurns"] == 0
    assert lesson_vs_one["oneOffForcedDiagnosticTurns"] == 0
    assert lesson_vs_one["directAnswerPausedOnlyThatTurn"] is True
    assert lesson_vs_one["resumedAfterDirectAnswer"] is True
    assert lesson_vs_one["blockedDemonstrates"] is True
    assert lesson_vs_one["rightAnswerWrongReasonUsesCounterexample"] is True
    assert lesson_vs_one["wrongAnswerNarrowsQuestion"] is True
    assert lesson_vs_one["exitRightHonored"] is True
    assert lesson_vs_one["noLevelOrScheduleWrites"] is True
    differences = {
        item["dimension"] for item in comparison["differenceFromOriginal"]
    }
    assert {
        "intent_guard",
        "placement",
        "turn_rhythm",
        "user_control",
        "mastery_and_schedule",
        "tool_and_state_boundary",
    } <= differences
    original = report["janeStreetOriginal"]
    assert original["pinnedCommit"] == replay.baseline.OFFICIAL_COMMIT
    assert original["skillSha256"] == replay.baseline.OFFICIAL_SKILL_SHA256
    assert original["license"] == "MIT"
    assert original["checksumFailures"] == []
    evidence = report["evidence"]
    assert evidence["synthetic"] is True
    assert evidence["providerCalls"] == 0
    assert evidence["networkRequests"] == 0
    assert evidence["userDataRead"] is False
    assert evidence["realModelEval"] == "NOT RUN"
    assert evidence["humanLearningOutcomeEval"] == "NOT RUN"
    assert evidence["realFourGroupComparison"] == "NOT RUN"
    assert evidence["winner"] is None
    assert evidence["winnerStatus"] == "NOT JUDGED"
    assert report["inputs"]["budget"]["providerCallsAuthorized"] == 0
    assert report["controlledReplies"]["synthetic"] is True
    assert report["controlledReplies"]["isModelOutput"] is False
    assert report["controlledReplies"]["summary"]["failed"] == 0
    rendered = json.dumps(report, ensure_ascii=False)
    assert ".logs/test-data" not in rendered
    assert str(REPO_ROOT) not in rendered


def test_replay_cli_is_reproducible_and_exits_nonzero_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "socratic-report.json"
    completed = subprocess.run(
        [sys.executable, "-m", "evals.socratic_tutor_replay", "--out", str(output)],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["summary"]["failed"] == 0
    assert "failed=0" in replay.last_summary_line(written)
    assert written["inputs"]["lessonTurns"] == replay.run_replay()["inputs"][
        "lessonTurns"
    ]

    monkeypatch.setattr(
        replay.baseline,
        "detect_multiple_questions",
        lambda _text: {"multiple": False, "questionCount": 0},
    )
    failed_output = tmp_path / "failed-report.json"
    code = replay.main(["--out", str(failed_output)])
    assert code == 1
    failed = json.loads(failed_output.read_text(encoding="utf-8"))
    assert failed["summary"]["failed"] > 0
    assert any(
        "multiple-question detector failed" in reason
        for reason in failed["summary"]["failureReasons"]
    )
