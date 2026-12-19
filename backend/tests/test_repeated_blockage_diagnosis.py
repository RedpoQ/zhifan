"""#994: minimal distinguishers for repeated wrong answers and cause-specific next steps.

L1 asserts the deterministic teaching-decision owner on structured evidence.
L2 replays the same paths through the real Answer/self-test/study-thread
context, prompt renderer and conversation run entry on controlled data, with
no real model provider and no learning-fact writes from read or decision paths.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services import answer_service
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
    BlockageCause,
    BlockageEvidence,
    Intervention,
    PrerequisiteFact,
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


def _wrong_attempts(
    count: int, *, same_question: bool = False, result: str = "wrong"
) -> tuple[AttemptFact, ...]:
    return tuple(
        AttemptFact(
            attempt_id=f"attempt-{index}",
            question_id="q-1" if same_question else f"q-{index}",
            thread_id="thread-1",
            result=result,
            occurred_at=f"2026-01-01T00:0{index}:00+00:00",
        )
        for index in range(count)
    )


SAME_HELP = "我递归听了三遍还是写不出阶乘，帮我看看到底卡在哪。"


@pytest.mark.parametrize(
    ("evidence", "cause", "intervention", "next_step_markers"),
    [
        (
            BlockageEvidence(prerequisite_gap=True),
            BlockageCause.PREREQUISITE_KNOWLEDGE,
            Intervention.DEMONSTRATION,
            ("函数", "返回", "小示范"),
        ),
        (
            BlockageEvidence(understanding_gap=True),
            BlockageCause.UNDERSTANDING,
            Intervention.EXPLANATION,
            ("换场景", "应用"),
        ),
        (
            BlockageEvidence(retrieval_difficulty=True),
            BlockageCause.RETRIEVAL,
            Intervention.INDEPENDENT_ATTEMPT,
            ("闭卷", "提取"),
        ),
        (
            BlockageEvidence(execution_slip=True),
            BlockageCause.EXECUTION,
            Intervention.HINT,
            ("步骤", "操作"),
        ),
    ],
)
def test_four_repeated_wrong_causes_have_distinct_next_steps(
    evidence: BlockageEvidence,
    cause: BlockageCause,
    intervention: Intervention,
    next_step_markers: tuple[str, ...],
) -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message=SAME_HELP,
            attempts=_wrong_attempts(2),
            blockage_evidence=evidence,
        )
    )
    blockage = decision.performance.blockage
    assert blockage.reviewed is True
    assert blockage.cause is cause
    assert blockage.single_question is None
    assert blockage.next_step is not None
    for marker in next_step_markers:
        assert marker in blockage.next_step
    assert decision.question is None
    assert decision.intervention.intervention is intervention
    rendered = render_teaching_decision(decision)
    assert "受阻复核" in rendered
    assert "下一步路径：" in rendered


def test_same_help_with_two_evidences_gets_function_return_demo_vs_new_scenario() -> None:
    prerequisite = decide_teaching(
        TeachingSituation(
            learner_message=SAME_HELP,
            attempts=_wrong_attempts(2),
            blockage_evidence=BlockageEvidence(prerequisite_gap=True),
        )
    )
    understanding = decide_teaching(
        TeachingSituation(
            learner_message=SAME_HELP,
            attempts=_wrong_attempts(2),
            blockage_evidence=BlockageEvidence(understanding_gap=True),
        )
    )
    assert prerequisite.performance.blockage.cause is BlockageCause.PREREQUISITE_KNOWLEDGE
    assert understanding.performance.blockage.cause is BlockageCause.UNDERSTANDING
    assert prerequisite.question is None
    assert understanding.question is None
    demo_text = prerequisite.performance.blockage.next_step or ""
    transfer_text = understanding.performance.blockage.next_step or ""
    assert "函数" in demo_text and "返回" in demo_text and "小示范" in demo_text
    assert "换场景" in transfer_text and "应用" in transfer_text
    assert demo_text != transfer_text
    assert render_teaching_decision(prerequisite) != render_teaching_decision(
        understanding
    )


def test_insufficient_evidence_asks_one_minimal_question_and_preserves_unknown() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="我还是不会，帮帮我。",
            attempts=_wrong_attempts(3),
        )
    )
    blockage = decision.performance.blockage
    assert blockage.reviewed is True
    assert blockage.cause is None
    assert blockage.candidates == ()
    assert blockage.minimal_distinguisher == "single_question"
    assert blockage.single_question == BLOCKAGE_MINIMAL_QUESTION
    assert "前置缺失" in BLOCKAGE_MINIMAL_QUESTION
    assert "概念误解" in BLOCKAGE_MINIMAL_QUESTION
    assert "提取困难" in BLOCKAGE_MINIMAL_QUESTION
    assert "操作受阻" in BLOCKAGE_MINIMAL_QUESTION
    assert decision.question == BLOCKAGE_MINIMAL_QUESTION
    assert decision.question_about == "blockage"
    assert decision.performance.concept_attribution == "unknown"
    rendered = render_teaching_decision(decision)
    assert "受阻复核：尚未区分" in rendered
    assert "只问这一个问题" in rendered
    assert "受阻复核：前置缺失" not in rendered
    assert "受阻复核：概念误解" not in rendered


def test_different_questions_consecutive_wrong_are_not_attributed_to_one_cause() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="这几道题我都错了，帮我看看。",
            attempts=_wrong_attempts(3),
        )
    )
    assert decision.performance.wrong_scope == "same_thread"
    assert decision.performance.concept_attribution == "unknown"
    assert decision.performance.blockage.cause is None
    assert decision.question == BLOCKAGE_MINIMAL_QUESTION


def test_unable_to_answer_and_ambiguous_statement_do_not_force_ability_attribution() -> (
    None
):
    unable = decide_teaching(
        TeachingSituation(
            learner_message="我答不上来。",
            attempts=_wrong_attempts(2, result="unknown"),
        )
    )
    assert unable.performance.consecutive_wrong == 0
    assert unable.performance.blockage.reviewed is False
    assert unable.performance.blockage.cause is None

    ambiguous = decide_teaching(
        TeachingSituation(
            learner_message="我觉得这道题题意有点含糊。",
            attempts=_wrong_attempts(2),
        )
    )
    assert ambiguous.performance.blockage.cause is BlockageCause.PROBLEM_STATEMENT
    assert ambiguous.performance.blockage.cause not in {
        BlockageCause.PREREQUISITE_KNOWLEDGE,
        BlockageCause.UNDERSTANDING,
        BlockageCause.RETRIEVAL,
        BlockageCause.EXECUTION,
    }
    assert ambiguous.question is None
    rendered = render_teaching_decision(ambiguous)
    assert "题意含糊" in rendered
    assert "前置缺失" not in rendered


def test_unknown_prerequisite_alone_is_not_attributed_as_cause() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="这几题我都错了。",
            attempts=_wrong_attempts(2),
            prerequisites=(PrerequisiteFact("函数调用与返回值", "unknown"),),
        )
    )
    blockage = decision.performance.blockage
    assert blockage.reviewed is True
    assert blockage.cause is None
    assert blockage.single_question == BLOCKAGE_MINIMAL_QUESTION
    assert decision.question == BLOCKAGE_MINIMAL_QUESTION
    assert "前置知识未确认" in "；".join(blockage.evidence)


def test_conflicting_evidence_keeps_unknown_and_asks_distinguisher() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message=SAME_HELP,
            attempts=_wrong_attempts(2),
            blockage_evidence=BlockageEvidence(
                prerequisite_gap=True, understanding_gap=True
            ),
        )
    )
    blockage = decision.performance.blockage
    assert blockage.cause is None
    assert set(blockage.candidates) == {
        BlockageCause.PREREQUISITE_KNOWLEDGE,
        BlockageCause.UNDERSTANDING,
    }
    assert blockage.single_question == BLOCKAGE_MINIMAL_QUESTION
    assert decision.question == BLOCKAGE_MINIMAL_QUESTION
    assert decision.question_about == "blockage"


def test_retrieval_evidence_is_detected_from_current_words_only() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="这个我学过，但闭卷时想不起来。",
            attempts=_wrong_attempts(2),
        )
    )
    assert decision.performance.blockage.cause is BlockageCause.RETRIEVAL
    assert decision.intervention.intervention is Intervention.INDEPENDENT_ATTEMPT
    assert decision.question is None


def test_direct_answer_or_pause_overrides_blockage_question() -> None:
    situation = TeachingSituation(
        learner_message="先暂停一下，我答不上来。",
        attempts=_wrong_attempts(2),
    )
    paused = decide_teaching(situation)
    assert paused.question is None
    assert paused.intervention.intervention is Intervention.NO_INTERVENTION

    direct = decide_teaching(
        replace(situation, learner_message="别问了，直接告诉我答案。")
    )
    assert direct.question is None
    assert direct.control.answer_first is True


DOCUMENT_ID = "doc-994"
UNIT_ID = "unit-994"
REVISION = "rev-994"
CHUNK_ID = "chunk-994"
THREAD_ID = "thread-994"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
BASE = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
EXCERPT = "递归函数 fact(n) 先调用 fact(n-1)，返回后再乘以 n。普通函数调用先绑定参数并返回。"


def _learning_table_counts(db_path: Path) -> dict[str, int]:
    tables = (
        "answer_attempts",
        "answer_attempt_idempotency",
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "release_review_attempts",
        "answer_attempt_reviews",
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


def _seed_994_database(db_path: Path) -> None:
    init_database(db_path)
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (
                DOCUMENT_ID,
                "递归与函数调用",
                "recursion.md",
                "/tmp/recursion.md",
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
                "递归返回顺序",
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
            (CHUNK_ID, DOCUMENT_ID, "递归返回顺序", EXCERPT, TIMESTAMP),
        )
        for index in (1, 2):
            insert_question(
                conn,
                id=f"q-994-{index}",
                learning_unit_id=UNIT_ID,
                type="judgment",
                stem="命题：递归调用包含先完成内层再计算外层。请只输入“正确”或“错误”。",
                answer="正确",
                explanation="递归先完成内层调用并返回，再计算外层。",
                source_refs_json="[]",
                difficulty="L2",
                created_at=TIMESTAMP,
            )
        conn.commit()


@pytest.fixture()
def l2_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    _seed_994_database(db_path)

    def fake_reading(document_id: str, unit_id: str, *, db_path: object) -> dict:
        _ = db_path
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": REVISION,
            "documentTitle": "递归与函数调用",
            "unitTitle": "递归返回顺序",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": EXCERPT, "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        for index in (1, 2):
            answer_service.submit_answer_in_connection(
                conn,
                f"q-994-{index}",
                "错误",
                timestamp=(BASE + timedelta(seconds=60 * index)).isoformat(
                    timespec="seconds"
                ),
            )
        conn.commit()
    return db_path


def _run_entry(
    services,
    runtime: FakeRuntime,
    *,
    conversation_id: str,
    learning,
    user_input: str,
):
    return start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=conversation_id,
        user_input=user_input,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )


def _scripted_runtime(reply: str) -> FakeRuntime:
    return FakeRuntime(
        script=(scripted_text(reply),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=reply
        ),
    )


def test_l2_two_evidences_replay_demo_and_new_scenario_without_learning_writes(
    l2_database: Path,
) -> None:
    db_path = l2_database
    before = _learning_table_counts(db_path)
    learning = resolve_learning_context(
        db_path=db_path,
        document_id=DOCUMENT_ID,
        learning_unit_id=UNIT_ID,
        snapshot_at=(BASE + timedelta(minutes=10)).isoformat(timespec="seconds"),
    )
    assert _learning_table_counts(db_path) == before

    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(title="994-a", conversation_id="conv-994-a")
    services.conversations.create(title="994-b", conversation_id="conv-994-b")

    prereq_runtime = _scripted_runtime("先做一个函数返回的小示范，再回递归。")
    _run_entry(
        services,
        prereq_runtime,
        conversation_id="conv-994-a",
        learning=learning,
        user_input="我递归听了三遍还是写不出阶乘，函数基础忘了。",
    )
    prereq_prompt = build_prompt(prereq_runtime.start_requests[-1])
    assert "受阻复核：前置缺失" in prereq_prompt
    assert "函数返回" in prereq_prompt and "小示范" in prereq_prompt
    assert "只问这一个问题" not in prereq_prompt
    assert "前置缺失" in BLOCKAGE_MINIMAL_QUESTION

    understanding_runtime = _scripted_runtime("换场景应用一个同构任务。")
    _run_entry(
        services,
        understanding_runtime,
        conversation_id="conv-994-b",
        learning=learning,
        user_input="我递归听了三遍还是写不出阶乘，概念没理解。",
    )
    understanding_prompt = build_prompt(understanding_runtime.start_requests[-1])
    assert "受阻复核：概念误解" in understanding_prompt
    assert "换场景应用" in understanding_prompt
    assert "只问这一个问题" not in understanding_prompt
    assert prereq_prompt != understanding_prompt

    services.conversations.create(title="994-c", conversation_id="conv-994-c")
    unclear_runtime = _scripted_runtime("先确认卡在哪一步。")
    _run_entry(
        services,
        unclear_runtime,
        conversation_id="conv-994-c",
        learning=learning,
        user_input="我递归听了三遍还是写不出阶乘，帮帮我。",
    )
    unclear_prompt = build_prompt(unclear_runtime.start_requests[-1])
    assert "受阻复核：尚未区分" in unclear_prompt
    assert "只问这一个问题" in unclear_prompt
    assert BLOCKAGE_MINIMAL_QUESTION in unclear_prompt
    assert "受阻复核：前置缺失" not in unclear_prompt
    assert "受阻复核：概念误解" not in unclear_prompt
    assert _learning_table_counts(db_path) == before


def test_l2_controlled_context_read_and_decision_write_no_learning_facts(
    l2_database: Path,
) -> None:
    db_path = l2_database
    before = _learning_table_counts(db_path)
    context = resolve_learning_context(
        db_path=db_path,
        document_id=DOCUMENT_ID,
        learning_unit_id=UNIT_ID,
        snapshot_at=(BASE + timedelta(minutes=10)).isoformat(timespec="seconds"),
    ).to_wire()
    decision = decide_from_learning_context(
        context, learner_message="我下一步该怎么办？"
    )
    prompt = render_prompt(user_input="我下一步该怎么办？", learning_context=context)
    assert decision.performance.consecutive_wrong == 2
    assert decision.performance.wrong_scope == "mixed"
    assert decision.performance.blockage.cause is None
    assert decision.question == BLOCKAGE_MINIMAL_QUESTION
    assert "受阻复核：尚未区分" in prompt
    assert _learning_table_counts(db_path) == before
