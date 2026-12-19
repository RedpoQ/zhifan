"""#1005: reuse practice guidance for math derivations and spreadsheet formulas.

L1 pins the deterministic owners for two controlled journeys: math locates the
first invalid equality and separates a legal transformation from a lost
condition, while spreadsheet formulas compare expected and sample output and
separate a reference offset from a data-type error. Both help only the selected
step, report insufficient data, keep a next independent attempt after a local
fix, read back help history without treating restatement as independent
performance and never write learning facts or schedules. L2 replays correction,
a new context and insufficient data through real study-thread revisions,
learning context, prompt rendering and conversation-run entry on controlled
synthetic data. Shared behavior with the programming journey is the #1001-#1004
practice start/submission/blockage/transfer chain and the same read-only,
no-mastery, no-schedule boundaries; limitations are text-level rules for
controlled samples, not a symbolic algebra engine or a real spreadsheet
application. No real files are read, no external software runs, no provider is
called; L3 real model quality and desktop acceptance remain NOT RUN.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import note_service, study_thread_service
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import build_prompt
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.teaching import TeachingMode
from app.services.agent.teaching_decision import (
    PracticeAttemptFact,
    PracticeBlockageOutcome,
    PracticeBlockerCause,
    RecordEvidenceStatus,
    TeachingSituation,
    TransferRecordKind,
    decide_from_learning_context,
    decide_teaching,
    render_teaching_decision,
)
from app.services.agent.transfer_verification import render_transfer_verification
from app.services.agent_store_sqlite import build_store
from app.storage import database
from app.storage.database import init_database
from tests.agent_support import default_profile, make_services

MATH_THREAD = "数学推导练习：解方程 x^2 = 2x"
MATH_EXPECTED = "x = 0 或 x = 2"
MATH_WRONG = "1. x^2 = 2x\n2. 两边同除以 x：x = 2"
MATH_DIVIDE_STEP = "两边同除以 x：x = 2"
MATH_INVALID = "1. 2x + 1 = 7\n2. 2x = 8\n3. x = 4"
MATH_LEGAL = "1. 2x + 1 = 7\n2. 2x = 6\n3. x = 3"
MATH_FIXED = "1. x^2 = 2x\n2. x^2 - 2x = 0\n3. x(x - 2) = 0\n4. x = 0 或 x = 2"
EXCEL_THREAD = "Excel 公式练习：匿名表金额列填充"
EXCEL_CODE = (
    "匿名表：A2=甲, B2=2, C2=15, D2=30, A3=乙, B3=3, C3=12, D3=36\n"
    "选中步骤：D3: =B2*C2"
)
EXCEL_FIXED_CODE = EXCEL_CODE.replace("=B2*C2", "=B3*C3")
EXCEL_TYPE_CODE = EXCEL_CODE.replace("B3=3", "B3=3件").replace(
    "=B2*C2", "=B3*C3"
)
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


def _attempt(
    code: str | None,
    expected: str | None,
    output: str | None,
    *,
    version: str | None = "2",
) -> PracticeAttemptFact:
    return PracticeAttemptFact(
        version=version,
        code=code,
        expected=expected,
        output=output,
    )


def _situation(
    thread_task: str,
    learner_message: str,
    attempts: tuple[PracticeAttemptFact, ...],
    *,
    confirmed_version: str | None = "2",
    **kwargs: object,
) -> TeachingSituation:
    defaults: dict[str, object] = {
        "learner_message": learner_message,
        "thread_task": thread_task,
        "practice_attempts": attempts,
        "practice_confirmed_version": confirmed_version,
    }
    defaults.update(kwargs)
    return TeachingSituation(**defaults)  # type: ignore[arg-type]


def test_math_separates_legal_transformation_from_lost_condition() -> None:
    legal = decide_teaching(
        _situation(
            MATH_THREAD,
            "这一步是合法变形吗？",
            (_attempt(MATH_LEGAL, "x = 3", "x = 3"),),
        )
    )
    assert legal.practice_start.domain.value == "math_derivation"
    assert legal.practice_blockage.active is True
    assert legal.practice_blockage.cause is PracticeBlockerCause.NONE
    assert legal.practice_blockage.outcome is PracticeBlockageOutcome.VERIFIED
    assert legal.practice_blockage.mastery_claimed is False
    legal_render = render_teaching_decision(legal)
    assert "变形核对：属于合法变形" in legal_render
    assert "卡点判断：丢失条件" not in legal_render
    assert "卡点判断：首个不成立的等式" not in legal_render

    lost = decide_teaching(
        _situation(
            MATH_THREAD,
            "这一步错在哪？",
            (_attempt(MATH_WRONG, MATH_EXPECTED, "x = 2"),),
            practice_hint_history=("此前提示：先检查第 2 行（未核实）",),
        )
    )
    blockage = lost.practice_blockage
    assert blockage.cause is PracticeBlockerCause.MATH_LOST_CONDITION
    assert blockage.outcome is PracticeBlockageOutcome.BLOCKED
    assert blockage.blockage_cause is not None
    assert blockage.blockage_cause.value == "execution"
    assert blockage.suspected_step == "第 2 行：x = 2"
    assert blockage.observation_prompt and "第 2 行" in blockage.observation_prompt
    assert blockage.observation_prompt and "上一步" in blockage.observation_prompt
    assert "条件" in "；".join(blockage.evidence)
    assert blockage.code_execution_claimed is False
    assert blockage.independence_claimed is False
    assert blockage.mastery_claimed is False
    rendered = render_teaching_decision(lost)
    for marker in (
        "实践卡点（数学推导",
        "卡点判断：丢失条件",
        "具体步骤：第 2 行：x = 2",
        "先观察：",
        "定向提示：",
        "提示历史：",
        "不据此宣称独立表现或掌握",
        "不贴整段修复",
        "未执行代码或外部软件",
        "不写入正式学习记录、证据或排期",
        "不新建数学或 Excel 专用状态",
    ):
        assert marker in rendered, marker
    assert "完整修复（" not in rendered
    assert "第 3 行" not in rendered

    selected_step = decide_teaching(
        _situation(
            MATH_THREAD,
            "帮我看看这一步",
            (_attempt(MATH_DIVIDE_STEP, MATH_EXPECTED, "x = 2"),),
        )
    )
    assert (
        selected_step.practice_blockage.cause
        is PracticeBlockerCause.MATH_LOST_CONDITION
    )
    assert selected_step.practice_blockage.suspected_step == (
        "第 1 行：x = 2"
    )
    assert "原始结果" not in render_teaching_decision(selected_step)


def test_math_first_invalid_equality_is_the_first_bad_line_and_hint_withholds() -> None:
    decision = decide_teaching(
        _situation(
            MATH_THREAD,
            "别直接告诉我答案，给个提示。",
            (_attempt(MATH_INVALID, "x = 3", "x = 4"),),
        )
    )
    blockage = decision.practice_blockage
    assert decision.control.intent.value == "hint_only"
    assert blockage.cause is PracticeBlockerCause.MATH_INVALID_EQUALITY
    assert blockage.outcome is PracticeBlockageOutcome.BLOCKED
    assert blockage.suspected_step == "第 2 行：2x = 8"
    assert "第 3 行" not in (blockage.suspected_step or "")
    assert "第 3 行" not in render_teaching_decision(decision)
    assert blockage.hint_only_requested is True
    assert blockage.withhold_full_fix is True
    rendered = render_teaching_decision(decision)
    for marker in (
        "卡点判断：首个不成立的等式",
        "具体步骤：第 2 行：2x = 8",
        "仅给提示",
        "不贴整段修复",
        "不贴完整修复或完整结果",
    ):
        assert marker in rendered, marker
    assert "完整修复（当前明确要求）" not in rendered

    insufficient = decide_teaching(
        _situation(
            MATH_THREAD,
            "帮我看看对不对",
            (_attempt("x = 2", MATH_EXPECTED, "x = 2"),),
        )
    )
    gap = insufficient.practice_blockage
    assert gap.outcome is PracticeBlockageOutcome.INSUFFICIENT_EVIDENCE
    assert gap.cause is PracticeBlockerCause.INSUFFICIENT_EVIDENCE
    assert "上一步等式" in "；".join(gap.missing_evidence)
    assert gap.suspected_step is None
    gap_render = render_teaching_decision(insufficient)
    assert "卡点判断：证据不足" in gap_render
    assert "卡点判断：丢失条件" not in gap_render
    assert "卡点判断：首个不成立的等式" not in gap_render
    assert "缺少证据：上一步等式" in gap_render


def test_excel_separates_reference_offset_from_data_type_and_legal_formula() -> None:
    legal = decide_teaching(
        _situation(
            EXCEL_THREAD,
            "帮我核对这个公式",
            (_attempt(EXCEL_FIXED_CODE, "36", "36"),),
        )
    )
    assert legal.practice_start.domain.value == "excel_formula"
    assert legal.practice_blockage.cause is PracticeBlockerCause.NONE
    assert legal.practice_blockage.outcome is PracticeBlockageOutcome.VERIFIED
    legal_render = render_teaching_decision(legal)
    assert "公式核对：与匿名表核算和样例输出一致" in legal_render
    assert "卡点判断：引用偏移" not in legal_render
    assert "卡点判断：数据类型" not in legal_render

    offset = decide_teaching(
        _situation(
            EXCEL_THREAD,
            "别直接告诉我答案，给个提示。",
            (_attempt(EXCEL_CODE, "36", "30"),),
        )
    )
    offset_blockage = offset.practice_blockage
    assert offset.control.intent.value == "hint_only"
    assert (
        offset_blockage.cause is PracticeBlockerCause.EXCEL_REFERENCE_OFFSET
    )
    assert offset_blockage.outcome is PracticeBlockageOutcome.BLOCKED
    assert offset_blockage.suspected_step == "D3：=B2*C2"
    assert "第 3 行" in "；".join(offset_blockage.evidence)
    assert "第 2 行" in "；".join(offset_blockage.evidence)
    assert offset_blockage.observation_prompt
    assert "第 3 行" in offset_blockage.observation_prompt
    assert "$" in offset_blockage.observation_prompt
    assert offset_blockage.hint_only_requested is True
    assert offset_blockage.withhold_full_fix is True
    offset_render = render_teaching_decision(offset)
    for marker in (
        "实践卡点（Excel 公式",
        "预期样例输出：36",
        "实际样例输出：30",
        "卡点判断：引用偏移",
        "具体步骤：D3：=B2*C2",
        "仅给提示",
        "不贴整段修复",
        "未执行代码或外部软件",
        "不写入正式学习记录、证据或排期",
        "不新建数学或 Excel 专用状态",
    ):
        assert marker in offset_render, marker
    assert "完整修复（当前明确要求）" not in offset_render

    absolute = decide_teaching(
        _situation(
            EXCEL_THREAD,
            "复制后为什么还是 30？",
            (
                _attempt(
                    EXCEL_CODE.replace("=B2*C2", "=$B$2*$C$2"),
                    "36",
                    "30",
                ),
            ),
        )
    )
    assert (
        absolute.practice_blockage.cause
        is PracticeBlockerCause.EXCEL_REFERENCE_OFFSET
    )
    assert "$" in render_teaching_decision(absolute)

    data_type = decide_teaching(
        _situation(
            EXCEL_THREAD,
            "公式返回错误，帮我看看",
            (_attempt(EXCEL_TYPE_CODE, "36", "#VALUE!"),),
        )
    )
    type_blockage = data_type.practice_blockage
    assert type_blockage.cause is PracticeBlockerCause.EXCEL_DATA_TYPE
    assert type_blockage.outcome is PracticeBlockageOutcome.BLOCKED
    assert type_blockage.cause is not offset_blockage.cause
    assert type_blockage.suspected_step
    assert "B3" in type_blockage.suspected_step
    assert "3件" in type_blockage.suspected_step
    assert "数据类型错误" in "；".join(type_blockage.evidence)
    assert type_blockage.observation_prompt
    assert "B3" in type_blockage.observation_prompt
    type_render = render_teaching_decision(data_type)
    assert "卡点判断：数据类型" in type_render
    assert "卡点判断：引用偏移" not in type_render
    assert "数值" in type_render and "文本" in type_render
    assert "不贴整段修复" in type_render

    missing_table = decide_teaching(
        _situation(
            EXCEL_THREAD,
            "帮我看看公式",
            (
                _attempt(
                    "选中步骤：D3: =B3*C3",
                    "36",
                    "36",
                ),
            ),
        )
    )
    gap = missing_table.practice_blockage
    assert gap.outcome is PracticeBlockageOutcome.INSUFFICIENT_EVIDENCE
    assert gap.cause is PracticeBlockerCause.INSUFFICIENT_EVIDENCE
    assert "匿名表格" in "；".join(gap.missing_evidence)
    gap_render = render_teaching_decision(missing_table)
    assert "卡点判断：证据不足" in gap_render
    assert "卡点判断：引用偏移" not in gap_render
    assert "卡点判断：数据类型" not in gap_render


def test_each_subject_corrects_then_offers_a_new_context_and_reads_help() -> None:
    math = decide_teaching(
        _situation(
            MATH_THREAD,
            "我改好了，帮我复盘并换一个新情境。",
            (
                _attempt(MATH_WRONG, MATH_EXPECTED, "x = 2", version="1"),
                _attempt(
                    MATH_FIXED, MATH_EXPECTED, MATH_EXPECTED, version="2"
                ),
            ),
            practice_hint_history=(
                "此前提示：只检查第 2 行两边同时除以了什么（未核实）",
            ),
        )
    )
    math_blockage = math.practice_blockage
    assert math_blockage.outcome is PracticeBlockageOutcome.CORRECTED
    assert math_blockage.next_attempt_independent is True
    assert math_blockage.local_fix_only is True
    assert math_blockage.mastery_claimed is False
    assert math_blockage.compared_steps
    math_render = render_teaching_decision(math)
    assert "修正前后对比" in math_render
    assert "下一次独立尝试：换一个新的方程或不等式" in math_render
    assert "不将局部修好记为整项掌握" in math_render
    assert "提示历史：" in math_render
    transfer = math.transfer_verification
    assert transfer.active is True
    assert transfer.work_completed is True
    assert transfer.mastery_claimed is False
    assert transfer.schedule_advanced is False
    task = transfer.transfer_task
    assert task is not None
    assert task.scenario == "数学推导新情境"
    assert "x^2 = 5x" in task.task
    assert task.solution_exposed is False
    assert task.original_answer_exposed is False
    by_kind = {entry.kind: entry for entry in transfer.records}
    assert (
        by_kind[TransferRecordKind.INDEPENDENT].status
        is RecordEvidenceStatus.UNKNOWN
    )
    assert (
        by_kind[TransferRecordKind.HINT_CORRECTED].status
        is RecordEvidenceStatus.EVIDENCE
    )
    transfer_lines = "\n".join(render_transfer_verification(transfer))
    assert "数学推导新情境" in transfer_lines
    assert "提示后修正：有依据" in transfer_lines
    assert "独立尝试：未知" in transfer_lines
    assert "不能从项目/作品完成宣称掌握" in transfer_lines
    for banned in ("x = 0 或 x = 2", "x(x - 2)", "x^2 - 2x = 0"):
        assert banned not in transfer_lines

    excel = decide_teaching(
        _situation(
            EXCEL_THREAD,
            "我改好了，帮我复盘并换一个新情境。",
            (
                _attempt(EXCEL_CODE, "36", "30", version="1"),
                _attempt(EXCEL_FIXED_CODE, "36", "36", version="2"),
            ),
            practice_hint_history=(
                "此前提示：只检查 D3 的引用行号与目标行（未核实）",
            ),
        )
    )
    excel_blockage = excel.practice_blockage
    assert excel_blockage.outcome is PracticeBlockageOutcome.CORRECTED
    assert excel_blockage.next_attempt_independent is True
    assert excel_blockage.mastery_claimed is False
    excel_render = render_teaching_decision(excel)
    assert "下一次独立尝试：换一张匿名表或新的目标单元格" in excel_render
    assert "修正前后对比" in excel_render
    excel_transfer = excel.transfer_verification
    assert excel_transfer.active is True
    assert excel_transfer.work_completed is True
    excel_task = excel_transfer.transfer_task
    assert excel_task is not None
    assert excel_task.scenario == "Excel 公式新情境"
    assert "D4" in excel_task.task and "D5" in excel_task.task
    assert excel_task.solution_exposed is False
    assert excel_task.original_answer_exposed is False
    excel_lines = "\n".join(render_transfer_verification(excel_transfer))
    assert "独立尝试：未知" in excel_lines
    assert "提示后修正：有依据" in excel_lines
    assert "不能从项目/作品完成宣称掌握" in excel_lines
    for banned in ("=B2*C2", "=B3*C3", "D3：", "36", "30"):
        assert banned not in excel_lines

    restatement = decide_teaching(
        _situation(
            MATH_THREAD,
            "答案是 x = 0 或 x = 2，帮我复盘帮助情况。",
            (
                _attempt(MATH_WRONG, MATH_EXPECTED, "x = 2", version="1"),
                _attempt(
                    MATH_FIXED, MATH_EXPECTED, MATH_EXPECTED, version="2"
                ),
            ),
            practice_hint_history=("此前提示：先检查条件（未核实）",),
        )
    )
    restatement_transfer = restatement.transfer_verification
    assert restatement_transfer.active is True
    entries = {
        entry.kind: entry for entry in restatement_transfer.records
    }
    assert (
        entries[TransferRecordKind.INDEPENDENT].status
        is RecordEvidenceStatus.UNKNOWN
    )
    assert "复述" not in entries[TransferRecordKind.INDEPENDENT].basis
    assert restatement_transfer.mastery_claimed is False
    restatement_lines = "\n".join(
        render_transfer_verification(restatement_transfer)
    )
    assert "独立尝试：未知" in restatement_lines
    assert "不写正式证据、不改排期" in restatement_lines

    new_context = decide_teaching(
        _situation(
            MATH_THREAD,
            "新情境我自己做：x^2 = 3x",
            (
                _attempt(
                    "1. x^2 = 3x\n2. x^2 - 3x = 0\n3. x(x - 3) = 0\n"
                    "4. x = 0 或 x = 3",
                    "x = 0 或 x = 3",
                    "x = 0 或 x = 3",
                    version="3",
                ),
            ),
            confirmed_version="3",
        )
    )
    assert new_context.practice_blockage.cause is PracticeBlockerCause.NONE
    assert new_context.practice_blockage.mastery_claimed is False
    new_entries = {
        entry.kind: entry
        for entry in new_context.transfer_verification.records
    }
    assert (
        new_entries[TransferRecordKind.INDEPENDENT].status
        is RecordEvidenceStatus.UNKNOWN
    )


def test_unrelated_task_does_not_activate_subject_guidance() -> None:
    decision = decide_teaching(
        _situation(
            "讲清 DNS 解析流程",
            "所有文件都落在同一目录",
            (_attempt(MATH_WRONG, MATH_EXPECTED, "x = 2"),),
        )
    )
    assert decision.practice_start.active is False
    assert decision.practice_blockage.active is False
    assert decision.transfer_verification.active is False
    assert "实践卡点" not in render_teaching_decision(decision)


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


def _seed_thread(
    db_path: Path,
    *,
    thread_id: str,
    problem: str,
    title: str,
    quote: str,
):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement=problem,
        idempotency_key=f"{thread_id}-create",
        title=title,
        thread_id=thread_id,
    )
    thread = created["bundle"]["thread"]
    study_thread_service.append_checkpoint(
        thread_id,
        db_path=db_path,
        idempotency_key=f"{thread_id}-initial",
        expected_thread_revision=thread["revision"],
        entry_kind="learning_record",
        learner_quote=quote,
        checkpoint_summary="已记录当前步骤",
    )
    return study_thread_service.get_thread_bundle(thread_id, db_path=db_path)


def _bump_note_version(
    db_path: Path, *, thread_id: str, revision: int, text: str
) -> None:
    bundle = study_thread_service.get_thread_bundle(thread_id, db_path=db_path)
    thread = bundle["thread"]
    note = bundle["artifactNoteState"]["note"]
    study_thread_service.append_checkpoint(
        thread_id,
        db_path=db_path,
        idempotency_key=f"{thread_id}-v{revision}",
        expected_thread_revision=thread["revision"],
        entry_kind="correction",
        learner_quote=text,
        note={
            "confirmed": True,
            "expectedRevision": note["revision"],
            "appendMarkdown": text,
        },
    )
    assert (
        note_service.get_note(note["id"], db_path=db_path)["revision"]
        == revision
    )


def _marker_message(
    lead: str,
    *,
    version: str,
    code: str,
    expected: str,
    actual: str,
) -> str:
    return (
        f"{lead}\n\n【版本】\n{version}\n\n【选中的一步】\n{code}\n\n"
        f"【预期结果】\n{expected}\n\n【实际结果】\n{actual}"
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
    reply: str = "按当前步骤决策回应。",
) -> str:
    runtime = _scripted_runtime(reply)
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=conversation_id,
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    return build_prompt(runtime.start_requests[-1])


@pytest.mark.parametrize(
    ("thread_id", "problem", "title", "quote", "conversation"),
    [
        (
            "thread-1005-math",
            MATH_THREAD,
            "数学推导练习",
            "题目：解方程 x^2 = 2x",
            "conv-1005-math",
        ),
        (
            "thread-1005-excel",
            EXCEL_THREAD,
            "Excel 公式练习",
            "匿名表：B2=2, C2=15, B3=3, C3=12",
            "conv-1005-excel",
        ),
    ],
)
def test_l2_subject_journey_through_real_entry_without_writes(
    tmp_path: Path,
    thread_id: str,
    problem: str,
    title: str,
    quote: str,
    conversation: str,
) -> None:
    db_path = tmp_path / f"{thread_id}.sqlite3"
    _seed_thread(
        db_path,
        thread_id=thread_id,
        problem=problem,
        title=title,
        quote=quote,
    )
    before = _counts(db_path)
    learning_v1 = resolve_learning_context(
        db_path=db_path,
        study_thread_id=thread_id,
        snapshot_at=TIMESTAMP,
    )
    assert _counts(db_path) == before
    assert learning_v1.thread is not None
    assert learning_v1.stamp()["noteRevision"] == 1
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(title=conversation, conversation_id=conversation)

    if thread_id.endswith("math"):
        wrong_message = _marker_message(
            "别直接告诉我答案，给个提示。",
            version="1",
            code=MATH_WRONG,
            expected=MATH_EXPECTED,
            actual="x = 2",
        )
        fixed_message = _marker_message(
            "我改好了，检查这一版。",
            version="2",
            code=MATH_FIXED,
            expected=MATH_EXPECTED,
            actual=MATH_EXPECTED,
        )
        wrong_markers = (
            "实践卡点（数学推导",
            "确认版本：笔记修订 1",
            "卡点判断：丢失条件",
            "具体步骤：第 2 行：x = 2",
            "仅给提示",
            "不贴整段修复",
            "未执行代码或外部软件",
            "不写入正式学习记录、证据或排期",
        )
        fixed_markers = (
            "修正前后对比",
            "修正结果：",
            "下一次独立尝试：换一个新的方程或不等式",
            "不将局部修好记为整项掌握",
            "提示历史：",
            "未执行代码或外部软件",
        )
        transfer_markers = (
            "复盘与迁移",
            "数学推导新情境",
            "x^2 = 5x",
            "独立尝试：未知",
            "提示后修正：有依据",
            "不能从项目/作品完成宣称掌握",
            "不写正式证据、不改排期",
        )
    else:
        wrong_message = _marker_message(
            "别直接告诉我答案，给个提示。",
            version="1",
            code=EXCEL_CODE,
            expected="36",
            actual="30",
        )
        fixed_message = _marker_message(
            "我改好了，检查这一版。",
            version="2",
            code=EXCEL_FIXED_CODE,
            expected="36",
            actual="36",
        )
        wrong_markers = (
            "实践卡点（Excel 公式",
            "确认版本：笔记修订 1",
            "卡点判断：引用偏移",
            "具体步骤：D3：=B2*C2",
            "预期样例输出：36",
            "实际样例输出：30",
            "仅给提示",
            "不贴整段修复",
            "未执行代码或外部软件",
            "不写入正式学习记录、证据或排期",
        )
        fixed_markers = (
            "修正前后对比",
            "修正结果：",
            "下一次独立尝试：换一张匿名表或新的目标单元格",
            "不将局部修好记为整项掌握",
            "提示历史：",
            "未执行代码或外部软件",
        )
        transfer_markers = (
            "复盘与迁移",
            "Excel 公式新情境",
            "D4",
            "D5",
            "独立尝试：未知",
            "提示后修正：有依据",
            "不能从项目/作品完成宣称掌握",
            "不写正式证据、不改排期",
        )

    prompt_v1 = _run_entry_prompt(
        services,
        learning_v1,
        conversation_id=conversation,
        message=wrong_message,
        reply="提示：只检查当前步骤的等式或引用条件。",
    )
    for marker in wrong_markers:
        assert marker in prompt_v1, marker
    assert "完整修复（当前明确要求）" not in prompt_v1
    assert _counts(db_path) == before

    _bump_note_version(
        db_path,
        thread_id=thread_id,
        revision=2,
        text="保存第 2 版：按当前步骤修正。",
    )
    before = _counts(db_path)
    learning_v2 = resolve_learning_context(
        db_path=db_path,
        study_thread_id=thread_id,
        snapshot_at=TIMESTAMP,
    )
    assert learning_v2.stamp()["noteRevision"] == 2
    prompt_v2 = _run_entry_prompt(
        services,
        learning_v2,
        conversation_id=conversation,
        message=fixed_message,
        reply="这次当前步骤已核对通过。",
    )
    for marker in fixed_markers:
        assert marker in prompt_v2, marker
    assert "提示历史：" in prompt_v2
    assert "只检查当前步骤" in prompt_v2
    assert _counts(db_path) == before

    message_v3 = "我改好了，帮我复盘并换一个新情境。"
    decision_v3 = decide_from_learning_context(
        learning_v2.to_wire(),
        learner_message=message_v3,
        history=(
            {"role": "user", "content": wrong_message},
            {"role": "assistant", "content": "提示：只检查当前步骤的等式或引用条件。"},
            {"role": "user", "content": fixed_message},
            {"role": "assistant", "content": "这次当前步骤已核对通过。"},
        ),
    )
    assert decision_v3.practice_blockage.outcome is PracticeBlockageOutcome.CORRECTED
    assert decision_v3.practice_blockage.next_attempt_independent is True
    assert decision_v3.practice_blockage.mastery_claimed is False
    assert decision_v3.transfer_verification.active is True
    prompt_v3 = _run_entry_prompt(
        services,
        learning_v2,
        conversation_id=conversation,
        message=message_v3,
        reply="按复盘与迁移决策回应。",
    )
    for marker in transfer_markers:
        assert marker in prompt_v3, marker
    assert _counts(db_path) == before


def test_l2_insufficient_data_and_data_type_through_real_entry_without_writes(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "subject-insufficient.sqlite3"
    _seed_thread(
        db_path,
        thread_id="thread-1005-math-gap",
        problem=MATH_THREAD,
        title="数学推导练习",
        quote="题目：解方程 x^2 = 2x",
    )
    _seed_thread(
        db_path,
        thread_id="thread-1005-excel-type",
        problem=EXCEL_THREAD,
        title="Excel 公式练习",
        quote="匿名表：B2=2, C2=15, B3=3件, C3=12",
    )
    math_learning = resolve_learning_context(
        db_path=db_path,
        study_thread_id="thread-1005-math-gap",
        snapshot_at=TIMESTAMP,
    )
    excel_learning = resolve_learning_context(
        db_path=db_path,
        study_thread_id="thread-1005-excel-type",
        snapshot_at=TIMESTAMP,
    )
    before = _counts(db_path)
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(
        title="conv-1005-math-gap", conversation_id="conv-1005-math-gap"
    )
    services.conversations.create(
        title="conv-1005-excel-type", conversation_id="conv-1005-excel-type"
    )
    math_gap_prompt = _run_entry_prompt(
        services,
        math_learning,
        conversation_id="conv-1005-math-gap",
        message=_marker_message(
            "帮我看看对不对",
            version="1",
            code="x = 2",
            expected=MATH_EXPECTED,
            actual="x = 2",
        ),
    )
    for marker in (
        "确认版本：笔记修订 1",
        "卡点判断：证据不足",
        "缺少证据：上一步等式",
        "不凭单条等式猜测卡点",
    ):
        assert marker in math_gap_prompt, marker
    assert "卡点判断：丢失条件" not in math_gap_prompt
    assert "卡点判断：首个不成立的等式" not in math_gap_prompt
    assert _counts(db_path) == before

    excel_type_prompt = _run_entry_prompt(
        services,
        excel_learning,
        conversation_id="conv-1005-excel-type",
        message=_marker_message(
            "公式返回错误，帮我看看",
            version="1",
            code=EXCEL_TYPE_CODE,
            expected="36",
            actual="#VALUE!",
        ),
    )
    for marker in (
        "确认版本：笔记修订 1",
        "卡点判断：数据类型",
        "具体步骤：D3：=B3*C3（引用 B3：3件）",
        "数据类型错误",
        "B3",
        "3件",
        "数值",
        "文本",
        "不贴整段修复",
        "未执行代码或外部软件",
        "不写入正式学习记录、证据或排期",
    ):
        assert marker in excel_type_prompt, marker
    assert "卡点判断：引用偏移" not in excel_type_prompt
    assert _counts(db_path) == before
