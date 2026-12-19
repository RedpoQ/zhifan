"""#999: graded help from waiting to full demonstration over recorded facts.

L1 pins the deterministic teaching-decision owner on the six help levels, the
four visibility states, success-reduces / repeated-blockage-restores behavior
and the guard that it never escalates or shrinks help by turn count. L2 replays
the same paths through real Answer and review-session records, the learning
context resolver, prompt renderer and conversation-run entry on controlled
synthetic data. No real model provider or learner data participates; L3 remains
NOT RUN.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services import answer_service, review_session_service
from app.services.agent import learning_context
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import build_prompt, render_prompt
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.teaching import TeachingMode
from app.services.agent.teaching_decision import (
    BLOCKAGE_MINIMAL_QUESTION,
    AttemptFact,
    BlockageEvidence,
    HelpLevel,
    HelpVisibility,
    ImmediateIntent,
    Intervention,
    TeachingSituation,
    decide_from_learning_context,
    decide_teaching,
    render_teaching_decision,
)
from app.services.agent_store_sqlite import build_store
from app.services.hint_state_projection import review_hint_state
from app.storage import database
from app.storage.database import init_database
from app.storage.repositories import insert_question
from tests.agent_support import default_profile, make_services


def _attempt(
    attempt_id: str,
    result: str,
    *,
    hint_state: str = "unknown",
    hint_source: str | None = None,
    question_id: str = "q-1",
    occurred_at: str = "2026-01-01T00:01:00+00:00",
) -> AttemptFact:
    return AttemptFact(
        attempt_id=attempt_id,
        question_id=question_id,
        thread_id="thread-1",
        result=result,
        hint_state=hint_state,
        hint_source=hint_source,
        occurred_at=occurred_at,
    )


def test_six_graded_help_levels_follow_explicit_request_and_guard_answers() -> None:
    cases = [
        (
            "我先自己试试，先别提示。",
            HelpLevel.WAIT,
            True,
            False,
            "等待",
        ),
        (
            "引导我观察这道题该看哪里。",
            HelpLevel.GUIDED_OBSERVATION,
            True,
            False,
            "引导观察",
        ),
        (
            "别直接告诉我答案，给个提示。",
            HelpLevel.DIRECTIONAL_HINT,
            True,
            False,
            "方向提示",
        ),
        (
            "先告诉我这道题的关键知识点。",
            HelpLevel.KEY_KNOWLEDGE,
            True,
            False,
            "关键知识",
        ),
        (
            "先局部示范第一步就好。",
            HelpLevel.PARTIAL_DEMONSTRATION,
            True,
            True,
            "局部示范",
        ),
        (
            "请完整演示一遍。",
            HelpLevel.FULL_DEMONSTRATION,
            False,
            True,
            "完整演示",
        ),
    ]
    for message, level, withhold, demo, label in cases:
        decision = decide_teaching(TeachingSituation(learner_message=message))
        help_decision = decision.help
        assert help_decision.level is level, message
        assert help_decision.withhold_key_answer is withhold, message
        assert help_decision.demonstration_allowed is demo, message
        assert help_decision.independence_claimed is False
        rendered = render_teaching_decision(decision)
        assert f"分级帮助：{label}" in rendered
        assert "不按回合数固定升降" in rendered
        if withhold:
            assert "不透露关键答案或完整解法" in rendered
        else:
            assert "不透露关键答案或完整解法" not in rendered
        if demo:
            assert "允许直接示范" in rendered
        else:
            assert "允许直接示范" not in rendered


def test_hint_only_keeps_answer_withheld_and_explicit_demo_allows_direct_demo() -> None:
    hint = decide_teaching(
        TeachingSituation(learner_message="别直接告诉我答案，给个提示。")
    )
    assert hint.control.intent is ImmediateIntent.HINT_ONLY
    assert hint.intervention.intervention is Intervention.HINT
    assert hint.help.level is HelpLevel.DIRECTIONAL_HINT
    assert hint.help.visibility is HelpVisibility.PROVIDED
    assert hint.help.withhold_key_answer is True
    assert hint.help.demonstration_allowed is False
    hint_render = render_teaching_decision(hint)
    assert "本轮仅给提示" in hint_render
    assert "不透露关键答案或完整解法" in hint_render
    assert "本轮先直接给出答案或建议" not in hint_render
    assert "允许直接示范" not in hint_render

    demo = decide_teaching(TeachingSituation(learner_message="请完整演示一遍。"))
    assert demo.help.level is HelpLevel.FULL_DEMONSTRATION
    assert demo.help.withhold_key_answer is False
    assert demo.help.demonstration_allowed is True
    assert demo.intervention.intervention is Intervention.DEMONSTRATION
    demo_render = render_teaching_decision(demo)
    assert "分级帮助：完整演示" in demo_render
    assert "明确要求示范/演示时允许直接示范" in demo_render
    assert "不透露关键答案或完整解法" not in demo_render


def test_success_reduces_help_on_next_variant_and_visibility_stays_distinct() -> None:
    assisted = decide_teaching(
        TeachingSituation(
            learner_message="下一道题继续。",
            attempts=(
                _attempt(
                    "a-2",
                    "correct",
                    hint_state="shown",
                    hint_source="standard_retrieval",
                    occurred_at="2026-01-01T00:02:00+00:00",
                ),
            ),
        )
    )
    assert assisted.help.level is HelpLevel.GUIDED_OBSERVATION
    assert assisted.help.reduced_after_success is True
    assert assisted.help.visibility is HelpVisibility.VIEWED
    assert assisted.help.independence_claimed is False
    assert assisted.performance.independence_claimed is False
    assisted_render = render_teaching_decision(assisted)
    assert "上一题已成功，下一道变式减少帮助" in assisted_render
    assert "可见性：查看" in assisted_render

    explicit_no_hint = decide_teaching(
        TeachingSituation(
            learner_message="下一道题继续。",
            attempts=(
                _attempt(
                    "a-3",
                    "correct",
                    hint_state="not_recorded",
                    occurred_at="2026-01-01T00:03:00+00:00",
                ),
            ),
        )
    )
    assert explicit_no_hint.help.level is HelpLevel.WAIT
    assert explicit_no_hint.help.reduced_after_success is True
    assert explicit_no_hint.help.visibility is HelpVisibility.UNKNOWN
    assert explicit_no_hint.help.independence_claimed is False
    assert explicit_no_hint.performance.independence_claimed is False
    no_hint_render = render_teaching_decision(explicit_no_hint)
    assert "可见性：未知" in no_hint_render
    assert "未记录提示不等于证明完全独立" in no_hint_render

    unknown_state = decide_teaching(
        TeachingSituation(
            learner_message="下一道题继续。",
            attempts=(_attempt("a-4", "correct", hint_state="unknown"),),
        )
    )
    assert unknown_state.help.level is HelpLevel.GUIDED_OBSERVATION
    assert unknown_state.help.visibility is HelpVisibility.UNKNOWN
    assert "可见性：未知" in render_teaching_decision(unknown_state)


def test_self_reported_help_visibility_is_not_an_app_view_record() -> None:
    decision = decide_teaching(
        TeachingSituation(learner_message="我刚才看了你给的提示，还是不太懂。")
    )
    assert decision.help.visibility is HelpVisibility.SELF_REPORTED
    rendered = render_teaching_decision(decision)
    assert "可见性：自述" in rendered
    assert "不是应用内查看记录" in rendered
    assert "可见性：查看" not in rendered
    assert decision.help.independence_claimed is False


def test_repeated_blockage_restores_support_without_fixed_turn_escalation() -> None:
    def wrong_streak(
        count: int,
        evidence: BlockageEvidence | None = None,
        *,
        message: str = "我还是不会，帮帮我。",
    ):
        attempts = tuple(
            _attempt(
                f"w-{index}",
                "wrong",
                question_id=f"q-{index}",
                occurred_at=f"2026-01-01T00:{index:02d}:00+00:00",
            )
            for index in range(1, count + 1)
        )
        return decide_teaching(
            TeachingSituation(
                learner_message=message,
                attempts=attempts,
                blockage_evidence=evidence,
            )
        )

    two = wrong_streak(2, BlockageEvidence(understanding_gap=True))
    five = wrong_streak(5, BlockageEvidence(understanding_gap=True))
    assert two.help.level is HelpLevel.KEY_KNOWLEDGE
    assert five.help.level is HelpLevel.KEY_KNOWLEDGE
    assert two.help.restored_support is True
    assert five.help.restored_support is True
    assert "反复受阻，恢复支持" in render_teaching_decision(two)
    assert "反复受阻，恢复支持" in render_teaching_decision(five)

    prerequisite = wrong_streak(2, BlockageEvidence(prerequisite_gap=True))
    assert prerequisite.help.level is HelpLevel.PARTIAL_DEMONSTRATION
    execution = wrong_streak(2, BlockageEvidence(execution_slip=True))
    assert execution.help.level is HelpLevel.PARTIAL_DEMONSTRATION
    retrieval = wrong_streak(2, BlockageEvidence(retrieval_difficulty=True))
    assert retrieval.help.level is HelpLevel.GUIDED_OBSERVATION
    unclear = wrong_streak(2)
    assert unclear.help.level is HelpLevel.GUIDED_OBSERVATION
    assert unclear.question == BLOCKAGE_MINIMAL_QUESTION

    one_wrong = wrong_streak(1, message="我答错了。")
    assert one_wrong.help.level is HelpLevel.WAIT
    assert one_wrong.help.restored_support is False

    repeated_correct = decide_teaching(
        TeachingSituation(
            attempts=tuple(
                _attempt(
                    f"c-{index}",
                    "correct",
                    hint_state="not_recorded",
                    question_id=f"q-{index}",
                    occurred_at=f"2026-01-01T00:0{index}:00+00:00",
                )
                for index in range(1, 4)
            )
        )
    )
    assert repeated_correct.help.level is HelpLevel.WAIT
    assert repeated_correct.performance.independence_claimed is False


def test_restored_support_after_a_reduced_success_uses_current_wrongs() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="这题我又卡住了。",
            attempts=(
                _attempt(
                    "a-newest-wrong",
                    "wrong",
                    question_id="q-3",
                    occurred_at="2026-01-01T00:04:00+00:00",
                ),
                _attempt(
                    "a-second-wrong",
                    "wrong",
                    question_id="q-2",
                    occurred_at="2026-01-01T00:03:00+00:00",
                ),
                _attempt(
                    "a-older-correct",
                    "correct",
                    hint_state="not_recorded",
                    question_id="q-1",
                    occurred_at="2026-01-01T00:02:00+00:00",
                ),
            ),
            blockage_evidence=BlockageEvidence(understanding_gap=True),
        )
    )
    assert decision.help.level is HelpLevel.KEY_KNOWLEDGE
    assert decision.help.restored_support is True
    assert decision.help.reduced_after_success is False


DOCUMENT_ID = "doc-999"
UNIT_ID = "unit-999"
REVISION = "rev-999"
CHUNK_ID = "chunk-999"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
BASE = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
EXCERPT = "浅拷贝只复制外层列表，嵌套列表仍共享同一个内层列表。"
QUESTION_STEM = (
    "命题：浅拷贝复制外层列表时，内层列表与原来的内层列表相同。"
    "请只输入“正确”或“错误”。"
)


def _seed_database(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    init_database(db_path)
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (
                DOCUMENT_ID,
                "Python 浅拷贝",
                "shallow.md",
                "/tmp/shallow.md",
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
                "嵌套列表浅拷贝",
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
            (CHUNK_ID, DOCUMENT_ID, "嵌套列表浅拷贝", EXCERPT, TIMESTAMP),
        )
        for index in range(1, 5):
            insert_question(
                conn,
                id=f"q-999-{index}",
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
            "documentTitle": "Python 浅拷贝",
            "unitTitle": "嵌套列表浅拷贝",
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


def _table_counts(db_path: Path) -> dict[str, int]:
    tables = (
        "answer_attempts",
        "answer_attempt_idempotency",
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "review_sessions",
        "review_session_hints",
        "review_session_responses",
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


def _resolve(db_path: Path, seconds: int = 600):
    return resolve_learning_context(
        db_path=db_path,
        document_id=DOCUMENT_ID,
        learning_unit_id=UNIT_ID,
        snapshot_at=(BASE + timedelta(seconds=seconds)).isoformat(timespec="seconds"),
    )


def _scripted_runtime(reply: str) -> FakeRuntime:
    return FakeRuntime(
        script=(scripted_text(reply),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=reply
        ),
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
    learning,
    *,
    conversation_id: str,
    message: str,
) -> str:
    services.conversations.create(
        title=conversation_id, conversation_id=conversation_id
    )
    runtime = _scripted_runtime("按分级帮助决策回应。")
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=conversation_id,
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    return build_prompt(runtime.start_requests[-1])


def test_l2_hint_request_and_explicit_demo_reach_prompt_through_real_entry(
    l2_database: Path,
) -> None:
    db_path = l2_database
    before = _table_counts(db_path)
    learning = _resolve(db_path)
    assert _table_counts(db_path) == before

    services = _entry_services(db_path)
    hint_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-999-hint",
        message="别直接告诉我答案，给个提示。",
    )
    assert "分级帮助：方向提示" in hint_prompt
    assert "可见性：提供" in hint_prompt
    assert "不透露关键答案或完整解法" in hint_prompt
    assert "本轮仅给提示" in hint_prompt
    assert "允许直接示范" not in hint_prompt
    assert "不按回合数固定升降" in hint_prompt

    demo_prompt = _run_entry_prompt(
        services,
        learning,
        conversation_id="conv-999-demo",
        message="请完整演示一遍。",
    )
    assert "分级帮助：完整演示" in demo_prompt
    assert "明确要求示范/演示时允许直接示范" in demo_prompt
    assert "本轮干预：示范" in demo_prompt
    assert "不透露关键答案或完整解法" not in demo_prompt
    assert _table_counts(db_path) == before


def test_l2_assisted_success_and_new_question_unaided_readback_stay_separate(
    l2_database: Path,
) -> None:
    db_path = l2_database
    _submit(db_path, "q-999-3", "正确", 60, hint_used=True)
    assisted = _resolve(db_path, 120)
    assisted_items = {
        item["questionId"]: item
        for item in assisted.learning_state["observed"]["recentAttempts"]["items"]
    }
    assert assisted_items["q-999-3"]["hintState"]["state"] == "shown"

    before_read = _table_counts(db_path)
    assisted_decision = decide_from_learning_context(
        assisted.to_wire(), learner_message="下一道题继续。"
    )
    assert assisted_decision.help.level is HelpLevel.GUIDED_OBSERVATION
    assert assisted_decision.help.visibility is HelpVisibility.VIEWED
    assert assisted_decision.help.reduced_after_success is True
    assert assisted_decision.help.independence_claimed is False
    assisted_prompt = render_prompt(
        user_input="下一道题继续。",
        learning_context=assisted.to_wire(),
    )
    assert "上一题已成功，下一道变式减少帮助" in assisted_prompt
    assert "可见性：查看" in assisted_prompt
    assert "不宣称独立表现" in assisted_prompt
    assert _table_counts(db_path) == before_read

    _submit(db_path, "q-999-4", "正确", 180, hint_used=False)
    before_read = _table_counts(db_path)
    new_question = _resolve(db_path, 240)
    items = {
        item["questionId"]: item
        for item in new_question.learning_state["observed"]["recentAttempts"]["items"]
    }
    assert items["q-999-3"]["hintState"]["state"] == "shown"
    assert items["q-999-4"]["hintState"]["state"] == "not_recorded"
    decision = decide_from_learning_context(
        new_question.to_wire(), learner_message="下一道题继续。"
    )
    assert decision.help.level is HelpLevel.WAIT
    assert decision.help.visibility is HelpVisibility.UNKNOWN
    assert decision.help.independence_claimed is False
    assert decision.performance.independence_claimed is False
    assert decision.help.hint_state == "not_recorded"
    prompt = render_prompt(
        user_input="下一道题继续。",
        learning_context=new_question.to_wire(),
    )
    assert "可见性：未知" in prompt
    assert "未记录提示不等于证明完全独立" in prompt
    assert "可见性：查看" not in prompt
    assert _table_counts(db_path) == before_read

    entry_services = _entry_services(db_path)
    entry_prompt = _run_entry_prompt(
        entry_services,
        new_question,
        conversation_id="conv-999-next",
        message="下一道题继续。",
    )
    assert "可见性：未知" in entry_prompt
    assert "未记录提示不等于证明完全独立" in entry_prompt
    assert _table_counts(db_path) == before_read


def test_l2_repeated_wrong_restores_support_and_self_report_keeps_unknown_state(
    l2_database: Path,
) -> None:
    db_path = l2_database
    _submit(db_path, "q-999-1", "错误", 60, hint_used=False)
    one_wrong = _resolve(db_path, 120)
    decision_one = decide_from_learning_context(
        one_wrong.to_wire(), learner_message="我答错了。"
    )
    assert decision_one.help.level is HelpLevel.WAIT
    assert decision_one.help.visibility is HelpVisibility.UNKNOWN
    assert decision_one.help.restored_support is False
    prompt_one = render_prompt(
        user_input="我答错了。", learning_context=one_wrong.to_wire()
    )
    assert "未记录提示不等于证明完全独立" in prompt_one

    _submit(db_path, "q-999-2", "错误", 180, hint_used=False)
    two_wrong = _resolve(db_path, 240)
    decision_two = decide_from_learning_context(
        two_wrong.to_wire(), learner_message="我还是不会，帮帮我。"
    )
    assert decision_two.help.level in {
        HelpLevel.GUIDED_OBSERVATION,
        HelpLevel.KEY_KNOWLEDGE,
        HelpLevel.PARTIAL_DEMONSTRATION,
    }
    assert decision_two.help.restored_support is True
    assert decision_two.help.independence_claimed is False
    assert decision_two.question == BLOCKAGE_MINIMAL_QUESTION
    prompt_two = render_prompt(
        user_input="我还是不会，帮帮我。", learning_context=two_wrong.to_wire()
    )
    assert "反复受阻，恢复支持" in prompt_two
    assert "只问这一个问题" in prompt_two

    _submit(db_path, "q-999-3", "错误", 300, hint_used=None)
    unknown = _resolve(db_path, 360)
    unknown_items = {
        item["questionId"]: item
        for item in unknown.learning_state["observed"]["recentAttempts"]["items"]
    }
    assert unknown_items["q-999-3"]["hintState"]["state"] == "unknown"
    self_report = decide_from_learning_context(
        unknown.to_wire(), learner_message="我刚才看了你给的提示。"
    )
    assert self_report.help.visibility is HelpVisibility.SELF_REPORTED
    self_report_prompt = render_prompt(
        user_input="我刚才看了你给的提示。", learning_context=unknown.to_wire()
    )
    assert "可见性：自述" in self_report_prompt
    assert "不是应用内查看记录" in self_report_prompt


def test_l2_review_hint_record_is_viewed_and_not_confused_with_unknown(
    l2_database: Path,
) -> None:
    db_path = l2_database
    created = review_session_service.create_session(
        scope_kind="resource_section",
        scope={"documentId": DOCUMENT_ID, "unitId": UNIT_ID},
        db_path=db_path,
    )["session"]
    session = review_session_service.activate_session(
        created["id"], db_path=db_path, expected_revision=created["revision"]
    )
    prompt = review_session_service.record_prompt(
        session["id"],
        interaction="explain",
        origin="user",
        body="浅拷贝和深拷贝对嵌套列表有什么不同？",
        db_path=db_path,
    )["prompt"]
    hint = review_session_service.record_hint(
        session["id"],
        prompt_id=prompt["id"],
        level=1,
        body="先看内层列表是否被重新创建。",
        db_path=db_path,
    )["hint"]
    response = review_session_service.record_response(
        session["id"],
        prompt_id=prompt["id"],
        body="浅拷贝仍然共享内层列表。",
        hint_used=True,
        db_path=db_path,
    )["response"]
    assert hint["level"] == 1
    assert response["hintState"]["state"] == "shown"
    assert response["hintState"]["source"] == "review"
    view = review_hint_state(
        response,
        session_id=session["id"],
        prompt_id=prompt["id"],
        response_id=response["id"],
    )
    assert view["state"] == "shown"

    learning = _resolve(db_path, 600)
    review_state = learning.learning_state["observed"]["review"]
    assert review_state["lastAnswerHintState"]["state"] == "shown"
    decision = decide_from_learning_context(
        learning.to_wire(), learner_message="下一步怎么办？"
    )
    assert decision.help.visibility is HelpVisibility.VIEWED
    prompt_text = render_prompt(
        user_input="下一步怎么办？", learning_context=learning.to_wire()
    )
    assert "可见性：查看" in prompt_text
    assert "可见性：未知" not in prompt_text

    detail = review_session_service.get_session(session["id"], db_path=db_path)
    assert detail["records"]["hints"][0]["revealedAt"]
    assert detail["records"]["hints"][0]["level"] == 1
