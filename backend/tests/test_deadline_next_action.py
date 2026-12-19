"""#993: executable next step when a long-term goal meets an immediate deadline.

L1 asserts the deterministic teaching-decision owner on structured facts.
L2 replays the same path through the real goal, study-thread, learning-context,
prompt and conversation-run entries on controlled synthetic data. No provider is
called, and no goal, plan, schedule or learning-fact row is written.
"""

from __future__ import annotations

from datetime import UTC, datetime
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
    BLOCKAGE_MINIMAL_QUESTION,
    AttemptFact,
    GoalFact,
    ImmediateIntent,
    TeachingSituation,
    decide_from_learning_context,
    decide_teaching,
    render_teaching_decision,
)
from app.services.agent_store_sqlite import build_store
from app.storage import database
from app.storage.database import init_database
from tests.agent_support import default_profile, make_services

MESSAGE = "明天演示记账工具，只有十分钟"
GOAL_NAME = "学会 Python"
GOAL_DEADLINE = "2026-12-31"


def _attempts(count: int, result: str = "wrong") -> tuple[AttemptFact, ...]:
    return tuple(
        AttemptFact(
            attempt_id=f"attempt-{index}",
            question_id=f"q-{index}",
            thread_id="thread-1",
            result=result,
            occurred_at=f"2026-01-01T00:0{index}:00+00:00",
        )
        for index in range(1, count + 1)
    )


def test_goal_and_imminent_deadline_produce_concrete_testable_refusable_step() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message=MESSAGE,
            goals=(GoalFact(GOAL_NAME, GOAL_DEADLINE),),
        )
    )
    direction = decision.direction
    assert direction.state == "clear"
    assert "演示记账工具" in direction.next_step
    assert "10 分钟" in direction.next_step
    assert "十分钟" in direction.next_step
    assert "可观察完成标准" in direction.next_step
    assert "可拒绝" in direction.next_step
    assert "不会修改目标或排期" in direction.next_step
    assert "围绕目标《学会 Python》先推进一步" not in direction.next_step
    assert direction.action is not None
    assert "主路径" in direction.action
    assert direction.completion_criteria is not None
    assert "走通一次" in direction.completion_criteria
    assert direction.refusable is True
    assert direction.goal_association == "unconfirmed"
    assert any("关联未确认" in item for item in direction.uncertainty)
    assert any("不按最近期限强行绑定" in item for item in direction.uncertainty)
    assert any("10 分钟" in item or "眼前期限" in item for item in direction.basis)
    assert any("学会 Python" in item for item in direction.basis)
    assert decision.question is None
    assert decision.forced_goal_creation is False
    assert decision.forced_assessment is False
    assert decision.forced_task_tree is False
    assert decision.forced_setup == ()
    rendered = render_teaching_decision(decision)
    assert "演示记账工具" in rendered
    assert "可观察完成标准" in rendered
    assert "可拒绝" in rendered
    assert "当前任务下一步（与全局方向同一步）" in rendered
    assert decision.local_guidance.next_step == direction.next_step


def test_multiple_goals_do_not_bind_nearest_deadline_to_current_task() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message=MESSAGE,
            goals=(
                GoalFact(GOAL_NAME, GOAL_DEADLINE),
                GoalFact("准备考试", "2026-12-20"),
            ),
        )
    )
    direction = decision.direction
    assert direction.goal_association == "multiple"
    assert "演示记账工具" in direction.next_step
    assert "准备考试" not in direction.next_step
    assert GOAL_NAME not in direction.next_step
    assert any("多个已保存目标" in item for item in direction.uncertainty)
    assert any("不按最近期限强行绑定" in item for item in direction.uncertainty)
    assert decision.question is not None
    assert decision.question_about == "direction"
    assert render_teaching_decision(decision).count("只问这一个问题") == 1


def test_no_goal_and_no_background_keeps_uncertainty_and_asks_one_first_question() -> None:
    decision = decide_from_learning_context({}, learner_message=MESSAGE)
    assert decision.direction.goal_association == "no_goal"
    assert any("没有已保存目标" in item for item in decision.direction.uncertainty)
    assert "演示记账工具" in decision.direction.next_step
    assert decision.question is not None
    assert decision.question_about == "direction"
    assert decision.question.count("？") == 1
    rendered = render_teaching_decision(decision)
    assert rendered.count("只问这一个问题") == 1


def test_attempts_and_capability_evidence_change_basis_and_action() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message=MESSAGE,
            goals=(GoalFact(GOAL_NAME, GOAL_DEADLINE),),
            attempts=_attempts(2),
            existing_capabilities=("能调用 Python 函数",),
        )
    )
    direction = decision.direction
    assert any("已有尝试" in item for item in direction.basis)
    assert any("连续判错 2 次" in item for item in direction.basis)
    assert any("已有能力证据" in item for item in direction.basis)
    assert direction.action is not None
    assert "最近出错的那一步" in direction.action
    assert "不宣称掌握" not in direction.next_step
    assert decision.performance.mastery_claimed is False
    assert decision.performance.single_correct_is_mastery is False


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("先暂停一下，明天演示记账工具，只有十分钟", ImmediateIntent.PAUSE_OR_STOP),
        ("不想学了，明天演示记账工具，只有十分钟", ImmediateIntent.DECLINE),
        ("我不做题，明天演示记账工具，只有十分钟", ImmediateIntent.NO_PRACTICE),
    ],
)
def test_pause_refusal_or_no_practice_does_not_push_goal_or_task_step(
    message: str,
    intent: ImmediateIntent,
) -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message=message,
            goals=(GoalFact(GOAL_NAME, GOAL_DEADLINE),),
        )
    )
    assert decision.control.intent is intent
    assert decision.control.read_only is True
    assert decision.direction.action is None
    assert "可观察完成标准" not in decision.direction.next_step
    assert "演示记账工具" not in decision.direction.next_step
    assert decision.question is None
    assert decision.forced_goal_creation is False
    assert decision.forced_setup == ()


