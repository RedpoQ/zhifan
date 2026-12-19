"""#1000: shrink repeated failure to one step and report evidence-based progress.

L1 pins the deterministic progress-feedback owner: comparable same-kind attempts
only, concrete progress from demonstration to hint-only with evidence and
uncertainty, no fabricated trend for insufficient evidence or answer lookup,
explicit ending with a preserved next step on fatigue, and no mastery claim after
switching to an easier task. L2 replays real conversation-run and prompt entries
over controlled Answer records and a controlled learning context. No real model
provider or learner data participates; L3 remains NOT RUN.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services import answer_service
from app.services.agent import learning_context
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text
from app.services.agent.learning_context import (
    LearningContext,
    resolve_learning_context,
)
from app.services.agent.progress_feedback import (
    easier_task_requested,
    fatigue_expressed,
)
from app.services.agent.prompt import build_prompt, render_prompt
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.teaching import TeachingMode
from app.services.agent.teaching_decision import (
    AttemptFact,
    BlockageEvidence,
    Intervention,
    ProgressTrend,
    TeachingSituation,
    decide_from_learning_context,
    decide_teaching,
    render_teaching_decision,
)
from app.services.agent_store_sqlite import build_store
from app.storage import database
from app.storage.database import init_database
from app.storage.repositories import insert_question
from tests.agent_support import default_profile, make_services


def _attempt(
    attempt_id: str,
    result: str,
    *,
    question_id: str | None = "q-1",
    unit_id: str | None = "unit-1",
    concept_id: str | None = None,
    help_level: str | None = None,
    hint_state: str = "unknown",
    occurred_at: str | None = "2026-01-01T00:01:00+00:00",
) -> AttemptFact:
    return AttemptFact(
        attempt_id=attempt_id,
        question_id=question_id,
        thread_id="thread-1",
        unit_id=unit_id,
        concept_id=concept_id,
        result=result,
        hint_state=hint_state,
        help_level=help_level,
        occurred_at=occurred_at,
    )


def _demo_to_hint_attempts() -> tuple[AttemptFact, ...]:
    return (
        _attempt(
            "a-demo",
            "wrong",
            question_id="q-1",
            help_level="partial_demonstration",
            occurred_at="2026-01-01T00:01:00+00:00",
        ),
        _attempt(
            "a-hint",
            "correct",
            question_id="q-2",
            help_level="directional_hint",
            occurred_at="2026-01-01T00:02:00+00:00",
        ),
    )


def test_same_kind_demo_to_hint_reports_concrete_progress_with_evidence() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="下一步继续练什么？",
            thread_task="写出完整循环",
            attempts=_demo_to_hint_attempts(),
        )
    )
    progress = decision.progress_feedback
    assert progress.reviewed is True
    assert progress.trend is ProgressTrend.IMPROVED
    assert progress.comparable_scope == "同一学习单元 unit-1"
    assert progress.concrete_progress is not None
    for marker in ("a-demo", "a-hint", "局部示范", "方向提示", "答对"):
        assert marker in progress.concrete_progress
    evidence = "；".join(progress.evidence)
    assert "a-demo" in evidence
    assert "a-hint" in evidence
    limitations = "；".join(progress.limitations)
    assert "两次有顺序尝试" in limitations
    assert "不代表长期趋势" in limitations
    assert "不宣称" in limitations
    assert progress.mastery_claimed is False
    assert progress.permanent_label is False
    rendered = render_teaching_decision(decision)
    assert "进步反馈：具体进步" in rendered
    assert "进步依据：" in rendered
    assert "进步限制：" in rendered
    assert "局部示范" in rendered and "方向提示" in rendered
    assert "不宣称" in rendered


def test_same_kind_insufficient_or_cross_kind_evidence_has_no_trend() -> None:
    single = decide_teaching(
        TeachingSituation(
            learner_message="下一步继续。",
            attempts=(
                _attempt(
                    "a-only",
                    "correct",
                    help_level="directional_hint",
                ),
            ),
        )
    )
    assert single.progress_feedback.reviewed is False
    assert single.progress_feedback.trend is ProgressTrend.NOT_COMPARABLE
    assert single.progress_feedback.concrete_progress is None
    assert "证据不足" in render_teaching_decision(single)
    assert "具体进步" not in render_teaching_decision(single)

    cross_kind = decide_teaching(
        TeachingSituation(
            learner_message="下一步继续。",
            attempts=(
                _attempt(
                    "a-unit-2",
                    "correct",
                    question_id="q-2",
                    unit_id="unit-2",
                    help_level="directional_hint",
                    occurred_at="2026-01-01T00:02:00+00:00",
                ),
                _attempt(
                    "a-unit-1",
                    "wrong",
                    question_id="q-1",
                    unit_id="unit-1",
                    help_level="partial_demonstration",
                    occurred_at="2026-01-01T00:01:00+00:00",
                ),
            ),
        )
    )
    assert cross_kind.progress_feedback.reviewed is False
    assert cross_kind.progress_feedback.trend is ProgressTrend.NOT_COMPARABLE
    assert cross_kind.progress_feedback.concrete_progress is None
    assert "具体进步" not in render_teaching_decision(cross_kind)

    same_time = "2026-01-01T00:01:00+00:00"
    unordered = decide_teaching(
        TeachingSituation(
            learner_message="下一步继续。",
            attempts=(
                _attempt(
                    "a-1",
                    "wrong",
                    help_level="partial_demonstration",
                    occurred_at=same_time,
                ),
                _attempt(
                    "a-2",
                    "correct",
                    help_level="directional_hint",
                    occurred_at=same_time,
                ),
            ),
        )
    )
    assert unordered.progress_feedback.reviewed is False
    assert "时间" in "；".join(unordered.progress_feedback.limitations)
    assert "具体进步" not in render_teaching_decision(unordered)

    unknown_visibility = decide_teaching(
        TeachingSituation(
            learner_message="下一步继续。",
            attempts=(
                _attempt(
                    "a-demo",
                    "wrong",
                    help_level="partial_demonstration",
                    occurred_at="2026-01-01T00:01:00+00:00",
                ),
                _attempt(
                    "a-unknown",
                    "correct",
                    hint_state="unknown",
                    occurred_at="2026-01-01T00:02:00+00:00",
                ),
            ),
        )
    )
    assert unknown_visibility.progress_feedback.reviewed is False
    assert unknown_visibility.progress_feedback.concrete_progress is None


def test_hint_records_without_help_level_do_not_claim_demonstration_progress() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="下一步继续。",
            attempts=(
                _attempt(
                    "a-1",
                    "wrong",
                    hint_state="shown",
                    occurred_at="2026-01-01T00:01:00+00:00",
                ),
                _attempt(
                    "a-2",
                    "correct",
                    hint_state="shown",
                    occurred_at="2026-01-01T00:02:00+00:00",
                ),
            ),
        )
    )
    progress = decision.progress_feedback
    assert progress.reviewed is False
    assert progress.concrete_progress is None
    assert progress.trend is ProgressTrend.NOT_COMPARABLE
    rendered = render_teaching_decision(decision)
    assert "证据不足" in rendered
    assert "具体进步" not in rendered


def test_direct_answer_request_suppresses_progress_trend() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="直接告诉我答案吧。",
            attempts=_demo_to_hint_attempts(),
        )
    )
    progress = decision.progress_feedback
    assert progress.suppressed_reason == "direct_answer"
    assert progress.trend is ProgressTrend.SUPPRESSED
    assert progress.concrete_progress is None
    rendered = render_teaching_decision(decision)
    assert "本轮只直接回应答案或建议" in rendered
    assert "不编造学习趋势或进步结论" in rendered
    assert "具体进步" not in rendered


def test_repeated_failure_shrinks_to_one_step_with_continue_or_pause() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="我还是写不出完整循环，帮帮我。",
            thread_task="写出完整循环",
            attempts=(
                _attempt(
                    "w-1",
                    "wrong",
                    question_id="q-1",
                    occurred_at="2026-01-01T00:01:00+00:00",
                ),
                _attempt(
                    "w-2",
                    "wrong",
                    question_id="q-2",
                    occurred_at="2026-01-01T00:02:00+00:00",
                ),
            ),
            blockage_evidence=BlockageEvidence(execution_slip=True),
        )
    )
    progress = decision.progress_feedback
    assert progress.shrink_step is not None
    assert "先只完成其中一步" in progress.shrink_step
    assert "写出完整循环" in progress.shrink_step
    assert progress.fatigue_expressed is False
    rendered = render_teaching_decision(decision)
    assert "缩小任务：" in rendered
    assert "可继续这一步，也可暂停并保留下一步" in rendered


def test_fatigue_allows_ending_and_preserves_next_step() -> None:
    situation = TeachingSituation(
        learner_message="我有点累了，今天先到这吧。",
        thread_task="写出完整循环",
        attempts=(
            _attempt(
                "w-1",
                "wrong",
                question_id="q-1",
                occurred_at="2026-01-01T00:01:00+00:00",
            ),
            _attempt(
                "w-2",
                "wrong",
                question_id="q-2",
                occurred_at="2026-01-01T00:02:00+00:00",
            ),
        ),
        blockage_evidence=BlockageEvidence(execution_slip=True),
    )
    decision = decide_teaching(situation)
    progress = decision.progress_feedback
    assert progress.fatigue_expressed is True
    assert progress.ending_allowed is True
    assert progress.preserved_next_step is not None
    assert (
        "写出完整循环" in progress.preserved_next_step
        or "步骤" in progress.preserved_next_step
    )
    assert decision.intervention.intervention is Intervention.NO_INTERVENTION
    assert decision.question is None
    rendered = render_teaching_decision(decision)
    assert "允许现在结束并保留下一步" in rendered
    assert "不推断心理状态" in rendered
    assert "不设永久标签" in rendered
    assert "已经掌握" not in rendered
    assert "已掌握" not in rendered

    not_tired = decide_teaching(
        TeachingSituation(learner_message="我不累，继续。")
    )
    assert not_tired.progress_feedback.fatigue_expressed is False
    assert not_tired.progress_feedback.ending_allowed is False


def test_switching_to_easier_task_never_claims_original_task_mastered() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="太难了，换一道简单点的题吧。",
            thread_task="写出完整循环",
            attempts=_demo_to_hint_attempts(),
        )
    )
    progress = decision.progress_feedback
    assert progress.simpler_task_requested is True
    assert progress.easier_task_notice is not None
    assert progress.suppressed_reason == "easier_task"
    assert progress.trend is ProgressTrend.SUPPRESSED
    assert progress.concrete_progress is None
    assert progress.mastery_claimed is False
    rendered = render_teaching_decision(decision)
    assert "不声称原难题已掌握" in rendered
    assert "具体进步" not in rendered
    assert "原题已掌握" not in rendered


def test_signals_respect_negation_and_quoted_speech() -> None:
    assert fatigue_expressed("我有点累了") is True
    assert fatigue_expressed("我不累，继续") is False
    assert fatigue_expressed("他说：“我累了”，但我还想继续") is False
    assert easier_task_requested("换一道简单点的题") is True
    assert easier_task_requested("不要换简单题，继续原题") is False


def test_related_progress_fields_are_serialized_without_mastery_claim() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="下一步继续。",
            attempts=_demo_to_hint_attempts(),
        )
    )
    plain = decision.to_dict()
    progress = plain["progress_feedback"]
    assert progress["trend"] == "improved"
    assert progress["mastery_claimed"] is False
    assert progress["permanent_label"] is False
    assert "concrete_progress" in progress


DOCUMENT_ID = "doc-1000"
UNIT_ID = "unit-1000"
REVISION = "rev-1000"
CHUNK_ID = "chunk-1000"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
BASE = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
EXCERPT = "for 循环先写循环头部，再写循环体，最后检查是否更新循环变量。"
QUESTION_STEM = (
    "命题：完整循环包含循环头部、循环体和变量更新这三个部分。"
    "请只输入“正确”或“错误”。"
)


def _learning_table_counts(db_path: Path) -> dict[str, int]:
    tables = (
        "answer_attempts",
        "answer_attempt_idempotency",
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "review_sessions",
        "review_session_responses",
        "review_schedules",
        "study_threads",
        "study_thread_challenges",
        "learning_observations",
    )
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
            for table in tables
            if table in existing
        }


def _seed_database(db_path: Path) -> None:
    init_database(db_path)
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (
                DOCUMENT_ID,
                "Python 循环",
                "loops.md",
                "/tmp/loops.md",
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
                "完整循环",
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
            (CHUNK_ID, DOCUMENT_ID, "完整循环", EXCERPT, TIMESTAMP),
        )
        for index in range(1, 5):
            insert_question(
                conn,
                id=f"q-1000-{index}",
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


@pytest.fixture()
def l2_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    _seed_database(db_path)

    def fake_reading(document_id: str, unit_id: str, *, db_path: object) -> dict:
        _ = db_path
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": REVISION,
            "documentTitle": "Python 循环",
            "unitTitle": "完整循环",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": EXCERPT, "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )
    return db_path


def _submit(
    db_path: Path,
    question_id: str,
    answer: str,
    seconds: int,
    *,
    hint_used: bool | None = False,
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


def _resolve(db_path: Path, seconds: int = 600):
    return resolve_learning_context(
        db_path=db_path,
        document_id=DOCUMENT_ID,
        learning_unit_id=UNIT_ID,
        snapshot_at=(BASE + timedelta(seconds=seconds)).isoformat(timespec="seconds"),
    )


def _entry_services(db_path: Path):
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    return services


def _run_entry_prompt(
    services,
    learning: LearningContext,
    *,
    conversation_id: str,
    message: str,
) -> str:
    services.conversations.create(
        title=conversation_id, conversation_id=conversation_id
    )
    runtime = FakeRuntime(
        script=(scripted_text("按进步反馈回应。"),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="按进步反馈回应。"
        ),
    )
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=conversation_id,
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    return build_prompt(runtime.start_requests[-1])


def _controlled_progress_learning() -> LearningContext:
    return LearningContext(
        learning_state={
            "user_reported": {},
            "system_judged": {},
            "observed": {
                "recentAttempts": {
                    "items": [
                        {
                            "attemptId": "l2-demo",
                            "questionId": "q-control-1",
                            "learningUnitId": UNIT_ID,
                            "result": "wrong",
                            "hintState": {"state": "unknown"},
                            "helpLevel": "partial_demonstration",
                            "occurredAt": "2026-01-01T09:01:00+00:00",
                        },
                        {
                            "attemptId": "l2-hint",
                            "questionId": "q-control-2",
                            "learningUnitId": UNIT_ID,
                            "result": "correct",
                            "hintState": {"state": "shown"},
                            "occurredAt": "2026-01-01T09:02:00+00:00",
                        },
                    ],
                    "count": 2,
                    "countComplete": True,
                    "omitted": 0,
                }
            },
        },
        snapshot_at="2026-01-01T09:03:00+00:00",
    )


def test_l2_repeated_failure_fatigue_direct_answer_and_easier_task_reach_prompt(
    l2_database: Path,
) -> None:
    db_path = l2_database
    _submit(db_path, "q-1000-1", "错误", 60)
    _submit(db_path, "q-1000-2", "错误", 120)
    before = _learning_table_counts(db_path)
    learning = _resolve(db_path, 180)
    assert _learning_table_counts(db_path) == before

    services = _entry_services(db_path)
    shrink_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-1000-shrink",
        message="我还是写不出完整循环，帮帮我。",
    )
    assert "缩小任务：" in shrink_prompt
    assert "先只完成其中一步" in shrink_prompt
    assert "可继续这一步，也可暂停并保留下一步" in shrink_prompt
    assert "不宣称" in shrink_prompt

    fatigue_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-1000-fatigue",
        message="我有点累了，先休息一下吧。",
    )
    assert "允许现在结束并保留下一步" in fatigue_prompt
    assert "不推断心理状态" in fatigue_prompt
    assert "不设永久标签" in fatigue_prompt
    assert "只问这一个问题" not in fatigue_prompt

    direct_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-1000-direct",
        message="直接告诉我答案吧。",
    )
    assert "本轮只直接回应答案或建议" in direct_prompt
    assert "不编造学习趋势或进步结论" in direct_prompt
    assert "进步反馈：具体进步" not in direct_prompt

    easier_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-1000-easier",
        message="太难了，换一道简单点的题吧。",
    )
    assert "不声称原难题已掌握" in easier_prompt
    assert "进步反馈：具体进步" not in easier_prompt
    assert _learning_table_counts(db_path) == before


def test_l2_controlled_same_kind_demo_to_hint_reaches_prompt_without_writes(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    before = _learning_table_counts(db_path)
    learning = _controlled_progress_learning()
    prompt = render_prompt(
        user_input="下一步继续练什么？",
        learning_context=learning.to_wire(),
    )
    assert "进步反馈：具体进步" in prompt
    assert "l2-demo" in prompt and "l2-hint" in prompt
    assert "局部示范" in prompt and "方向提示" in prompt
    assert "进步依据：" in prompt
    assert "不代表长期趋势" in prompt
    assert "不宣称" in prompt
    assert _learning_table_counts(db_path) == before

    services = _entry_services(db_path)
    entry_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-1000-controlled",
        message="下一步继续练什么？",
    )
    assert "进步反馈：具体进步" in entry_prompt
    assert "进步依据：" in entry_prompt
    assert "不宣称" in entry_prompt
    assert _learning_table_counts(db_path) == before


def test_l2_unrelated_correct_attempt_does_not_claim_original_task_mastered(
    l2_database: Path,
) -> None:
    db_path = l2_database
    _submit(db_path, "q-1000-1", "错误", 60)
    _submit(db_path, "q-1000-2", "错误", 120)
    _submit(db_path, "q-1000-3", "正确", 180, hint_used=True)
    learning = _resolve(db_path, 240)
    decision = decide_from_learning_context(
        learning.to_wire(), learner_message="我换了个简单任务做对了。"
    )
    progress = decision.progress_feedback
    assert progress.mastery_claimed is False
    assert progress.concrete_progress is None
    rendered = render_teaching_decision(decision)
    assert "具体进步" not in rendered
    assert "已掌握" not in rendered
