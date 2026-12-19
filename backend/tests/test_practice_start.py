"""#1001: start a verifiable small task from the real goal and learn by doing.

L1 pins the deterministic practice-start owner on the first read-only step,
demonstration, direct answers, goal changes / exits, submitted simulated
results and non-project negatives. L2 replays the same paths through the real
study-thread, learning-context, prompt and conversation-run entries on
controlled synthetic data. No real file access, subprocess, new Agent or model
provider participates; L3 remains NOT RUN.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import goal_intent_service, study_thread_service
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import build_prompt, render_prompt
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.teaching import TeachingMode
from app.services.agent.teaching_decision import (
    ImmediateIntent,
    PracticeStartPhase,
    TeachingSituation,
    decide_from_learning_context,
    decide_teaching,
    render_teaching_decision,
)
from app.services.agent_store_sqlite import build_store
from app.storage import database
from app.storage.database import init_database
from tests.agent_support import default_profile, make_services

MESSAGE = "带我做一个文件整理工具，代码我自己写"
PROJECT_THREAD = "做一个文件整理工具"
TIMESTAMP = "2026-01-01T00:00:00+00:00"

COUNTED_TABLES = (
    "goals",
    "goal_versions",
    "plan_revisions",
    "plan_tasks",
    "study_threads",
    "study_thread_checkpoints",
    "review_schedules",
    "answer_attempts",
    "weakness_items",
    "fsrs_cards",
    "fsrs_review_history",
)


def _situation(**kwargs: object) -> TeachingSituation:
    defaults: dict[str, object] = {
        "learner_message": MESSAGE,
        "thread_task": MESSAGE,
    }
    defaults.update(kwargs)
    return TeachingSituation(**defaults)  # type: ignore[arg-type]


def test_first_request_starts_minimal_read_only_task() -> None:
    decision = decide_teaching(_situation())
    practice = decision.practice_start
    assert practice.phase is PracticeStartPhase.FIRST_STEP
    assert practice.active is True
    assert practice.project == "文件整理工具"
    assert practice.goal and "文件整理工具" in practice.goal
    assert practice.expected_result
    assert practice.current_action and "列出测试目录" in practice.current_action
    assert "只读模拟" in practice.current_action
    assert practice.completion_criteria
    assert "文件名" in practice.completion_criteria
    assert practice.verification
    assert "核对" in practice.verification
    assert practice.preserves_learner_control is True
    assert practice.forces_goal is False
    assert practice.forces_grammar_lesson is False
    assert practice.reads_real_files is False
    assert practice.runs_commands is False
    assert practice.background_action is False
    assert decision.forced_goal_creation is False
    assert decision.forced_assessment is False
    assert decision.forced_task_tree is False
    assert decision.forced_setup == ()
    assert decision.question is None
    rendered = render_teaching_decision(decision)
    for marker in (
        "边做边学任务",
        "目标：",
        "预期结果：",
        "当前动作：",
        "完成标准：",
        "验证方法：",
        "保留学生操作权",
        "不强制创建 Goal",
        "不强制先学完语法课",
        "只读模拟",
        "不访问真实文件",
        "不执行代码或命令",
    ):
        assert marker in rendered, marker
    context = {
        "thread": {
            "title": "文件整理工具",
            "problemStatement": MESSAGE,
            "sourceState": "none",
            "noteState": "none",
            "checkpoints": [],
        }
    }
    prompt = render_prompt(user_input=MESSAGE, learning_context=context)
    assert prompt.endswith(f"【本次问题】\n{MESSAGE}")
    assert "边做边学任务" in prompt
    assert "只列出测试目录" in prompt


@pytest.mark.parametrize(
    "planned",
    [
        "先列出测试目录文件",
        "先列出测试目录中有哪些文件",
        "先完成第一步：列出测试目录文件",
        "先确认测试目录里有几个文件",
        "先列出测试目录文件：",
    ],
)
def test_planned_instruction_is_not_treated_as_submitted_result(planned: str) -> None:
    asked = decide_teaching(
        _situation(learner_message=f"带我做一个文件整理工具，{planned}")
    )
    assert asked.practice_start.phase is PracticeStartPhase.FIRST_STEP
    context = {
        "thread": {
            "title": "文件整理工具",
            "problemStatement": MESSAGE,
            "sourceState": "none",
            "noteState": "none",
            "checkpoints": [
                {"checkpointSummary": planned, "nextAction": planned}
            ],
        }
    }
    decided = decide_from_learning_context(context, learner_message="接下来做什么？")
    assert decided.practice_start.phase is PracticeStartPhase.FIRST_STEP


@pytest.mark.parametrize(
    "completed", ["我列出文件了", "我列出测试目录了", "列好目录了"]
)
def test_completed_object_with_le_is_still_recognized(completed: str) -> None:
    decided = decide_teaching(
        _situation(learner_message=f"带我做一个文件整理工具，{completed}")
    )
    assert decided.practice_start.phase is PracticeStartPhase.CLASSIFY


@pytest.mark.parametrize(
    "message", ["我不会开始", "我不知道从哪开始", "第一步该做什么？"]
)
def test_unable_to_start_demonstrates_only_the_necessary_first_step(
    message: str,
) -> None:
    decision = decide_teaching(_situation(learner_message=message))
    practice = decision.practice_start
    assert practice.phase is PracticeStartPhase.DEMONSTRATE
    assert practice.active is True
    assert practice.demonstration is True
    assert practice.current_action and "列出测试目录" in practice.current_action
    assert practice.preserves_learner_control is True
    rendered = render_teaching_decision(decision)
    assert "示范必要第一步" in rendered
    assert "只读" in rendered
    assert "不替你执行" in rendered
    assert "代码仍由你自己" in rendered


@pytest.mark.parametrize("message", ["直接告诉我答案", "别问了，直接给我代码和结果"])
def test_direct_answer_request_is_obeyed_without_withholding(message: str) -> None:
    decision = decide_teaching(_situation(learner_message=message))
    practice = decision.practice_start
    assert decision.control.intent is ImmediateIntent.DIRECT_ANSWER
    assert practice.phase is PracticeStartPhase.DIRECT_ANSWER
    assert practice.direct_answer_allowed is True
    assert practice.active is True
    rendered = render_teaching_decision(decision)
    assert "直接给足" in rendered
    assert "不再劝阻" in rendered
    assert "本轮先直接给出答案或建议" in rendered
    assert "不透露关键答案或完整解法" not in rendered


def test_submitted_simulated_result_enters_classification_task() -> None:
    decision = decide_teaching(
        _situation(
            learner_message="我列出了测试目录文件：a.txt、b.pdf、c.jpg",
            thread_recorded_steps=("测试目录下有 a.txt、b.pdf、c.jpg",),
        )
    )
    practice = decision.practice_start
    assert practice.phase is PracticeStartPhase.CLASSIFY
    assert practice.active is True
    assert practice.current_action and "分类任务" in practice.current_action
    assert practice.completion_criteria
    assert "分类规则" in practice.completion_criteria
    rendered = render_teaching_decision(decision)
    assert "进入分类任务" in rendered
    assert "按扩展名" in rendered
    assert "只列出测试目录里的文件" not in rendered
    assert "不当作已掌握" in rendered


def test_previous_turn_submission_in_history_enters_classification_task() -> None:
    context = {
        "thread": {
            "title": "文件整理工具",
            "problemStatement": MESSAGE,
            "sourceState": "none",
            "noteState": "none",
            "checkpoints": [],
        }
    }
    decision = decide_from_learning_context(
        context,
        learner_message="接下来做什么？",
        history=(
            {"role": "user", "content": MESSAGE},
            {"role": "assistant", "content": "先列出测试目录文件。"},
            {"role": "user", "content": "我列出了测试目录文件：a.txt、b.pdf、c.jpg"},
        ),
    )
    assert decision.practice_start.phase is PracticeStartPhase.CLASSIFY
    assert "进入分类任务" in render_teaching_decision(decision)


@pytest.mark.parametrize(
    ("message", "phase"),
    [
        ("我不想做文件整理了，改学做饭", PracticeStartPhase.REDIRECTED),
        ("改目标，我想学做网站", PracticeStartPhase.REDIRECTED),
        ("退出", PracticeStartPhase.STOPPED),
        ("先暂停一下", PracticeStartPhase.STOPPED),
    ],
)
def test_goal_change_or_exit_leaves_no_task_or_background_action(
    message: str, phase: PracticeStartPhase
) -> None:
    decision = decide_teaching(
        _situation(
            learner_message=message,
            thread_recorded_steps=("测试目录下有 a.txt",),
        )
    )
    practice = decision.practice_start
    assert practice.phase is phase
    assert practice.active is False
    assert practice.background_action is False
    assert practice.forces_goal is False
    assert decision.forced_goal_creation is False
    assert decision.forced_assessment is False
    assert decision.direction.action is None
    rendered = render_teaching_decision(decision)
    assert "无后台动作" in rendered
    assert "不继续" in rendered
    assert "只列出测试目录" not in rendered
    assert "分类任务" not in rendered
    assert "不修改目标或排期" in rendered or "不改写目标或排期" in rendered


@pytest.mark.parametrize(
    "message",
    [
        "文件整理工具怎么设计？",
        "讲讲 Python 语法",
        "他说「带我做一个文件整理工具」，先解释这句话",
        "不是带我做一个文件整理工具，只是问问概念",
    ],
)
def test_non_project_or_quoted_or_negated_messages_do_not_activate(
    message: str,
) -> None:
    decision = decide_teaching(TeachingSituation(learner_message=message))
    assert decision.practice_start.phase is PracticeStartPhase.INACTIVE
    assert decision.practice_start.active is False
    rendered = render_teaching_decision(decision)
    assert "边做边学任务" not in rendered
    assert "只列出测试目录" not in rendered


def _counts(db_path: Path) -> dict[str, int]:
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
            for table in COUNTED_TABLES
            if table in existing
        }


def _seed_thread(db_path: Path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)
    return study_thread_service.create_thread(
        db_path=db_path,
        problem_statement=MESSAGE,
        idempotency_key="thread-1001-create",
        title="文件整理工具",
        thread_id="thread-1001",
    )


def _scripted_runtime(reply: str) -> FakeRuntime:
    return FakeRuntime(
        script=(scripted_text(reply),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=reply
        ),
    )


def _run_entry_prompt(
    services,
    learning,
    *,
    conversation_id: str,
    message: str,
) -> str:
    services.conversations.create(
        title=conversation_id, conversation_id=conversation_id
    )
    runtime = _scripted_runtime("按边做边学决策回应。")
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=conversation_id,
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    return build_prompt(runtime.start_requests[-1])


def test_l2_first_step_demo_direct_answer_and_exit_through_real_entry(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    created = _seed_thread(db_path)
    before = _counts(db_path)
    learning = resolve_learning_context(
        db_path=db_path,
        study_thread_id="thread-1001",
        snapshot_at=TIMESTAMP,
    )
    assert _counts(db_path) == before
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )

    first_prompt = _run_entry_prompt(
        services, learning, conversation_id="conv-1001-first", message=MESSAGE
    )
    for marker in (
        "边做边学任务",
        "目标：",
        "预期结果：",
        "当前动作：",
        "完成标准：",
        "验证方法：",
        "保留学生操作权",
        "只列出测试目录",
        "不访问真实文件",
    ):
        assert marker in first_prompt, marker
    assert _counts(db_path) == before

    demo_prompt = _run_entry_prompt(
        services, learning, conversation_id="conv-1001-demo", message="我不会开始"
    )
    assert "示范必要第一步" in demo_prompt
    assert "不替你执行" in demo_prompt
    assert _counts(db_path) == before

    direct_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-1001-direct",
        message="直接告诉我答案",
    )
    assert "直接给足" in direct_prompt
    assert "本轮先直接给出答案或建议" in direct_prompt
    assert _counts(db_path) == before

    exit_prompt = _run_entry_prompt(
        services, learning, conversation_id="conv-1001-exit", message="退出"
    )
    assert "无后台动作" in exit_prompt
    assert "只列出测试目录" not in exit_prompt
    assert _counts(db_path) == before
    assert created["bundle"]["thread"]["id"] == "thread-1001"


def test_l2_submitted_simulated_result_enters_classification_and_goal_change_stops(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    created = _seed_thread(db_path)
    thread = created["bundle"]["thread"]
    appended = study_thread_service.append_checkpoint(
        "thread-1001",
        db_path=db_path,
        idempotency_key="thread-1001-submit",
        expected_thread_revision=thread["revision"],
        entry_kind="learning_record",
        learner_quote="测试目录下有 a.txt、b.pdf、c.jpg",
        checkpoint_summary="已列出测试目录文件",
    )
    assert appended["thread"]["revision"] > thread["revision"]
    before = _counts(db_path)
    learning = resolve_learning_context(
        db_path=db_path,
        study_thread_id="thread-1001",
        snapshot_at=TIMESTAMP,
    )
    assert _counts(db_path) == before
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )

    classify_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-1001-classify",
        message="我列出了测试目录文件，下一步做什么？",
    )
    assert "进入分类任务" in classify_prompt
    assert "按扩展名" in classify_prompt
    assert "只列出测试目录里的文件" not in classify_prompt
    assert _counts(db_path) == before

    redirect_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-1001-redirect",
        message="改学做饭",
    )
    assert "无后台动作" in redirect_prompt
    assert "不继续" in redirect_prompt
    assert "分类任务" not in redirect_prompt
    assert _counts(db_path) == before


def test_l2_controlled_no_goal_or_schedule_mutation_and_no_real_io(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    _seed_thread(db_path)
    goal_intent_service.create_goal(
        db_path=db_path,
        goal_id="goal-1001",
        name="长期目标",
        goal_kind="open_learning",
        deadline="2026-12-31",
    )
    before = _counts(db_path)
    learning = resolve_learning_context(
        db_path=db_path,
        goal_id="goal-1001",
        study_thread_id="thread-1001",
        snapshot_at=TIMESTAMP,
    )
    decision = decide_from_learning_context(
        learning.to_wire(), learner_message=MESSAGE
    )
    assert decision.practice_start.phase is PracticeStartPhase.FIRST_STEP
    assert decision.practice_start.forces_goal is False
    assert decision.direction.goal_association == "unconfirmed"
    assert "目标：" in render_teaching_decision(decision)
    assert _counts(db_path) == before

    def forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError(
            "practice start must not touch real files or spawn processes"
        )

    monkeypatch.setattr("os.listdir", forbidden)
    monkeypatch.setattr("subprocess.run", forbidden)
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    prompt = _run_entry_prompt(
        services, learning, conversation_id="conv-1001-noio", message=MESSAGE
    )
    assert "只读模拟" in prompt
    assert _counts(db_path) == before
