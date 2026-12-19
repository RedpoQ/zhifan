"""#1004: separate finished work from independent capability and verify transfer.

L1 pins the deterministic transfer/recap decision: after the classification
project is finished, the recap lists an independent attempt, a hint-corrected
attempt and a full demonstration each with a basis or unknown, never claims
mastery from work completion, and offers a photo-archiving transfer task where
the learner chooses the method without exposing the original solution or answer.
L2 replays the recap through real thread checkpoints, note revisions, formal
Answer Attempts, the learning-context resolver, prompt rendering and the
conversation-run entry, and re-queries formal and open task records separately
for skip, duplicate submission, missing source, self-assessment and model
feedback. No real files are read, no code runs, no provider is called; L3 and
real desktop remain NOT RUN.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services import (
    answer_service,
    note_service,
    study_thread_challenge_feedback,
    study_thread_service,
)
from app.services.agent import learning_context
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import build_prompt
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.teaching import TeachingMode
from app.services.agent.teaching_decision import (
    AttemptFact,
    PracticeAttemptFact,
    RecordEvidenceStatus,
    TeachingSituation,
    TransferRecordKind,
    decide_from_learning_context,
    decide_teaching,
    render_teaching_decision,
)
from app.services.agent.transfer_verification import render_transfer_verification
from app.services.agent_store_sqlite import build_store
from app.services.study_thread_common import StudyThreadError
from app.storage import database, init_database
from app.storage.repositories import insert_question
from tests.agent_support import default_profile, make_services

THREAD = "做一个文件整理工具，代码我自己写"
EXPECTED = "按扩展名分到 images、docs、others 三个目录"
SAME_DIR_OUTPUT = "分类结果：a.txt、b.pdf、c.jpg 全部落入同一目录 out/all"
FIXED_OUTPUT = "分类结果：images/a.jpg、docs/b.pdf、others/c.txt（已分到不同目录）"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
BASE = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
DOCUMENT_ID = "doc-1004"
UNIT_ID = "unit-1004"
REVISION = "rev-1004"
CHUNK_ID = "chunk-1004"
QUESTION_ID = "q-1004"
SKIP_QUESTION_ID = "q-1004-skip"
EXCERPT = "文件整理工具按规则把文件分到不同目录，完成后只说明这一步做成了。"
QUESTION_STEM = "命题：整理文件时需要先确认每个文件的扩展名，再决定目标目录。请只输入“正确”或“错误”。"
PATH_CODE = "\n".join(
    [
        "for name in files:",
        "    ext = os.path.splitext(name)[1]",
        '    target = os.path.join(out_dir, "all")',
        '    shutil.move(os.path.join(src_dir, name), os.path.join(target, name))',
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
    "goals",
    "plan_tasks",
)


def _practice(
    version: str, code: str, expected: str, output: str
) -> PracticeAttemptFact:
    return PracticeAttemptFact(
        version=version, code=code, expected=expected, output=output
    )


def _formal(
    attempt_id: str,
    result: str,
    *,
    hint_state: str = "unknown",
    help_level: str | None = None,
    question_id: str = "q-1",
    occurred_at: str = "2026-01-01T00:01:00+00:00",
) -> AttemptFact:
    return AttemptFact(
        attempt_id=attempt_id,
        question_id=question_id,
        thread_id="thread-1004",
        result=result,
        hint_state=hint_state,
        help_level=help_level,
        occurred_at=occurred_at,
    )


def _situation(learner_message: str, **kwargs: object) -> TeachingSituation:
    defaults: dict[str, object] = {
        "learner_message": learner_message,
        "thread_task": THREAD,
        "thread_recorded_steps": ("测试目录下有 a.txt、b.pdf、c.jpg",),
    }
    defaults.update(kwargs)
    return TeachingSituation(**defaults)  # type: ignore[arg-type]


def _completed_practice() -> dict[str, object]:
    return {
        "practice_attempts": (
            _practice("1", PATH_CODE, EXPECTED, SAME_DIR_OUTPUT),
            _practice("2", FIXED_CODE, EXPECTED, FIXED_OUTPUT),
        ),
        "practice_confirmed_version": "2",
        "practice_version_label": "笔记修订",
    }


def test_recap_lists_three_categories_with_evidence_and_never_claims_mastery() -> None:
    decision = decide_teaching(
        _situation(
            "我完成了分类工具，帮我复盘并换个场景验证迁移。",
            **_completed_practice(),
            attempts=(
                _formal(
                    "a-1",
                    "wrong",
                    hint_state="shown",
                    question_id="q-1",
                    occurred_at="2026-01-01T00:01:00+00:00",
                ),
                _formal(
                    "a-2",
                    "correct",
                    hint_state="not_recorded",
                    question_id="q-1",
                    occurred_at="2026-01-01T00:02:00+00:00",
                ),
            ),
            practice_hint_history=("完整示范：先只读列出测试目录并解释目标目录",),
        )
    )
    transfer = decision.transfer_verification
    assert transfer.active is True
    assert transfer.work_completed is True
    assert transfer.work_completion_basis
    assert transfer.mastery_claimed is False
    assert transfer.independence_claimed is False
    assert transfer.schedule_advanced is False
    assert transfer.formal_record_count == 2
    assert transfer.open_record_count == 2
    by_kind = {entry.kind: entry for entry in transfer.records}
    independent = by_kind[TransferRecordKind.INDEPENDENT]
    assert independent.status is RecordEvidenceStatus.EVIDENCE
    assert independent.source == "正式作答记录"
    assert "应用内提示记录" in independent.basis
    assert "a-2" in independent.basis
    corrected = by_kind[TransferRecordKind.HINT_CORRECTED]
    assert corrected.status is RecordEvidenceStatus.EVIDENCE
    assert "提示已展示" in corrected.basis
    assert "a-1" in corrected.basis and "a-2" in corrected.basis
    demonstration = by_kind[TransferRecordKind.FULL_DEMONSTRATION]
    assert demonstration.status is RecordEvidenceStatus.EVIDENCE
    assert "完整示范" in demonstration.basis
    task = transfer.transfer_task
    assert task is not None
    assert task.scenario == "照片归档任务"
    assert task.methods == ("按文件类型", "按拍摄日期", "按主题或事件")
    assert task.learner_chooses_method is True
    assert task.solution_exposed is False
    assert task.original_answer_exposed is False
    rendered = render_teaching_decision(decision)
    for marker in (
        "复盘与迁移",
        "独立尝试",
        "提示后修正",
        "完整示范",
        "照片归档任务",
        "自己选择",
        "不能从项目/作品完成宣称掌握",
        "不写正式证据",
        "不改排期",
        "正式作答 2 条",
        "开放练习 2 条",
    ):
        assert marker in rendered, marker
    transfer_lines = "\n".join(render_transfer_verification(transfer))
    for banned in ("ext =", "shutil", ".jpg", "out_dir", "完整修复", "PATH_CODE"):
        assert banned not in transfer_lines


def test_recap_marks_missing_evidence_unknown_instead_of_inventing_it() -> None:
    decision = decide_teaching(
        _situation(
            "我做完了，帮我复盘。",
            **_completed_practice(),
            attempts=(
                _formal("a-1", "correct", hint_state="shown"),
            ),
        )
    )
    transfer = decision.transfer_verification
    assert transfer.active is True
    assert transfer.work_completed is True
    by_kind = {entry.kind: entry for entry in transfer.records}
    independent = by_kind[TransferRecordKind.INDEPENDENT]
    assert independent.status is RecordEvidenceStatus.UNKNOWN
    assert "提示" in independent.basis
    corrected = by_kind[TransferRecordKind.HINT_CORRECTED]
    assert corrected.status is RecordEvidenceStatus.UNKNOWN
    assert "未知" in corrected.basis or "缺少" in corrected.basis
    demonstration = by_kind[TransferRecordKind.FULL_DEMONSTRATION]
    assert demonstration.status is RecordEvidenceStatus.UNKNOWN
    assert "完整示范" in demonstration.basis
    assert "未知" in demonstration.basis
    assert transfer.mastery_claimed is False
    assert transfer.independence_claimed is False
    rendered = render_teaching_decision(decision)
    assert "独立尝试：未知" in rendered
    assert "提示后修正：未知" in rendered
    assert "完整示范：未知" in rendered
    assert "不能从项目/作品完成宣称掌握" in rendered

    unknown_visibility = decide_teaching(
        _situation(
            "我做完了，帮我复盘。",
            **_completed_practice(),
            attempts=(_formal("a-3", "correct", hint_state="unknown"),),
        )
    )
    entry = {
        item.kind: item for item in unknown_visibility.transfer_verification.records
    }[TransferRecordKind.INDEPENDENT]
    assert entry.status is RecordEvidenceStatus.UNKNOWN
    assert "缺少提示可见性" in entry.basis

    self_reported_demo = decide_teaching(
        _situation(
            "我做完了，你刚才完整示范了，帮我复盘。",
            **_completed_practice(),
        )
    )
    demo_entry = {
        item.kind: item for item in self_reported_demo.transfer_verification.records
    }[TransferRecordKind.FULL_DEMONSTRATION]
    assert demo_entry.status is RecordEvidenceStatus.UNKNOWN
    assert "自述" in demo_entry.basis


def test_transfer_task_lets_learner_choose_method_without_leaking_solution() -> None:
    decision = decide_teaching(
        _situation(
            "我完成了分类工具。照片归档任务我想按拍摄日期来。",
            **_completed_practice(),
        )
    )
    transfer = decision.transfer_verification
    task = transfer.transfer_task
    assert task is not None
    assert task.scenario == "照片归档任务"
    assert task.chosen_method == "按拍摄日期"
    assert task.learner_chooses_method is True
    assert task.solution_exposed is False
    assert task.original_answer_exposed is False
    lines = "\n".join(render_transfer_verification(transfer))
    assert "照片归档任务" in lines
    assert "按拍摄日期" in lines
    assert "自己选择" in lines
    assert "不提供答案" in lines
    assert "不暴露解法或原题答案" in lines
    for banned in (
        "ext =",
        "shutil",
        ".jpg",
        "images",
        "docs",
        "others",
        "out_dir",
        "完整修复",
    ):
        assert banned not in lines


def test_unrelated_task_or_pause_does_not_activate_transfer_verification() -> None:
    unrelated = decide_teaching(
        TeachingSituation(
            learner_message="我完成了，帮我复盘。",
            thread_task="讲清 DNS 解析流程",
        )
    )
    assert unrelated.transfer_verification.active is False
    assert render_transfer_verification(unrelated.transfer_verification) == []

    paused = decide_teaching(
        _situation("先暂停一下。", **_completed_practice())
    )
    assert paused.control.intent.value == "pause_or_stop"
    assert paused.transfer_verification.active is False
    assert "复盘与迁移" not in render_teaching_decision(paused)


def _seed_database(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    init_database(db_path)
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (
                DOCUMENT_ID,
                "文件分类练习",
                "classify.md",
                "/tmp/classify.md",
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
                "文件分类",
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
            (CHUNK_ID, DOCUMENT_ID, "文件分类", EXCERPT, TIMESTAMP),
        )
        insert_question(
            conn,
            id=QUESTION_ID,
            learning_unit_id=UNIT_ID,
            type="judgment",
            stem=QUESTION_STEM,
            answer="正确",
            explanation=EXCERPT,
            source_refs_json="[]",
            difficulty="L2",
            created_at=TIMESTAMP,
        )
        insert_question(
            conn,
            id=SKIP_QUESTION_ID,
            learning_unit_id=UNIT_ID,
            type="judgment",
            stem=QUESTION_STEM,
            answer="正确",
            explanation=EXCERPT,
            source_refs_json="[]",
            difficulty="L2",
            created_at=TIMESTAMP,
        )
        conn.commit()

    def fake_reading(document_id: str, unit_id: str, *, db_path: object) -> dict:
        _ = db_path
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": REVISION,
            "documentTitle": "文件分类练习",
            "unitTitle": "文件分类",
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


def _submit_formal(
    db_path: Path,
    question_id: str,
    answer: str,
    seconds: int,
    *,
    hint_used: bool,
) -> None:
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        answer_service.submit_answer_in_connection(
            conn,
            question_id,
            answer,
            timestamp=(BASE + timedelta(seconds=seconds)).isoformat(timespec="seconds"),
            hint_used=hint_used,
        )
        conn.commit()


def _seed_recap_thread(db_path: Path) -> None:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement=THREAD,
        idempotency_key="thread-1004-create",
        title="文件整理工具",
        thread_id="thread-1004",
        source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
    )
    thread = created["bundle"]["thread"]
    study_thread_service.append_checkpoint(
        "thread-1004",
        db_path=db_path,
        idempotency_key="thread-1004-files",
        expected_thread_revision=thread["revision"],
        entry_kind="learning_record",
        learner_quote="测试目录下有 a.txt、b.pdf、c.jpg",
        checkpoint_summary="已列出测试目录文件",
    )
    bundle = study_thread_service.get_thread_bundle("thread-1004", db_path=db_path)
    note = bundle["artifactNoteState"]["note"]
    for revision, key, quote, note_text in (
        (
            2,
            "thread-1004-v2",
            "保存第 2 版：改路径，结果仍在同一目录",
            f"【选中的一步】\n{PATH_CODE}\n\n【预期结果】\n{EXPECTED}\n\n"
            f"【实际结果】\n{SAME_DIR_OUTPUT}",
        ),
        (
            3,
            "thread-1004-v3",
            "保存第 3 版：修正扩展名比较\n\n【提示历史】\n"
            "完整示范：先只读列出测试目录并解释目标目录",
            f"【选中的一步】\n{FIXED_CODE}\n\n【预期结果】\n{EXPECTED}\n\n"
            f"【实际结果】\n{FIXED_OUTPUT}",
        ),
    ):
        current = study_thread_service.get_thread_bundle(
            "thread-1004", db_path=db_path
        )
        thread = current["thread"]
        note = current["artifactNoteState"]["note"]
        study_thread_service.append_checkpoint(
            "thread-1004",
            db_path=db_path,
            idempotency_key=key,
            expected_thread_revision=thread["revision"],
            entry_kind="correction",
            learner_quote=quote,
            note={
                "confirmed": True,
                "expectedRevision": note["revision"],
                "appendMarkdown": note_text,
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


def test_l2_recap_and_transfer_reach_real_prompt_without_writes(
    l2_database: Path,
) -> None:
    db_path = l2_database
    _seed_recap_thread(db_path)
    _submit_formal(db_path, QUESTION_ID, "错误", 60, hint_used=True)
    _submit_formal(db_path, QUESTION_ID, "正确", 120, hint_used=False)
    learning = resolve_learning_context(
        db_path=db_path,
        study_thread_id="thread-1004",
        snapshot_at=TIMESTAMP,
    )
    assert learning.thread is not None
    assert learning.stamp()["noteRevision"] == 3
    v2_message = (
        f"帮我看看卡在哪\n\n【版本】\n3\n\n【选中的一步】\n{PATH_CODE}\n\n"
        f"【预期结果】\n{EXPECTED}\n\n【实际结果】\n{SAME_DIR_OUTPUT}"
    )
    v3_message = (
        f"这次分开到不同目录了\n\n【版本】\n3\n\n【选中的一步】\n{FIXED_CODE}\n\n"
        f"【预期结果】\n{EXPECTED}\n\n【实际结果】\n{FIXED_OUTPUT}"
    )
    history = (
        {"role": "user", "content": v2_message},
        {"role": "assistant", "content": "提示：先观察实际扩展名，再看目标目录。"},
        {"role": "user", "content": v3_message},
        {"role": "assistant", "content": "这次分开了，下一步独立试一次。"},
    )
    before = _counts(db_path)
    message = "我完成了分类工具，帮我复盘并换个场景验证迁移。"
    decision = decide_from_learning_context(
        learning.to_wire(), learner_message=message, history=history
    )
    assert decision.practice_blockage.outcome.value == "corrected"
    transfer = decision.transfer_verification
    assert transfer.active is True
    assert transfer.work_completed is True
    assert transfer.mastery_claimed is False
    assert transfer.schedule_advanced is False
    by_kind = {entry.kind: entry for entry in transfer.records}
    independent = by_kind[TransferRecordKind.INDEPENDENT]
    assert independent.status is RecordEvidenceStatus.EVIDENCE
    assert independent.source == "正式作答记录"
    corrected = by_kind[TransferRecordKind.HINT_CORRECTED]
    assert corrected.status is RecordEvidenceStatus.EVIDENCE
    assert corrected.source == "正式作答记录"
    demonstration = by_kind[TransferRecordKind.FULL_DEMONSTRATION]
    assert demonstration.status is RecordEvidenceStatus.EVIDENCE
    assert demonstration.source == "开放练习记录"
    assert "完整示范" in demonstration.basis
    task = transfer.transfer_task
    assert task is not None
    assert task.scenario == "照片归档任务"
    assert task.solution_exposed is False
    assert task.original_answer_exposed is False
    transfer_lines = "\n".join(render_transfer_verification(transfer))
    for banned in ("ext =", "shutil", ".jpg", "images", "docs", "out_dir"):
        assert banned not in transfer_lines

    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(
        title="conv-1004-recap", conversation_id="conv-1004-recap"
    )
    for user_text, reply in (
        (v2_message, "提示：先观察实际扩展名，再看目标目录。"),
        (v3_message, "这次分开了，下一步独立试一次。"),
    ):
        prior_runtime = _scripted_runtime(reply)
        start_conversation_run(
            services=services,
            adapter=prior_runtime,
            conversation_id="conv-1004-recap",
            user_input=user_text,
            teaching_mode=TeachingMode.GUIDED.value,
            learning=learning,
        )
    before = _counts(db_path)
    runtime = _scripted_runtime("按复盘与迁移决策回应。")
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id="conv-1004-recap",
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    prompt = build_prompt(runtime.start_requests[-1])
    for marker in (
        "复盘与迁移",
        "独立尝试：有依据",
        "提示后修正：有依据",
        "完整示范：有依据",
        "照片归档任务",
        "自己选择",
        "不能从项目/作品完成宣称掌握",
        "不写正式证据",
        "不改排期",
    ):
        assert marker in prompt, marker
    assert "独立尝试：未知" not in prompt
    assert _counts(db_path) == before


def test_l2_formal_and_open_records_stay_separate_and_invalid_paths_do_not_schedule(
    l2_database: Path,
) -> None:
    db_path = l2_database
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement=THREAD,
        idempotency_key="thread-1004-records",
        title="文件整理工具",
        thread_id="thread-1004-records",
        source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
    )
    thread = created["bundle"]["thread"]
    bound = study_thread_service.start_challenge(
        "thread-1004-records",
        db_path=db_path,
        idempotency_key="bound-start-1004",
        expected_thread_revision=thread["revision"],
        mode="manual",
        practice_question_id=QUESTION_ID,
    )["challenge"]
    before_formal = _counts(db_path)
    submitted = study_thread_service.submit_challenge(
        "thread-1004-records",
        bound["promptId"],
        db_path=db_path,
        idempotency_key="bound-submit-1004",
        answer_text="正确",
    )["submission"]
    assert submitted["formalJudgement"]["source"] == "app_judged"
    assert submitted["formalJudgement"]["result"] == "correct"
    assert submitted["formalJudgement"]["capabilityStatus"] == "verified"
    after_formal = _counts(db_path)
    assert after_formal["answer_attempts"] == before_formal["answer_attempts"] + 1
    assert after_formal["fsrs_cards"] == before_formal["fsrs_cards"] + 1
    assert after_formal["fsrs_review_history"] == (
        before_formal["fsrs_review_history"] + 1
    )

    replay = study_thread_service.submit_challenge(
        "thread-1004-records",
        bound["promptId"],
        db_path=db_path,
        idempotency_key="bound-submit-1004",
        answer_text="正确",
    )
    assert replay["status"] == study_thread_service.ALREADY_APPLIED
    assert _counts(db_path) == after_formal
    with pytest.raises(StudyThreadError) as duplicate:
        study_thread_service.submit_challenge(
            "thread-1004-records",
            bound["promptId"],
            db_path=db_path,
            idempotency_key="bound-submit-other-1004",
            answer_text="正确",
        )
    assert duplicate.value.code == "CHALLENGE_ALREADY_SUBMITTED"
    assert _counts(db_path) == after_formal

    current = study_thread_service.get_thread_bundle(
        "thread-1004-records", db_path=db_path
    )
    open_challenge = study_thread_service.start_challenge(
        "thread-1004-records",
        db_path=db_path,
        idempotency_key="open-start-1004",
        expected_thread_revision=current["thread"]["revision"],
        mode="manual",
        prompt_body="照片归档任务：自己选择归档方法并说明规则。",
    )["challenge"]
    open_submitted = study_thread_service.submit_challenge(
        "thread-1004-records",
        open_challenge["promptId"],
        db_path=db_path,
        idempotency_key="open-submit-1004",
        answer_text="我选择按拍摄日期归档，先列清单核对每张照片。",
        self_assessment="understood",
    )["submission"]
    assert open_submitted["formalJudgement"]["source"] == "not_judged"
    assert open_submitted["formalJudgement"]["result"] == "unknown"
    response = open_submitted["response"]
    assert response["selfAssessment"] == "understood"
    assert response["selfAssessmentSource"] == "user_report"
    assert response["verification"] is None
    after_open = _counts(db_path)
    for table in (
        "answer_attempts",
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "release_review_attempts",
        "review_schedules",
        "review_tasks",
        "learning_observations",
    ):
        assert after_open[table] == after_formal[table], table
    assert after_open["review_session_responses"] == (
        after_formal["review_session_responses"] + 1
    )

    feedback = study_thread_challenge_feedback.record_challenge_feedback(
        "thread-1004-records",
        open_challenge["promptId"],
        db_path=db_path,
        comment=lambda **_: (
            "要点反馈：写明了选择的方法与核对方式。",
            "stub-model",
        ),
    )
    assert feedback["status"] == "applied"
    assert feedback["feedback"]["sourceType"] == "model_inference"
    assert feedback["feedback"]["verdict"] is None
    after_feedback = _counts(db_path)
    for table in (
        "answer_attempts",
        "fsrs_cards",
        "fsrs_review_history",
        "review_schedules",
        "review_tasks",
    ):
        assert after_feedback[table] == after_open[table], table
    assert after_feedback["review_response_feedback"] == (
        after_open["review_response_feedback"] + 1
    )

    formal_readback = study_thread_service.get_challenge_submission(
        "thread-1004-records", bound["promptId"], db_path=db_path
    )
    open_readback = study_thread_service.get_challenge_submission(
        "thread-1004-records", open_challenge["promptId"], db_path=db_path
    )
    assert formal_readback["formalJudgement"]["source"] == "app_judged"
    assert formal_readback["formalJudgement"]["result"] == "correct"
    assert open_readback["formalJudgement"]["source"] == "not_judged"
    assert open_readback["response"]["selfAssessment"] == "understood"
    assert open_readback["answerText"].startswith("我选择按拍摄日期归档")

    skipped = answer_service.submit_answer(
        SKIP_QUESTION_ID,
        db_path=db_path,
        action="skip",
        idempotency_key="skip-1004",
    )
    assert skipped is not None
    assert skipped.result == "unknown"
    assert skipped.observation is not None
    assert skipped.observation["observationKind"] == "skip"
    after_skip = _counts(db_path)
    assert after_skip["answer_attempts"] == after_feedback["answer_attempts"] + 1
    for table in (
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "release_review_attempts",
        "review_schedules",
        "review_tasks",
        "learning_observations",
    ):
        assert after_skip[table] == after_feedback[table], table

    source_free = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="换场景验证迁移。",
        idempotency_key="no-source-create-1004",
        title="缺来源线程",
    )
    source_free_thread = source_free["bundle"]["thread"]
    assert source_free["bundle"]["sourceState"]["status"] == "none"
    with pytest.raises(StudyThreadError) as no_source:
        study_thread_service.start_challenge(
            source_free_thread["id"],
            db_path=db_path,
            idempotency_key="no-source-bound-1004",
            expected_thread_revision=source_free_thread["revision"],
            mode="manual",
            practice_question_id=QUESTION_ID,
        )
    assert no_source.value.code == "INVALID_CHALLENGE"
    assert _counts(db_path) == after_skip
