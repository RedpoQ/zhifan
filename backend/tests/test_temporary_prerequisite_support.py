"""#995: temporary prerequisite bridge from authorized prior experience.

L1 asserts the deterministic teaching-decision owner on structured facts.
L2 drives the same path through the real study-thread checkpoint writer,
learning-context projection, prompt renderer and conversation-run entry on
controlled SQL/Excel data. No model provider is called and read/decision paths
write no learning facts.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services import answer_service, study_thread_service
from app.services.agent import learning_context, memory_control
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import build_prompt, render_prompt
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.teaching import TeachingMode
from app.services.agent.teaching_decision import (
    AttemptFact,
    PriorKnowledgeFact,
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

SQL_TASK = "写出订单与明细的 SQL 连接查询，并解释一对多时为什么行数变多"
SQL_ATTEMPT = AttemptFact(
    attempt_id="attempt-995",
    question_id="q-995",
    thread_id="thread-995",
    stem="写出订单连接查询",
    user_answer="SELECT * FROM orders JOIN order_items ON orders.id = order_items.order_id",
    result="wrong",
    occurred_at="2026-01-01T00:02:00+00:00",
)


def test_authorized_excel_experience_bridges_sql_join_and_returns_to_query() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="SQL 连接卡住了，先补我现在需要的那一步前置，再回到刚才的查询。",
            thread_task=SQL_TASK,
            attempts=(SQL_ATTEMPT,),
            prior_knowledge=(
                PriorKnowledgeFact(
                    domain="Excel",
                    familiar_concept="用 VLOOKUP 按订单号查找对应行",
                    target_concept="SQL 连接查询",
                    shared_property="按同一个键查找并匹配对应记录",
                    non_transferable=(
                        "VLOOKUP 默认只返回一个匹配，一对多连接会返回多行",
                    ),
                ),
            ),
        )
    )

    plan = decision.personalization.temporary_prerequisite
    assert plan is not None
    assert "SQL" in plan.for_action
    assert plan.bridge is not None
    assert plan.bridge.domain == "Excel"
    assert "VLOOKUP" in plan.bridge.familiar_concept
    assert plan.original_question == "写出订单连接查询"
    assert plan.original_attempt is not None
    assert "attempt-995" in plan.original_attempt
    assert plan.return_to == SQL_TASK
    assert plan.return_position
    assert plan.allow_skip is True
    assert plan.reapply_mastery_claimed is False

    rendered = render_teaching_decision(decision)
    for text in (
        "临时补前置",
        "只补当前动作",
        "类比有效处",
        "一对多",
        "Excel",
        "VLOOKUP",
        "SQL",
        "原题",
        "原尝试",
        "SELECT * FROM orders JOIN order_items",
        "返回位置",
        "允许跳过",
        "重新应用",
        "不标为已会",
    ):
        assert text in rendered, text
    assert decision.performance.mastery_claimed is False
    assert decision.forced_goal_creation is False


def test_no_authorized_old_experience_never_fabricates_background() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="SQL 连接卡住了，先补一下前置再回到查询。",
            thread_task=SQL_TASK,
            attempts=(SQL_ATTEMPT,),
        )
    )

    plan = decision.personalization.temporary_prerequisite
    assert plan is not None
    assert plan.bridge is None
    assert decision.personalization.analogy is None
    rendered = render_teaching_decision(decision)
    assert "没有已授权的旧经验" in rendered
    assert "不编造" in rendered
    assert "Excel" not in rendered
    assert "VLOOKUP" not in rendered


def test_skip_prerequisite_preserves_original_task_and_attempt() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="先跳过补前置，直接回到刚才的 SQL 查询。",
            thread_task=SQL_TASK,
            attempts=(SQL_ATTEMPT,),
            prior_knowledge=(
                PriorKnowledgeFact(
                    domain="Excel",
                    familiar_concept="用 VLOOKUP 按订单号查找对应行",
                    target_concept="SQL 连接查询",
                    shared_property="按同一个键查找并匹配对应记录",
                    non_transferable=(
                        "VLOOKUP 默认只返回一个匹配，一对多连接会返回多行",
                    ),
                ),
            ),
        )
    )

    plan = decision.personalization.temporary_prerequisite
    assert plan is not None
    assert plan.skip_requested is True
    assert plan.bridge is None
    assert plan.original_question == "写出订单连接查询"
    rendered = render_teaching_decision(decision)
    assert "跳过" in rendered
    assert "原题" in rendered
    assert "SELECT * FROM orders JOIN order_items" in rendered
    assert "VLOOKUP" not in rendered
    assert "不标为已会" in rendered


def test_reapply_after_prerequisite_still_fails_is_not_mastery() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="补完前置我又重新写了一次 SQL 连接，还是错了。",
            thread_task=SQL_TASK,
            attempts=(
                SQL_ATTEMPT,
                AttemptFact(
                    attempt_id="attempt-996",
                    question_id="q-995",
                    thread_id="thread-995",
                    stem="写出订单连接查询",
                    user_answer="SELECT * FROM orders JOIN order_items ON orders.id = order_items.order_id",
                    result="wrong",
                    occurred_at="2026-01-01T00:05:00+00:00",
                ),
            ),
        )
    )

    plan = decision.personalization.temporary_prerequisite
    assert plan is not None
    assert plan.reapply_mastery_claimed is False
    assert decision.performance.mastery_claimed is False
    assert decision.performance.single_correct_is_mastery is False
    rendered = render_teaching_decision(decision)
    assert "重新应用" in rendered
    assert "不标为已会" in rendered
    assert "已经掌握" not in rendered


DOCUMENT_ID = "doc-995"
UNIT_ID = "unit-995"
REVISION = "rev-995"
CHUNK_ID = "chunk-995"
THREAD_ID = "thread-995"
QUESTION_ID = "q-995"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
BASE = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
EXCERPT = (
    "SQL JOIN 按连接键把两张表的行配对。当右表同一个键有多行时，"
    "一条左表记录会匹配多条右表记录，结果行数增加。"
)
EXCEL_RECORD = "以前在 Excel 里常用 VLOOKUP 按订单号查找对应行。"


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
        "study_thread_checkpoints",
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


def _seed_995_database(db_path: Path) -> None:
    init_database(db_path)
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (
                DOCUMENT_ID,
                "SQL 连接与一对多",
                "sql_join.md",
                "/tmp/sql_join.md",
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
                "SQL 连接与一对多",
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
            (CHUNK_ID, DOCUMENT_ID, "SQL 连接与一对多", EXCERPT, TIMESTAMP),
        )
        insert_question(
            conn,
            id=QUESTION_ID,
            learning_unit_id=UNIT_ID,
            type="judgment",
            stem="命题：右表同一连接键有多行时，SQL JOIN 会导致结果行数增加。请只输入“正确”或“错误”。",
            answer="正确",
            explanation="一对多连接会让一条左表记录匹配多条右表记录。",
            source_refs_json="[]",
            difficulty="L2",
            created_at=TIMESTAMP,
        )
        conn.commit()


@pytest.fixture()
def l2_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    _seed_995_database(db_path)

    def fake_reading(document_id: str, unit_id: str, *, db_path: object) -> dict:
        _ = db_path
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": REVISION,
            "documentTitle": "SQL 连接与一对多",
            "unitTitle": "SQL 连接与一对多",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": EXCERPT, "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        answer_service.submit_answer_in_connection(
            conn,
            QUESTION_ID,
            "错误",
            timestamp=(BASE + timedelta(seconds=60)).isoformat(timespec="seconds"),
        )
        conn.commit()
    created = study_thread_service.create_thread(
        problem_statement=SQL_TASK,
        db_path=db_path,
        idempotency_key="thread-995-create",
        title="SQL 连接查询",
        source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
        thread_id=THREAD_ID,
    )
    revision = int(created["bundle"]["thread"]["revision"])
    study_thread_service.append_checkpoint(
        THREAD_ID,
        db_path=db_path,
        idempotency_key="thread-995-cp",
        expected_thread_revision=revision,
        entry_kind="learning_record",
        learner_quote=EXCEL_RECORD,
        next_action="回到刚才的 SQL 连接查询",
    )
    return db_path


def _scripted_runtime(reply: str) -> FakeRuntime:
    return FakeRuntime(
        script=(scripted_text(reply),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=reply
        ),
    )


def test_l2_authorized_checkpoint_bridge_replays_without_learning_writes(
    l2_database: Path,
) -> None:
    db_path = l2_database
    before = _learning_table_counts(db_path)
    learning = resolve_learning_context(
        db_path=db_path,
        document_id=DOCUMENT_ID,
        learning_unit_id=UNIT_ID,
        study_thread_id=THREAD_ID,
        snapshot_at=(BASE + timedelta(minutes=10)).isoformat(timespec="seconds"),
    )
    assert _learning_table_counts(db_path) == before
    assert learning.personal_facts is not None
    item = learning.personal_facts["prerequisites"]["items"][0]
    assert "VLOOKUP" in item["text"]
    assert item["authorization"]["basis"] == "scope"
    assert item["authorization"]["inScope"] is True

    wire = learning.to_wire()
    decision = decide_from_learning_context(
        wire,
        learner_message="SQL 连接卡住了，先补我现在需要的前置，再回到刚才的查询。",
    )
    plan = decision.personalization.temporary_prerequisite
    assert plan is not None
    assert plan.bridge is not None
    assert "Excel" in plan.bridge.domain or "Excel" in plan.bridge.familiar_concept
    assert "SQL" in plan.return_to
    assert plan.original_attempt is not None
    assert plan.reapply_mastery_claimed is False
    rendered = render_teaching_decision(decision)
    assert "临时补前置" in rendered
    assert "VLOOKUP" in rendered
    assert "一对多" in rendered
    assert "返回位置" in rendered
    assert "允许跳过" in rendered
    assert _learning_table_counts(db_path) == before

    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(title="995-run", conversation_id="conv-995")
    runtime = _scripted_runtime("先用 Excel 查找类比解释，再回到刚才的 SQL 查询。")
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id="conv-995",
        user_input="SQL 连接卡住了，先补我现在需要的前置，再回到刚才的查询。",
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    prompt = build_prompt(runtime.start_requests[-1])
    assert "临时补前置" in prompt
    assert "VLOOKUP" in prompt
    assert "一对多" in prompt
    assert "原题" in prompt and "原尝试" in prompt and "返回位置" in prompt
    assert "允许跳过" in prompt
    assert _learning_table_counts(db_path) == before


def test_l2_revoked_authorization_does_not_cite_old_experience_or_fabricate(
    l2_database: Path,
) -> None:
    db_path = l2_database
    before = _learning_table_counts(db_path)
    memory_control.revoke_source(
        source_ref=f"study_threads:{THREAD_ID}", db_path=db_path
    )
    after_revoke_counts = _learning_table_counts(db_path)
    assert after_revoke_counts["study_thread_checkpoints"] == before["study_thread_checkpoints"]
    learning = resolve_learning_context(
        db_path=db_path,
        document_id=DOCUMENT_ID,
        learning_unit_id=UNIT_ID,
        study_thread_id=THREAD_ID,
        snapshot_at=(BASE + timedelta(minutes=10)).isoformat(timespec="seconds"),
    )
    assert learning.personal_facts is not None
    assert learning.personal_facts["prerequisites"]["items"] == []
    decision = decide_from_learning_context(
        learning.to_wire(),
        learner_message="SQL 连接卡住了，先补我现在需要的前置，再回到刚才的查询。",
    )
    plan = decision.personalization.temporary_prerequisite
    assert plan is not None
    assert plan.bridge is None
    rendered = render_teaching_decision(decision)
    assert "没有已授权的旧经验" in rendered
    assert "不编造" in rendered
    assert "VLOOKUP" not in rendered
    assert "Excel" not in rendered
    assert plan.original_question
    assert plan.return_to == "SQL 连接与一对多"
    prompt = render_prompt(
        user_input="SQL 连接卡住了，先补我现在需要的前置，再回到刚才的查询。",
        learning_context=learning.to_wire(),
    )
    assert "VLOOKUP" not in prompt
    assert "Excel" not in prompt
    assert "没有已授权的旧经验" in prompt
    assert _learning_table_counts(db_path) == after_revoke_counts


def test_l2_reapply_wrong_after_prerequisite_is_not_marked_mastered(
    l2_database: Path,
) -> None:
    db_path = l2_database
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        answer_service.submit_answer_in_connection(
            conn,
            QUESTION_ID,
            "错误",
            timestamp=(BASE + timedelta(seconds=120)).isoformat(timespec="seconds"),
        )
        conn.commit()
    learning = resolve_learning_context(
        db_path=db_path,
        document_id=DOCUMENT_ID,
        learning_unit_id=UNIT_ID,
        study_thread_id=THREAD_ID,
        snapshot_at=(BASE + timedelta(minutes=10)).isoformat(timespec="seconds"),
    )
    decision = decide_from_learning_context(
        learning.to_wire(),
        learner_message="补完前置我又重新写了一次 SQL 连接，还是错了。",
    )
    assert decision.performance.mastery_claimed is False
    assert decision.performance.single_correct_is_mastery is False
    plan = decision.personalization.temporary_prerequisite
    assert plan is not None
    assert plan.reapply_mastery_claimed is False
    rendered = render_teaching_decision(decision)
    assert "重新应用" in rendered
    assert "不标为已会" in rendered
    prompt = render_prompt(
        user_input="补完前置我又重新写了一次 SQL 连接，还是错了。",
        learning_context=learning.to_wire(),
    )
    assert "不标为已会" in prompt
