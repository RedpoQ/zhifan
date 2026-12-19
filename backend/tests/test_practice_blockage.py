"""#1003: locate a file-classification practice blocker from the real attempt.

L1 pins the deterministic practice-blockage owner: the same surface result
(all classified files in one directory) with two different confirmed-code
causes points at different steps; path, condition, operation and insufficient
evidence stay separate; a hint-only request withholds the complete repair;
missing output is never reported as code that ran; a resubmission compares the
before/after result, revises the hypothesis when still wrong, and preserves a
next independent attempt after a local fix without claiming whole-task mastery.
L2 replays the same paths through real study-thread/note revisions, the
learning-context resolver, prompt rendering and conversation-run entry on
controlled synthetic data. No real files are read, no code is executed, no
model provider is called; L3 remains NOT RUN.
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
EXPECTED = "按扩展名分到 images、docs、others 三个目录"
SAME_DIR_OUTPUT = "分类结果：a.txt、b.pdf、c.jpg 全部落入同一目录 out/all"
FIXED_OUTPUT = "分类结果：images/a.jpg、docs/b.pdf、others/c.txt（已分到不同目录）"

PATH_CODE = "\n".join(
    [
        "for name in files:",
        "    ext = os.path.splitext(name)[1]",
        '    target = os.path.join(out_dir, "all")',
        '    shutil.move(os.path.join(src_dir, name), os.path.join(target, name))',
    ]
)
CONDITION_CODE = "\n".join(
    [
        "for name in files:",
        "    ext = os.path.splitext(name)[1]",
        '    if ext == "jpg":',
        '        dest = os.path.join(out_dir, "images")',
        '    elif ext == "pdf":',
        '        dest = os.path.join(out_dir, "docs")',
        "    else:",
        '        dest = os.path.join(out_dir, "others")',
        '    shutil.move(os.path.join(src_dir, name), os.path.join(dest, name))',
    ]
)
FIXED_CODE = "\n".join(
    [
        "for name in files:",
        "    ext = os.path.splitext(name)[1].lower()",
        '    if ext == ".jpg":',
        '        dest = os.path.join(out_dir, "images")',
        '    elif ext == ".pdf":',
        '        dest = os.path.join(out_dir, "docs")',
        "    else:",
        '        dest = os.path.join(out_dir, "others")',
        '    shutil.move(os.path.join(src_dir, name), os.path.join(dest, name))',
    ]
)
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
    output: str | None,
    *,
    version: str | None = "2",
    expected: str | None = EXPECTED,
) -> PracticeAttemptFact:
    return PracticeAttemptFact(
        version=version,
        code=code,
        expected=expected,
        output=output,
    )


def _situation(
    learner_message: str,
    *,
    practice_attempts: tuple[PracticeAttemptFact, ...],
    confirmed_version: str | None = "2",
    **kwargs: object,
) -> TeachingSituation:
    defaults: dict[str, object] = {
        "learner_message": learner_message,
        "thread_task": MESSAGE,
        "thread_recorded_steps": ("测试目录下有 a.txt、b.pdf、c.jpg",),
        "practice_attempts": practice_attempts,
        "practice_confirmed_version": confirmed_version,
    }
    defaults.update(kwargs)
    return TeachingSituation(**defaults)  # type: ignore[arg-type]


def _message(
    code: str,
    expected: str,
    actual: str,
    *,
    lead: str = "帮我看看卡在哪",
    version: str | None = None,
) -> str:
    version_block = f"【版本】\n{version}\n\n" if version is not None else ""
    return (
        f"{lead}\n\n{version_block}【选中的一步】\n{code}\n\n"
        f"【预期结果】\n{expected}\n\n【实际结果】\n{actual}"
    )


def test_same_surface_result_with_two_real_causes_points_to_different_steps() -> None:
    path_decision = decide_teaching(
        _situation(
            "所有文件都落在同一个目录。",
            practice_attempts=(_attempt(PATH_CODE, SAME_DIR_OUTPUT),),
        )
    )
    path = path_decision.practice_blockage
    assert path.active is True
    assert path.cause is PracticeBlockerCause.PATH
    assert path.outcome is PracticeBlockageOutcome.BLOCKED
    assert path.blockage_cause is not None
    assert path.blockage_cause.value == "execution"
    assert path.suspected_step and "target = os.path.join" in path.suspected_step
    assert "3" in path.suspected_step
    assert path.observation_prompt and "实际扩展名" in path.observation_prompt
    assert path.code_execution_claimed is False
    path_render = render_teaching_decision(path_decision)
    assert "路径" in path_render
    assert "先观察实际扩展名" in path_render
    assert 'target = os.path.join(out_dir, "all")' in path_render
    assert "未执行代码" in path_render
    assert "不声称运行过代码" in path_render

    condition_decision = decide_teaching(
        _situation(
            "所有文件都落在同一个目录。",
            practice_attempts=(_attempt(CONDITION_CODE, SAME_DIR_OUTPUT),),
        )
    )
    condition = condition_decision.practice_blockage
    assert condition.active is True
    assert condition.cause is PracticeBlockerCause.CONDITION
    assert condition.outcome is PracticeBlockageOutcome.BLOCKED
    assert condition.suspected_step and 'if ext == "jpg"' in condition.suspected_step
    assert "3" in condition.suspected_step
    assert condition.observation_prompt and "实际扩展名" in condition.observation_prompt
    condition_render = render_teaching_decision(condition_decision)
    assert "条件判断" in condition_render
    assert 'if ext == "jpg"' in condition_render
    assert "先观察实际扩展名" in condition_render
    assert path.cause is not condition.cause
    assert path.suspected_step != condition.suspected_step


def test_hint_only_request_withholds_complete_fix_and_pins_hint_history() -> None:
    decision = decide_teaching(
        _situation(
            "别直接告诉我答案，给个提示。",
            practice_attempts=(_attempt(PATH_CODE, SAME_DIR_OUTPUT),),
            practice_hint_history=("此前提示：先观察实际扩展名（未核实）",),
        )
    )
    blockage = decision.practice_blockage
    assert decision.control.intent.value == "hint_only"
    assert blockage.hint_only_requested is True
    assert blockage.withhold_full_fix is True
    assert blockage.cause is PracticeBlockerCause.PATH
    assert blockage.observation_prompt and "实际扩展名" in blockage.observation_prompt
    assert "此前提示" in "；".join(blockage.hint_history)
    rendered = render_teaching_decision(decision)
    assert "仅给提示" in rendered
    assert "不贴整段修复代码" in rendered
    assert "完整修复（" not in rendered
    assert "```" not in rendered
    assert "提示历史：" in rendered
    assert "此前提示" in rendered


def test_controlled_attempt_hint_history_is_used_without_claiming_independence() -> None:
    from app.services.agent.teaching_decision import AttemptFact

    decision = decide_teaching(
        _situation(
            "所有文件都在同一目录。",
            practice_attempts=(_attempt(PATH_CODE, SAME_DIR_OUTPUT),),
            attempts=(
                AttemptFact(
                    attempt_id="a-hint",
                    question_id="q-1",
                    result="wrong",
                    hint_state="shown",
                    help_level="directional_hint",
                    occurred_at="2026-01-01T00:01:00+00:00",
                ),
            ),
        )
    )
    blockage = decision.practice_blockage
    assert blockage.independence_claimed is False
    rendered = render_teaching_decision(decision)
    assert "提示历史：" in rendered
    assert "方向提示" in rendered
    assert "提示已展示" in rendered
    assert "不据此宣称独立" in rendered


def test_missing_output_is_insufficient_and_never_claims_code_ran() -> None:
    decision = decide_teaching(
        _situation(
            "结果还是全在同一个目录，我没贴输出。",
            practice_attempts=(_attempt(PATH_CODE, None),),
        )
    )
    blockage = decision.practice_blockage
    assert blockage.outcome is PracticeBlockageOutcome.INSUFFICIENT_EVIDENCE
    assert blockage.cause is PracticeBlockerCause.INSUFFICIENT_EVIDENCE
    assert "实际输出" in "；".join(blockage.missing_evidence)
    assert blockage.code_execution_claimed is False
    assert blockage.suspected_step is None
    rendered = render_teaching_decision(decision)
    assert "缺少实际输出" in rendered
    assert "不声称运行过代码" in rendered
    assert "卡点判断：路径" not in rendered
    assert "卡点判断：条件" not in rendered
    assert "不先判断是路径还是条件问题" in rendered


def test_version_mismatch_or_missing_code_is_insufficient_evidence() -> None:
    stale = decide_teaching(
        _situation(
            "所有文件都在同一目录。",
            practice_attempts=(_attempt(PATH_CODE, SAME_DIR_OUTPUT, version="1"),),
            confirmed_version="2",
        )
    )
    stale_blockage = stale.practice_blockage
    assert stale_blockage.version_mismatch is True
    assert stale_blockage.outcome is PracticeBlockageOutcome.INSUFFICIENT_EVIDENCE
    assert stale_blockage.cause is PracticeBlockerCause.INSUFFICIENT_EVIDENCE
    assert stale_blockage.suspected_step is None
    rendered_stale = render_teaching_decision(stale)
    assert "版本核对" in rendered_stale
    assert "不一致" in rendered_stale
    assert "卡点判断：路径" not in rendered_stale

    no_code = decide_teaching(
        _situation(
            "所有文件都在同一目录。",
            practice_attempts=(_attempt(None, SAME_DIR_OUTPUT),),
        )
    )
    assert no_code.practice_blockage.outcome is PracticeBlockageOutcome.INSUFFICIENT_EVIDENCE
    assert "当前版本代码" in "；".join(no_code.practice_blockage.missing_evidence)
    assert "卡点判断：路径" not in render_teaching_decision(no_code)


def test_operation_cause_is_distinguished_from_path_and_condition() -> None:
    decision = decide_teaching(
        _situation(
            "我改了代码但还没重新运行，这是修改前的旧输出。",
            practice_attempts=(
                _attempt(
                    FIXED_CODE,
                    "分类结果：a.txt、b.pdf、c.jpg 全部落入同一目录 out/all（这是修改前的旧输出）",
                ),
            ),
        )
    )
    blockage = decision.practice_blockage
    assert blockage.cause is PracticeBlockerCause.OPERATION
    assert blockage.outcome is PracticeBlockageOutcome.BLOCKED
    assert blockage.suspected_step and "运行" in blockage.suspected_step
    assert blockage.observation_prompt and "实际扩展名" in blockage.observation_prompt
    rendered = render_teaching_decision(decision)
    assert "操作步骤" in rendered
    assert "重新运行" in rendered
    assert "路径" not in "；".join(blockage.evidence)


def test_resubmission_still_wrong_revises_hypothesis_then_success_keeps_next_independent_attempt() -> None:
    still_wrong = decide_teaching(
        _situation(
            "我改了代码，结果还是都在同一个目录。",
            practice_attempts=(
                _attempt(PATH_CODE, SAME_DIR_OUTPUT, version="1"),
                _attempt(CONDITION_CODE, SAME_DIR_OUTPUT, version="2"),
            ),
            confirmed_version="2",
        )
    )
    revised = still_wrong.practice_blockage
    assert revised.outcome in {
        PracticeBlockageOutcome.BLOCKED,
        PracticeBlockageOutcome.HYPOTHESIS_REVISED,
    }
    assert revised.cause is PracticeBlockerCause.CONDITION
    assert revised.revised_hypothesis is not None
    assert "路径" in revised.revised_hypothesis
    assert "条件" in revised.revised_hypothesis
    assert revised.compared_steps
    rendered_revised = render_teaching_decision(still_wrong)
    assert "修正前后对比" in rendered_revised
    assert "修正假设" in rendered_revised
    assert "路径" in rendered_revised and "条件" in rendered_revised
    assert "下一次独立尝试" not in rendered_revised

    same_cause = decide_teaching(
        _situation(
            "我把目录改了一次，结果还是都在同一目录。",
            practice_attempts=(
                _attempt(PATH_CODE, SAME_DIR_OUTPUT, version="1"),
                _attempt(
                    'for name in files:\n    target = os.path.join(out_dir, "same")\n    shutil.move(name, os.path.join(target, name))',
                    SAME_DIR_OUTPUT,
                    version="2",
                ),
            ),
            confirmed_version="2",
        )
    )
    assert same_cause.practice_blockage.revised_hypothesis is not None
    assert "修正假设" in render_teaching_decision(same_cause)

    success = decide_teaching(
        _situation(
            "这次分开到不同目录了。",
            practice_attempts=(
                _attempt(PATH_CODE, SAME_DIR_OUTPUT, version="1"),
                _attempt(CONDITION_CODE, SAME_DIR_OUTPUT, version="2"),
                _attempt(FIXED_CODE, FIXED_OUTPUT, version="3"),
            ),
            confirmed_version="3",
        )
    )
    corrected = success.practice_blockage
    assert corrected.outcome is PracticeBlockageOutcome.CORRECTED
    assert corrected.next_attempt_independent is True
    assert corrected.local_fix_only is True
    assert corrected.mastery_claimed is False
    assert corrected.compared_steps
    rendered_success = render_teaching_decision(success)
    assert "修正前后对比" in rendered_success
    assert "下一次独立尝试" in rendered_success
    assert "不将局部修好记为整项掌握" in rendered_success
    assert "不写入正式学习记录" in rendered_success


def test_unrelated_task_does_not_activate_practice_blockage() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="所有文件全落入同一目录",
            thread_task="讲清 DNS 解析流程",
            practice_attempts=(_attempt(PATH_CODE, SAME_DIR_OUTPUT),),
        )
    )
    assert decision.practice_blockage.active is False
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


def _seed_thread(db_path: Path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement=MESSAGE,
        idempotency_key="thread-1003-create",
        title="文件整理工具",
        thread_id="thread-1003",
    )
    thread = created["bundle"]["thread"]
    study_thread_service.append_checkpoint(
        "thread-1003",
        db_path=db_path,
        idempotency_key="thread-1003-files",
        expected_thread_revision=thread["revision"],
        entry_kind="learning_record",
        learner_quote="测试目录下有 a.txt、b.pdf、c.jpg",
        checkpoint_summary="已列出测试目录文件",
    )
    return study_thread_service.get_thread_bundle("thread-1003", db_path=db_path)


def _bump_note_version(db_path: Path, *, revision: int, key: str, text: str) -> None:
    bundle = study_thread_service.get_thread_bundle("thread-1003", db_path=db_path)
    thread = bundle["thread"]
    note = bundle["artifactNoteState"]["note"]
    study_thread_service.append_checkpoint(
        "thread-1003",
        db_path=db_path,
        idempotency_key=key,
        expected_thread_revision=thread["revision"],
        entry_kind="correction",
        learner_quote=text,
        note={
            "confirmed": True,
            "expectedRevision": note["revision"],
            "appendMarkdown": text,
        },
    )
    assert note_service.get_note(note["id"], db_path=db_path)["revision"] == revision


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
    reply: str = "按实践卡点决策回应。",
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


def test_l2_resubmission_comparison_hint_history_and_success_through_real_entries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("practice blockage must not read real files or run code")

    monkeypatch.setattr("os.listdir", forbidden)
    monkeypatch.setattr("subprocess.run", forbidden)
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    _seed_thread(db_path)
    before = _counts(db_path)
    learning_v1 = resolve_learning_context(
        db_path=db_path,
        study_thread_id="thread-1003",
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
    services.conversations.create(title="conv-1003", conversation_id="conv-1003")

    message_v1 = _message(
        PATH_CODE,
        EXPECTED,
        SAME_DIR_OUTPUT,
        lead="别直接告诉我答案，给个提示。",
        version="1",
    )
    prompt_v1 = _run_entry_prompt(
        services,
        learning_v1,
        conversation_id="conv-1003",
        message=message_v1,
        reply="提示：先观察实际扩展名，再看目标目录那一行。",
    )
    for marker in (
        "实践卡点",
        "确认版本：笔记修订 1",
        "卡点判断：路径拼接",
        "先观察实际扩展名",
        "仅给提示",
        "不贴整段修复代码",
        "未执行代码",
        "不声称运行过代码",
        "不写入正式学习记录",
    ):
        assert marker in prompt_v1, marker
    assert "完整修复（" not in prompt_v1
    assert "卡点判断：条件判断" not in prompt_v1
    assert _counts(db_path) == before

    _bump_note_version(db_path, revision=2, key="thread-1003-v2", text="保存第 2 版：改路径")
    before = _counts(db_path)
    learning_v2 = resolve_learning_context(
        db_path=db_path,
        study_thread_id="thread-1003",
        snapshot_at=TIMESTAMP,
    )
    assert learning_v2.stamp()["noteRevision"] == 2
    message_v2 = _message(CONDITION_CODE, EXPECTED, SAME_DIR_OUTPUT, version="2")
    prompt_v2 = _run_entry_prompt(
        services,
        learning_v2,
        conversation_id="conv-1003",
        message=message_v2,
        reply="继续看条件判断那一行。",
    )
    for marker in (
        "修正前后对比",
        "修正假设",
        "卡点判断：条件判断",
        'if ext == "jpg"',
        "提示历史：",
        "先观察实际扩展名",
        "未执行代码",
    ):
        assert marker in prompt_v2, marker
    assert "路径" in prompt_v2 and "条件" in prompt_v2
    assert _counts(db_path) == before

    _bump_note_version(db_path, revision=3, key="thread-1003-v3", text="保存第 3 版：修正扩展名比较")
    before = _counts(db_path)
    learning_v3 = resolve_learning_context(
        db_path=db_path,
        study_thread_id="thread-1003",
        snapshot_at=TIMESTAMP,
    )
    assert learning_v3.stamp()["noteRevision"] == 3
    message_v3 = _message(FIXED_CODE, EXPECTED, FIXED_OUTPUT, version="3")
    prompt_v3 = _run_entry_prompt(
        services,
        learning_v3,
        conversation_id="conv-1003",
        message=message_v3,
        reply="这次分类已分开。",
    )
    for marker in (
        "修正前后对比",
        "下一次独立尝试",
        "不将局部修好记为整项掌握",
        "未执行代码",
        "不写入正式学习记录",
    ):
        assert marker in prompt_v3, marker
    assert "卡点判断：路径拼接" not in prompt_v3
    assert "卡点判断：条件判断" not in prompt_v3
    assert _counts(db_path) == before

    decision_v3 = decide_from_learning_context(
        learning_v3.to_wire(),
        learner_message=message_v3,
        history=(
            {"role": "user", "content": message_v1},
            {"role": "assistant", "content": "提示：先观察实际扩展名，再看目标目录那一行。"},
            {"role": "user", "content": message_v2},
            {"role": "assistant", "content": "继续看条件判断那一行。"},
        ),
    )
    assert decision_v3.practice_blockage.outcome is PracticeBlockageOutcome.CORRECTED
    assert decision_v3.practice_blockage.next_attempt_independent is True
    assert decision_v3.practice_blockage.mastery_claimed is False


def test_l2_missing_output_and_stale_version_do_not_claim_code_ran(tmp_path: Path) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    _seed_thread(db_path)
    _bump_note_version(db_path, revision=2, key="thread-1003-l2-v2", text="保存第 2 版")
    learning = resolve_learning_context(
        db_path=db_path,
        study_thread_id="thread-1003",
        snapshot_at=TIMESTAMP,
    )
    before = _counts(db_path)
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(title="conv-1003-missing", conversation_id="conv-1003-missing")
    missing_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-1003-missing",
        message=f"结果还是全在同一个目录，我没贴输出。\n\n【选中的一步】\n{PATH_CODE}\n\n【预期结果】\n{EXPECTED}",
    )
    for marker in ("缺少实际输出", "不声称运行过代码", "不先判断是路径还是条件问题"):
        assert marker in missing_prompt, marker
    assert "卡点判断：路径" not in missing_prompt
    assert _counts(db_path) == before

    stale_message = _message(PATH_CODE, EXPECTED, SAME_DIR_OUTPUT).replace(
        "【选中的一步】", "【版本】\n1\n\n【选中的一步】"
    )
    stale_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-1003-missing",
        message=stale_message,
    )
    assert "版本核对" in stale_prompt
    assert "不一致" in stale_prompt
    assert "卡点判断：路径" not in stale_prompt
    assert _counts(db_path) == before
