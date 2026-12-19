"""#1008: let the learner plan and verify a table-tidying step.

L1 pins the deterministic learner-plan owner: the learner proposes one step and
its completion criteria first, chooses the verification method, reviews and
decides the next step; support is offered only after the learner is stuck and
reuses current feedback; direct demonstration, refusal to review and a mid-way
change of mind stay available; comparable-task help records are compared only
when the data supports it and never claim learning gain from fewer interactions;
the learner's plan is kept apart from #152 Agent Todo and formal goals.
L2 replays the same path through real thread checkpoints, the learning-context
resolver, prompt rendering and conversation-run entry on controlled synthetic
data. No real files are read, no code runs, no provider is called; L3 and real
desktop remain NOT RUN.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import study_thread_service
from app.services.agent import learning_context
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text
from app.services.agent.learner_plan import (
    comparable_help_records_from_sources,
    render_learner_plan,
)
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import build_prompt
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.teaching import TeachingMode
from app.services.agent.teaching_decision import (
    ComparableHelpRecordFact,
    GoalFact,
    HelpRecordStatus,
    LearnerPlanPhase,
    PracticeAttemptFact,
    TeachingSituation,
    decide_from_learning_context,
    decide_teaching,
    render_teaching_decision,
)
from app.services.agent_store_sqlite import build_store
from app.storage import database, init_database
from tests.agent_support import default_profile, make_services

TASK = "整理测试表格：删除重复行与空列"
THREAD = "整理一份测试表格"
MIGRATION = "上次的文件分类做完了，这次迁移到表格整理。"
STEP = "我先做一步：把表头的空列删掉。完成标准是：每个保留的列都有表头名。"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
DOCUMENT_ID = "doc-1008"
UNIT_ID = "unit-1008"
REVISION = "rev-1008"
CHUNK_ID = "chunk-1008"
EXCERPT = "表格整理先删除空列和重复行，再核对每列的取值。"
COUNTED_TABLES = (
    "goals",
    "goal_versions",
    "plan_revisions",
    "plan_tasks",
    "answer_attempts",
    "weakness_items",
    "fsrs_cards",
    "fsrs_review_history",
    "release_review_attempts",
    "review_schedules",
    "review_session_responses",
    "review_response_feedback",
    "review_tasks",
    "learning_observations",
    "study_thread_challenges",
    "agent_actions",
)
PATH_CODE = "\n".join(
    [
        "for name in files:",
        "    ext = os.path.splitext(name)[1]",
        '    target = os.path.join(out_dir, "all")',
        '    shutil.move(os.path.join(src_dir, name), os.path.join(target, name))',
    ]
)
EXPECTED = "按扩展名分到 images、docs、others 三个目录"
SAME_DIR_OUTPUT = "分类结果：a.txt、b.pdf、c.jpg 全部落入同一目录 out/all"


def _situation(message: str, **kwargs: object) -> TeachingSituation:
    defaults: dict[str, object] = {
        "learner_message": message,
        "thread_task": TASK,
    }
    defaults.update(kwargs)
    return TeachingSituation(**defaults)  # type: ignore[arg-type]


def test_learner_step_and_criteria_come_first_without_coach_plan() -> None:
    decision = decide_teaching(
        _situation(
            STEP,
            history_learner_messages=(MIGRATION,),
        )
    )
    plan = decision.learner_plan
    assert plan.active is True
    assert plan.scenario == "表格整理"
    assert plan.migrated_from == "文件分类"
    assert plan.phase is LearnerPlanPhase.AWAITING_VERIFICATION
    assert plan.learner_step == "把表头的空列删掉"
    assert plan.learner_completion_criteria == "每个保留的列都有表头名"
    assert plan.learner_verification_method is None
    assert plan.step_from_learner is True
    assert plan.criteria_from_learner is True
    assert plan.verification_from_learner is False
    assert plan.stuck is False
    assert plan.support_offered == ()
    assert plan.support_requires_stuck is True
    assert plan.reuses_current_task is True
    assert plan.current_task == TASK
    assert plan.agent_todo_used is False
    assert plan.creates_agent_todo is False
    assert plan.creates_goal is False
    assert plan.creates_plan_task is False
    assert plan.writes_formal_evidence is False
    assert plan.advances_schedule is False
    assert plan.mastery_claimed is False
    assert plan.independence_claimed is False
    rendered = render_teaching_decision(decision)
    for marker in (
        "学习者自订计划",
        "表格整理",
        "从文件分类迁移",
        "只复用当轮与已有线程记录",
        "不创建 #152 Agent Todo",
        "不写入正式 Goal、plan_tasks 或持久化计划",
        "把表头的空列删掉",
        "每个保留的列都有表头名",
        "检验方法由学习者自己选",
        "不替选方法",
        "学习者未表示卡住",
        "不主动追加计划或步骤",
        "不写入正式 Evidence",
        "不改 FSRS 或复习排期",
        "不启动后台任务",
    ):
        assert marker in rendered, marker

    awaiting = decide_teaching(_situation("我准备好了，开始吧。"))
    assert awaiting.learner_plan.active is True
    assert awaiting.learner_plan.phase is LearnerPlanPhase.AWAITING_STEP
    assert awaiting.learner_plan.learner_step is None
    assert awaiting.learner_plan.support_offered == ()
    awaiting_render = render_teaching_decision(awaiting)
    assert "尚未由学习者提出一步" in awaiting_render
    assert "不替学习者制定计划" in awaiting_render
    assert "不代为规定完成标准" in awaiting_render

    no_criteria = decide_teaching(
        _situation("我先整理第一列，把重复的行合并")
    )
    plan = no_criteria.learner_plan
    assert plan.phase is LearnerPlanPhase.AWAITING_CRITERIA
    assert plan.learner_completion_criteria is None
    assert plan.criteria_from_learner is False
    assert plan.support_offered == ()
    no_criteria_render = render_teaching_decision(no_criteria)
    assert "缺少完成标准" in no_criteria_render
    assert "不代为规定完成标准" in no_criteria_render


def test_stuck_only_then_limited_support_and_reuses_current_feedback() -> None:
    stuck = decide_teaching(_situation(STEP + "我卡住了，不知道下一步怎么办。"))
    plan = stuck.learner_plan
    assert plan.stuck is True
    assert plan.phase is LearnerPlanPhase.STUCK
    assert 1 <= len(plan.support_offered) <= 2
    assert plan.writes_formal_evidence is False
    assert plan.advances_schedule is False
    rendered = render_teaching_decision(stuck)
    assert "卡住后才提供适量支持" in rendered
    assert "只给最小观察或方向提示" in rendered
    assert "不给完整计划、完整答案" in rendered
    assert "完整修复" not in rendered

    not_stuck = decide_teaching(_situation(STEP))
    assert not_stuck.learner_plan.support_offered == ()
    assert "学习者未表示卡住" in render_teaching_decision(not_stuck)

    blocked_message = (
        "我卡住了，不知道下一步怎么办\n\n【选中的一步】\n"
        + PATH_CODE
        + "\n\n【预期结果】\n"
        + EXPECTED
        + "\n\n【实际结果】\n"
        + SAME_DIR_OUTPUT
    )
    blocked = decide_teaching(
        TeachingSituation(
            learner_message=blocked_message,
            thread_task="从文件分类迁移到表格整理",
            practice_attempts=(
                PracticeAttemptFact(
                    version="2",
                    code=PATH_CODE,
                    expected=EXPECTED,
                    output=SAME_DIR_OUTPUT,
                ),
            ),
            practice_confirmed_version="2",
            practice_version_label="笔记修订",
        )
    )
    assert blocked.practice_blockage.active is True
    assert blocked.learner_plan.stuck is True
    assert blocked.practice_blockage.observation_prompt
    observation = blocked.practice_blockage.observation_prompt
    assert observation in blocked.learner_plan.support_offered
    assert "先观察实际扩展名" in "\n".join(blocked.learner_plan.support_offered)


def test_direct_demonstration_review_refusal_and_redirect_are_preserved() -> None:
    demo = decide_teaching(
        _situation("别让我自己想了，直接示范一遍怎么整理这个表格")
    )
    plan = demo.learner_plan
    assert plan.demonstration_requested is True
    assert plan.demonstration_allowed is True
    assert plan.phase is LearnerPlanPhase.DEMONSTRATION
    assert plan.support_offered == ()
    demo_render = render_teaching_decision(demo)
    assert "直接示范（按学习者当前要求）" in demo_render
    assert "不代替学习者操作" in demo_render
    assert "不宣称独立掌握" in demo_render
    assert "不写入正式 Evidence" in demo_render

    refused = decide_teaching(
        _situation(
            "不用复盘，我先做一步：先去重重复行。完成标准是每个客户只留一行。"
        )
    )
    plan = refused.learner_plan
    assert plan.review_refused is True
    assert plan.review_requested is False
    assert plan.phase is not LearnerPlanPhase.REVIEW
    assert plan.learner_step == "先去重重复行"
    assert plan.learner_completion_criteria == "每个客户只留一行"
    refused_render = render_teaching_decision(refused)
    assert "按学习者要求跳过复盘" in refused_render
    assert "不强迫复盘" in refused_render
    assert "可比任务帮助记录比较" not in refused_render

    old_plan = (
        "【我的一步】把表头的空列删掉\n"
        "【完成标准】每个保留的列都有表头名\n"
        "【检验方法】核对每列的行数"
    )
    redirected = decide_teaching(
        _situation(
            "算了，改成先去重重复行，完成标准是每个客户只留一行",
            history_learner_messages=(old_plan,),
        )
    )
    plan = redirected.learner_plan
    assert plan.redirected is True
    assert plan.previous_step == "把表头的空列删掉"
    assert plan.learner_step == "先去重重复行"
    assert plan.learner_completion_criteria == "每个客户只留一行"
    assert plan.learner_verification_method is None
    assert plan.verification_from_learner is False
    redirected_render = render_teaching_decision(redirected)
    assert "中途改口" in redirected_render
    assert "把表头的空列删掉" in redirected_render
    assert "不静默沿用旧计划或旧标准" in redirected_render
    assert "先去重重复行" in redirected_render


def test_learner_verification_review_and_next_step() -> None:
    records = (
        "【我的一步】把表头的空列删掉\n"
        "【完成标准】每个保留的列都有表头名"
    )
    verified = decide_teaching(
        _situation(
            "我自己核对每列的行数和空值数来检验",
            history_learner_messages=(records,),
        )
    )
    plan = verified.learner_plan
    assert plan.phase is LearnerPlanPhase.READY
    assert plan.learner_verification_method == "每列的行数和空值数"
    assert plan.verification_from_learner is True
    assert plan.step_from_learner is True
    assert plan.criteria_from_learner is True
    verified_render = render_teaching_decision(verified)
    assert "学习者选择的检验方法：每列的行数和空值数" in verified_render
    assert "学习者未表示卡住" in verified_render

    reviewed = decide_teaching(
        _situation(
            "帮我复盘这步，下一步我打算按客户分组检查重复",
            history_learner_messages=(records,),
        )
    )
    plan = reviewed.learner_plan
    assert plan.phase is LearnerPlanPhase.REVIEW
    assert plan.review_requested is True
    assert plan.review_refused is False
    assert plan.next_step_from_learner is True
    assert plan.learner_next_step == "按客户分组检查重复"
    assert plan.learner_step == "把表头的空列删掉"
    reviewed_render = render_teaching_decision(reviewed)
    assert "复盘只引用已有真实记录与上面的完成标准" in reviewed_render
    assert "下一步（由学习者决定）：按客户分组检查重复" in reviewed_render
    assert "不自动安排下一任务或持久化计划" in reviewed_render
    assert "不写入正式 Evidence" in reviewed_render

    no_next = decide_teaching(
        _situation(
            "帮我复盘这步",
            history_learner_messages=(records,),
        )
    )
    plan = no_next.learner_plan
    assert plan.phase is LearnerPlanPhase.REVIEW
    assert plan.learner_next_step is None
    assert plan.next_step_from_learner is False
    no_next_render = render_teaching_decision(no_next)
    assert "下一步由学习者自己决定" in no_next_render
    assert "不自动安排下一任务或持久化计划" in no_next_render


def test_comparable_help_records_compare_only_with_enough_data() -> None:
    full = decide_teaching(
        _situation(
            "帮我复盘这步",
            history_learner_messages=(STEP,),
            comparable_help_records=(
                ComparableHelpRecordFact(
                    task="表格整理",
                    same_kind=True,
                    help_level="定向提示",
                    outcome="完成",
                    interactions=1,
                ),
                ComparableHelpRecordFact(
                    task="文件分类",
                    same_kind=True,
                    help_level="完整示范",
                    outcome="完成",
                    interactions=5,
                ),
            ),
        )
    )
    comparison = full.learner_plan.help_comparison
    assert comparison.reviewed is True
    assert comparison.comparable_task_count == 2
    assert comparison.insufficient_data is False
    assert comparison.excluded_tasks == ()
    assert comparison.unknown_fields == ()
    assert comparison.interaction_reduced_claimed_gain is False
    assert comparison.learning_gain_claimed is False
    assert comparison.formal_evidence_claimed is False
    statuses = {entry.task: entry.status for entry in comparison.entries}
    assert statuses == {
        "表格整理": HelpRecordStatus.EVIDENCE,
        "文件分类": HelpRecordStatus.EVIDENCE,
    }
    assert comparison.limitation
    assert "不因交互次数更少" in comparison.limitation
    rendered = render_teaching_decision(full)
    for marker in (
        "可比任务帮助记录比较",
        "帮助记录｜表格整理",
        "帮助记录｜文件分类",
        "定向提示",
        "完整示范",
        "交互次数：1",
        "交互次数：5",
        "不以交互次数减少或单次表现断言学习效果提升",
        "不据帮助记录宣称掌握",
        "真实学习成效仍缺独立证据",
    ):
        assert marker in rendered, marker

    missing = decide_teaching(
        _situation(
            "帮我复盘这步",
            history_learner_messages=(STEP,),
            comparable_help_records=(
                ComparableHelpRecordFact(
                    task="表格整理",
                    same_kind=True,
                    help_level="定向提示",
                    outcome=None,
                    interactions=None,
                ),
                ComparableHelpRecordFact(
                    task="文件分类",
                    same_kind=None,
                    help_level="完整示范",
                    outcome="完成",
                    interactions=5,
                ),
                ComparableHelpRecordFact(
                    task="照片归档",
                    same_kind=False,
                    help_level="完整示范",
                    outcome="完成",
                    interactions=2,
                ),
            ),
        )
    )
    comparison = missing.learner_plan.help_comparison
    assert comparison.comparable_task_count == 0
    assert comparison.insufficient_data is True
    assert comparison.excluded_tasks == ("照片归档",)
    assert "任务可比性" in comparison.unknown_fields
    assert "结果" in comparison.unknown_fields
    assert "交互次数" in comparison.unknown_fields
    assert comparison.interaction_reduced_claimed_gain is False
    assert comparison.learning_gain_claimed is False
    assert comparison.formal_evidence_claimed is False
    statuses = [entry.status for entry in comparison.entries]
    assert statuses == [HelpRecordStatus.UNKNOWN, HelpRecordStatus.UNKNOWN]
    assert comparison.limitation
    assert (
        "缺少可比任务" in comparison.limitation
        or "资料不足" in comparison.limitation
    )
    missing_render = render_teaching_decision(missing)
    assert "资料不足" in missing_render
    assert "保留未知" in missing_render
    assert "未知字段" in missing_render
    assert "不可比任务：照片归档" in missing_render
    assert "保留未知" in missing_render
    assert "断言学习效果提升" in missing_render

    incomplete = decide_teaching(
        _situation(
            "帮我复盘这步",
            history_learner_messages=(STEP,),
            comparable_help_records=(
                ComparableHelpRecordFact(
                    task="表格整理",
                    same_kind=True,
                    help_level="定向提示",
                    outcome=None,
                    interactions=None,
                ),
                ComparableHelpRecordFact(
                    task="文件分类",
                    same_kind=True,
                    help_level=None,
                    outcome="完成",
                    interactions=3,
                ),
            ),
        )
    )
    incomplete_comparison = incomplete.learner_plan.help_comparison
    assert incomplete_comparison.comparable_task_count == 0
    assert incomplete_comparison.insufficient_data is True
    assert "资料不足" in render_teaching_decision(incomplete)

    empty = decide_teaching(_situation("帮我复盘这步"))
    assert empty.learner_plan.help_comparison.comparable_task_count == 0
    assert empty.learner_plan.help_comparison.insufficient_data is True
    assert empty.learner_plan.help_comparison.learning_gain_claimed is False
    assert empty.learner_plan.help_comparison.limitation
    assert "资料不足" in render_teaching_decision(empty)


def test_goal_separation_unrelated_task_and_pause() -> None:
    with_goal = decide_teaching(
        _situation(
            STEP,
            goals=(GoalFact(name="通过考试", deadline="2026-12-31"),),
        )
    )
    plan = with_goal.learner_plan
    assert plan.active is True
    assert plan.formal_goal_relationship == "unconfirmed"
    assert plan.formal_goals == ("通过考试",)
    assert plan.creates_goal is False
    assert plan.creates_plan_task is False
    assert plan.creates_agent_todo is False
    assert plan.agent_todo_used is False
    rendered = render_teaching_decision(with_goal)
    assert "已保存正式目标：通过考试" in rendered
    assert "关联未确认" in rendered
    assert "不把学习者计划写成 Goal 或 Agent Todo" in rendered

    unrelated = decide_teaching(
        TeachingSituation(
            learner_message="我先做一步：查一下 DNS 解析流程。",
            thread_task="讲清 DNS 解析流程",
        )
    )
    assert unrelated.learner_plan.active is False
    assert render_learner_plan(unrelated.learner_plan) == []
    assert "学习者自订计划" not in render_teaching_decision(unrelated)

    paused = decide_teaching(_situation("先暂停一下。"))
    assert paused.control.intent.value == "pause_or_stop"
    assert paused.learner_plan.active is False
    assert render_learner_plan(paused.learner_plan) == []
    assert "学习者自订计划" not in render_teaching_decision(paused)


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


def _seed_database(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    init_database(db_path)
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (
                DOCUMENT_ID,
                "表格整理练习",
                "table.md",
                "/tmp/table.md",
                TIMESTAMP,
                TIMESTAMP,
                REVISION,
            ),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,'[]','[]',?,?, 'active',?,?)",
            (
                UNIT_ID,
                DOCUMENT_ID,
                "表格整理",
                "摘要",
                json.dumps([{"chunkId": CHUNK_ID}], ensure_ascii=False),
                REVISION,
                TIMESTAMP,
                TIMESTAMP,
            ),
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?,?,1,1,?,?,10,?)",
            (CHUNK_ID, DOCUMENT_ID, "表格整理", EXCERPT, TIMESTAMP),
        )
        conn.commit()

    def fake_reading(document_id: str, unit_id: str, *, db_path: object) -> dict:
        _ = db_path
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": REVISION,
            "documentTitle": "表格整理练习",
            "unitTitle": "表格整理",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": EXCERPT, "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )
    return db_path


@pytest.fixture()
def l2_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return _seed_database(tmp_path / "index" / "zhifan.sqlite3", monkeypatch)


def _seed_table_thread(db_path: Path) -> None:
    study_thread_service.create_thread(
        db_path=db_path,
        problem_statement=THREAD,
        idempotency_key="thread-1008-create",
        title="表格整理",
        thread_id="thread-1008",
        source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
    )
    quotes = (
        (
            "【我的一步】把表头的空列删掉\n【完成标准】每个保留的列都有表头名",
            "学习者提出自己的一步与完成标准",
        ),
        (
            "【检验方法】我自己核对每列的行数和空值数",
            "学习者选择检验方法",
        ),
        (
            "【帮助记录】\n任务：表格整理\n同类：是\n帮助：定向提示\n结果：完成\n交互：1\n"
            "【帮助记录】\n任务：文件分类\n同类：是\n帮助：完整示范\n结果：完成\n交互：5",
            "学习者记录可比任务帮助",
        ),
    )
    for index, (quote, summary) in enumerate(quotes, start=1):
        bundle = study_thread_service.get_thread_bundle(
            "thread-1008", db_path=db_path
        )
        study_thread_service.append_checkpoint(
            "thread-1008",
            db_path=db_path,
            idempotency_key=f"thread-1008-checkpoint-{index}",
            expected_thread_revision=bundle["thread"]["revision"],
            entry_kind="learning_record",
            learner_quote=quote,
            checkpoint_summary=summary,
        )


def _scripted_runtime(reply: str) -> FakeRuntime:
    return FakeRuntime(
        script=(scripted_text(reply),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=reply
        ),
    )


def test_l2_learner_plan_reaches_real_prompt_without_any_state_writes(
    l2_database: Path,
) -> None:
    db_path = l2_database
    _seed_table_thread(db_path)
    learning = resolve_learning_context(
        db_path=db_path,
        study_thread_id="thread-1008",
        snapshot_at=TIMESTAMP,
    )
    assert learning.thread is not None

    stuck_message = "我卡住了，不知道下一步怎么办。"
    decision = decide_from_learning_context(
        learning.to_wire(), learner_message=stuck_message
    )
    plan = decision.learner_plan
    assert plan.active is True
    assert plan.scenario == "表格整理"
    assert plan.migrated_from == "文件分类"
    assert plan.learner_step == "把表头的空列删掉"
    assert plan.learner_completion_criteria == "每个保留的列都有表头名"
    assert plan.learner_verification_method == "我自己核对每列的行数和空值数"
    assert plan.stuck is True
    assert plan.phase is LearnerPlanPhase.STUCK
    assert 1 <= len(plan.support_offered) <= 2
    comparison = plan.help_comparison
    assert comparison.comparable_task_count == 2
    assert comparison.insufficient_data is False
    assert comparison.learning_gain_claimed is False
    assert comparison.interaction_reduced_claimed_gain is False
    assert plan.creates_goal is False
    assert plan.creates_plan_task is False
    assert plan.creates_agent_todo is False
    assert plan.writes_formal_evidence is False
    assert plan.advances_schedule is False

    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(
        title="conv-1008-plan", conversation_id="conv-1008-plan"
    )
    before = _counts(db_path)
    runs = (
        (stuck_message, "按学习者自订计划与最小支持回应。"),
        (
            "我自己核对每列的行数和空值数来检验，帮我复盘这步，"
            "下一步我打算按客户分组检查重复",
            "按学习者选择的检验方法复盘，下一步由学习者决定。",
        ),
        (
            "算了，改成先去重重复行，完成标准是每个客户只留一行",
            "按学习者改口后的新一步回应。",
        ),
        (
            "不用复盘，直接示范一遍怎么整理这个表格",
            "按学习者要求直接示范必要一步。",
        ),
    )
    for user_text, reply in runs:
        runtime = _scripted_runtime(reply)
        start_conversation_run(
            services=services,
            adapter=runtime,
            conversation_id="conv-1008-plan",
            user_input=user_text,
            teaching_mode=TeachingMode.GUIDED.value,
            learning=learning,
        )
        prompt = build_prompt(runtime.start_requests[-1])
        assert "学习者自订计划" in prompt
        assert "不创建 #152 Agent Todo" in prompt
        assert "不写入正式 Evidence" in prompt
        assert "不改 FSRS 或复习排期" in prompt
        if user_text == stuck_message:
            for marker in (
                "把表头的空列删掉",
                "每个保留的列都有表头名",
                "每列的行数和空值数",
                "卡住后才提供适量支持",
                "只给最小观察或方向提示",
                "帮助记录｜表格整理",
                "帮助记录｜文件分类",
                "完整示范",
                "不以交互次数减少或单次表现断言学习效果提升",
                "真实学习成效仍缺独立证据",
            ):
                assert marker in prompt, marker
        if (
            "复盘" in user_text
            and "不用复盘" not in user_text
            and "直接示范" not in user_text
        ):
            assert "下一步（由学习者决定）：按客户分组检查重复" in prompt
        if "改成先去重重复行" in user_text:
            assert "中途改口" in prompt
            assert "把表头的空列删掉" in prompt
            assert "先去重重复行" in prompt
            assert "每个客户只留一行" in prompt
        if "直接示范一遍" in user_text:
            assert "按学习者要求跳过复盘" in prompt
            assert "直接示范（按学习者当前要求）" in prompt
            assert "不代替学习者操作" in prompt
    assert _counts(db_path) == before


def test_l2_insufficient_comparable_records_keep_unknown(
    l2_database: Path,
) -> None:
    db_path = l2_database
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement=THREAD,
        idempotency_key="thread-1008-minimal-create",
        title="表格整理",
        thread_id="thread-1008-minimal",
        source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
    )
    thread = created["bundle"]["thread"]
    study_thread_service.append_checkpoint(
        "thread-1008-minimal",
        db_path=db_path,
        idempotency_key="thread-1008-minimal-step",
        expected_thread_revision=thread["revision"],
        entry_kind="learning_record",
        learner_quote="【我的一步】把表头的空列删掉\n【完成标准】每个保留的列都有表头名",
        checkpoint_summary="学习者提出自己的一步与完成标准",
    )
    learning = resolve_learning_context(
        db_path=db_path,
        study_thread_id="thread-1008-minimal",
        snapshot_at=TIMESTAMP,
    )
    before = _counts(db_path)
    decision = decide_from_learning_context(
        learning.to_wire(),
        learner_message="帮我复盘这步",
    )
    plan = decision.learner_plan
    assert plan.active is True
    assert plan.help_comparison.comparable_task_count == 0
    assert plan.help_comparison.insufficient_data is True
    assert plan.help_comparison.learning_gain_claimed is False
    assert plan.help_comparison.interaction_reduced_claimed_gain is False
    assert plan.learner_verification_method is None
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(
        title="conv-1008-minimal", conversation_id="conv-1008-minimal"
    )
    runtime = _scripted_runtime("按复盘决策回应，不虚构帮助记录。")
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id="conv-1008-minimal",
        user_input="帮我复盘这步",
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    prompt = build_prompt(runtime.start_requests[-1])
    assert "可比任务记录：0 条；资料不足，保留未知" in prompt
    assert "缺少可比任务的帮助记录，保留未知" in prompt
    assert "不以交互次数减少或单次表现断言学习效果提升" in prompt
    assert "下一步由学习者自己决定" in prompt
    assert _counts(db_path) == before


def test_help_record_parser_reads_structured_thread_records() -> None:
    records = comparable_help_records_from_sources(
        history_learner_messages=(
            "【帮助记录】\n任务：文件分类\n同类：是\n帮助：完整示范\n结果：完成\n交互：5",
        ),
        thread_recorded_steps=(
            "【帮助记录】\n任务：表格整理\n同类：是\n帮助：定向提示\n结果：完成\n交互：1",
        ),
        learner_message="",
    )
    assert [(record.task, record.same_kind) for record in records] == [
        ("文件分类", True),
        ("表格整理", True),
    ]
    assert records[0].help_level == "完整示范"
    assert records[1].interactions == 1