def test_redirected_task_uses_current_words_not_saved_goal() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="我不学 Python 了，明天演示记账工具，只有十分钟",
            goals=(GoalFact(GOAL_NAME, GOAL_DEADLINE),),
        )
    )
    assert "演示记账工具" in decision.direction.next_step
    assert GOAL_NAME not in decision.direction.next_step
    assert any("关联未确认" in item for item in decision.direction.uncertainty)


def test_competing_blockage_question_keeps_single_question() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message=MESSAGE,
            goals=(GoalFact(GOAL_NAME, GOAL_DEADLINE), GoalFact("准备考试", "2026-12-20")),
            attempts=_attempts(2),
        )
    )
    assert decision.question == BLOCKAGE_MINIMAL_QUESTION
    assert decision.question_about == "blockage"
    assert decision.direction.question is None
    assert render_teaching_decision(decision).count("只问这一个问题") == 1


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


def _seed_db(db_path: Path) -> str:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)
    goal_intent_service.create_goal(
        db_path=db_path,
        goal_id="goal-993",
        name=GOAL_NAME,
        goal_kind="open_learning",
        deadline=GOAL_DEADLINE,
    )
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="演示记账工具",
        idempotency_key="thread-993-create",
        title="演示记账工具",
        thread_id="thread-993",
    )["bundle"]["thread"]
    study_thread_service.update_thread(
        created["id"],
        db_path=db_path,
        expected_thread_revision=created["revision"],
        idempotency_key="thread-993-next",
        next_action="准备明天的演示",
    )
    return str(created["conversationId"])


def _scripted_runtime(reply: str) -> FakeRuntime:
    return FakeRuntime(
        script=(scripted_text(reply),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=reply
        ),
    )


def test_l2_real_entry_uses_same_next_step_without_mutating_goal_or_schedule(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    _seed_db(db_path)
    before = _counts(db_path)
    learning = resolve_learning_context(
        db_path=db_path,
        goal_id="goal-993",
        study_thread_id="thread-993",
        snapshot_at=TIMESTAMP,
    )
    assert _counts(db_path) == before
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(title="993", conversation_id="conv-993")
    runtime = _scripted_runtime("今天先只演练一次演示主路径。")
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id="conv-993",
        user_input=MESSAGE,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    prompt = build_prompt(runtime.start_requests[-1])
    decision = decide_from_learning_context(
        learning.to_wire(), learner_message=MESSAGE
    )
    assert "演示记账工具" in decision.direction.next_step
    assert "10 分钟" in decision.direction.next_step
    assert "可观察完成标准" in prompt
    assert "可拒绝" in prompt
    assert "不会修改目标或排期" in prompt
    assert "关联未确认" in prompt
    assert decision.local_guidance.next_step == decision.direction.next_step
    assert prompt.count("可观察完成标准") >= 2
    assert _counts(db_path) == before


@pytest.mark.parametrize(
    "message",
    [
        "先暂停一下，明天演示记账工具，只有十分钟",
        "我不做题，明天演示记账工具，只有十分钟",
        "我不学 Python 了，明天演示记账工具，只有十分钟",
        "跳过这个建议，明天演示记账工具，只有十分钟",
    ],
)
def test_l2_redirect_refusal_or_skip_leaves_goals_and_schedule_untouched(
    tmp_path: Path,
    message: str,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    _seed_db(db_path)
    before = _counts(db_path)
    learning = resolve_learning_context(
        db_path=db_path,
        goal_id="goal-993",
        study_thread_id="thread-993",
        snapshot_at=TIMESTAMP,
    )
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(
        title="993-change", conversation_id=f"conv-993-{abs(hash(message))}"
    )
    runtime = _scripted_runtime("按你当前的话处理。")
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=f"conv-993-{abs(hash(message))}",
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    prompt = build_prompt(runtime.start_requests[-1])
    assert message in prompt
    assert _counts(db_path) == before


def test_l2_no_background_replay_asks_one_first_question_without_writes(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)
    before = _counts(db_path)
    learning = resolve_learning_context(
        db_path=db_path, global_scope=True, snapshot_at=TIMESTAMP
    )
    decision = decide_from_learning_context(
        learning.to_wire(), learner_message=MESSAGE
    )
    assert decision.direction.goal_association == "no_goal"
    assert decision.question is not None
    rendered = render_prompt(
        user_input=MESSAGE, learning_context=learning.to_wire()
    )
    assert rendered.count("只问这一个问题") == 1
    assert decision.question in rendered
    assert _counts(db_path) == before
