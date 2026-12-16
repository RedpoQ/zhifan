"""P0-V1 scenario acceptance matrix: deterministic semantics for N1-N6 and E1-E6.

Each case asserts the product condition named by the scenario table on the
owners that already implement it. These tests are the regression asset for the
acceptance matrix; no production behaviour is added or relaxed here.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.models.choice_criterion import MISSING_AND_EXTRA_POINT, OPTION_MISMATCH_POINT
from app.models.hint_state import (
    HINT_STATE_NOT_RECORDED,
    HINT_STATE_SHOWN,
    HINT_STATE_UNKNOWN,
)
from app.services import (
    activity_service,
    document_query_service,
    goal_intent_service,
    note_service,
    review_session_service,
    study_thread_service,
)
from app.services.agent import global_learning_state, learning_context, prompt
from app.services.agent.learning_context import MaterialContext
from app.services.agent.policy_snapshot import ATTEMPT_DETAIL_TOOL, ATTEMPT_SEARCH_TOOL
from app.services.agent.teaching_decision import (
    BLOCKAGE_MINIMAL_QUESTION,
    AttemptFact,
    EvidenceFact,
    HypothesisFact,
    ImmediateIntent,
    Intervention,
    TeachingSituation,
    decide_from_learning_context,
    decide_teaching,
)
from app.services.answer_service import submit_answer, submit_answer_in_connection
from app.services.document_ingestion import ingest_parsed_document
from app.services.document_parsers import parse_markdown
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.storage import database, init_database
from app.storage.repositories import insert_question
from app.storage.study_thread_repository import insert_receipt
from tests.support import memory_recall_fixtures as recall_fixtures

AS_OF = "2026-01-10T00:00:00+00:00"
BASE = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)


def _db(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


def _material(db_path: Path, document_id: str, unit_id: str) -> MaterialContext:
    with database.get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT content_revision_id FROM learning_units WHERE id = ?",
            (unit_id,),
        ).fetchone()
    assert row is not None
    return MaterialContext(
        document_id=document_id,
        learning_unit_id=unit_id,
        content_revision_id=str(row["content_revision_id"]),
        document_title="资料",
        unit_title="单元",
        excerpt="节选",
        char_count=2,
        truncated=False,
        unit_status="RESOLVED",
    )


def _state_for_unit(db_path: Path, document_id: str, unit_id: str) -> dict:
    return learning_context._resolve_learning_state(
        db_path=db_path,
        goal=None,
        material=_material(db_path, document_id, unit_id),
        as_of=AS_OF,
    )


def _submit_at(
    db_path: Path,
    question_id: str,
    answer: str,
    *,
    timestamp: str,
    **kwargs: object,
) -> str:
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        result = submit_answer_in_connection(
            conn, question_id, answer, timestamp=timestamp, **kwargs
        )
        conn.commit()
    assert result is not None and result.attempt_id is not None
    return result.attempt_id


def _insert_open_question(db_path: Path, unit_id: str, question_id: str) -> None:
    with database.get_connection(db_path) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="open_discussion",
            stem="说说这个知识点能用在什么工程场景里。",
            answer="标准答案只存在于题库，不应进入草稿。",
            explanation="解释只存在于题库。",
            source_refs_json="[]",
            difficulty=None,
            created_at="2026-01-01T00:00:00+00:00",
        )
        conn.commit()


def _insert_choice_question(
    db_path: Path, unit_id: str, question_id: str, *, stem: str
) -> None:
    options = [{"key": "A", "text": "选项甲"}, {"key": "B", "text": "选项乙"}]
    with database.get_connection(db_path) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="single_choice",
            interaction_mode="single_choice",
            stem=stem,
            answer="选项甲",
            explanation="按题干判断。",
            options_json=json.dumps(options, ensure_ascii=False),
            correct_answers_json=json.dumps(["A"]),
            source_refs_json="[]",
            difficulty="L2",
            created_at="2026-01-01T00:00:00+00:00",
        )
        conn.commit()


def _seed_judgment(
    db_path: Path, unit_id: str, question_id: str, stem: str
) -> None:
    recall_fixtures.add_judgment_questions(
        db_path, unit_id, (question_id,), stem=stem
    )


def _seed_judgment_choice(
    db_path: Path, unit_id: str, question_id: str, stem: str
) -> None:
    options = [{"key": "true", "text": "正确"}, {"key": "false", "text": "错误"}]
    with database.get_connection(db_path) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="judgment",
            interaction_mode="judgment",
            stem=stem,
            answer="正确",
            explanation="按命题判断。",
            options_json=json.dumps(options, ensure_ascii=False),
            correct_answers_json=json.dumps(["true"]),
            source_refs_json="[]",
            difficulty="L2",
            created_at="2026-01-01T00:00:00+00:00",
        )
        conn.commit()


def test_n1_global_today_combines_units_without_reopening_a_thread_binding(
    tmp_path: Path,
) -> None:
    db_path = _db(tmp_path)
    units = recall_fixtures.seed_document(db_path, document_id="doc-tcp", unit_count=2)
    for index, unit in enumerate(units):
        _seed_judgment(
            db_path,
            unit,
            f"q-n1-{index}",
            f"命题：{5.2 + index} 单元的核心结论需要能解释现象。请只输入“正确”或“错误”。",
        )
    assert submit_answer("q-n1-0", "正确", db_path=db_path).result == "correct"
    assert submit_answer("q-n1-1", "错误", db_path=db_path).result == "wrong"
    goal_intent_service.create_goal(
        db_path=db_path,
        goal_id="goal-n1-midterm",
        name="准备网络期中",
        goal_kind="open_learning",
        deadline="2026-12-31",
    )
    for thread_id, key, title, unit, next_action in (
        ("th-n1-52", "n1-thread-52", "5.2 TCP 连接管理", units[0], "复盘 5.2 的错题"),
        ("th-n1-53", "n1-thread-53", "5.3 跨地区传输", units[1], "完成实验对照"),
    ):
        created = study_thread_service.create_thread(
            db_path=db_path,
            problem_statement=title,
            idempotency_key=key,
            title=title,
            thread_id=thread_id,
            source={"documentId": "doc-tcp", "learningUnitId": unit},
        )["bundle"]["thread"]
        study_thread_service.update_thread(
            created["id"],
            db_path=db_path,
            idempotency_key=f"{key}-next",
            expected_thread_revision=created["revision"],
            next_action=next_action,
        )

    context = learning_context.resolve_learning_context(
        db_path=db_path, global_scope=True, snapshot_at=AS_OF
    )
    wire = context.to_wire()
    state = wire["learningState"]
    assert context.goal is None and context.material is None and context.thread is None
    assert state["observed"]["scope"]["kind"] == "global"
    assert {"th-n1-52", "th-n1-53"} <= {
        item["id"] for item in state["observed"]["threads"]["items"]
    }
    recent = state["observed"]["recentAttempts"]
    assert recent["count"] == 2
    assert {item["learningUnitId"] for item in recent["items"]} == set(units)
    assert "conversationId" not in json.dumps(state["observed"]["threads"], ensure_ascii=False)
    assert (
        learning_context.resolve_learning_context(
            db_path=db_path, global_scope=True, snapshot_at=AS_OF
        ).to_wire()
        == wire
    )

    decision = decide_from_learning_context(
        wire, learner_message="我刚从 5.2 回到今天，下一步学什么？"
    )
    assert decision.local_guidance.task is None
    assert "准备网络期中" in decision.direction.next_step
    assert any("目标" in item for item in decision.direction.basis)
    assert any("当前实践" in item for item in decision.direction.basis)
    assert decision.forced_goal_creation is False
    assert decision.forced_assessment is False


def test_n3_insufficient_attempts_never_invent_consecutive_failure(tmp_path: Path) -> None:
    db_path = _db(tmp_path)
    units = recall_fixtures.seed_document(db_path, document_id="doc-n3", unit_count=1)
    _seed_judgment(
        db_path,
        units[0],
        "q-timeout",
        "命题：连接超时通常属于对端未按时确认的情形。请只输入“正确”或“错误”。",
    )
    _seed_judgment(
        db_path,
        units[0],
        "q-dup-ack",
        "命题：重复 ACK 属于接收方提示报文段缺失的信号。请只输入“正确”或“错误”。",
    )

    empty = _state_for_unit(db_path, "doc-n3", units[0])
    decision_empty = decide_from_learning_context(
        {"learningState": empty}, learner_message="帮我看看最近答题情况。"
    )
    assert decision_empty.performance.consecutive_wrong == 0
    assert decision_empty.performance.wrong_scope == "none"
    assert decision_empty.performance.blockage.reviewed is False
    assert decision_empty.performance.mastery_claimed is False

    submit_answer("q-timeout", "错误", db_path=db_path)
    one = _state_for_unit(db_path, "doc-n3", units[0])
    decision_one = decide_from_learning_context(
        {"learningState": one}, learner_message="帮我看看最近答题情况。"
    )
    assert one["observed"]["recentAttempts"]["count"] == 1
    assert decision_one.performance.consecutive_wrong == 1
    assert decision_one.performance.blockage.reviewed is False
    assert decision_one.question is None

    submit_answer("q-dup-ack", "错误", db_path=db_path)
    two = _state_for_unit(db_path, "doc-n3", units[0])
    items = {
        item["questionId"]: item
        for item in two["observed"]["recentAttempts"]["items"]
    }
    assert items["q-timeout"]["stem"] != items["q-dup-ack"]["stem"]
    assert items["q-timeout"]["userAnswer"] == "错误"
    assert items["q-dup-ack"]["userAnswer"] == "错误"
    decision_two = decide_from_learning_context(
        {"learningState": two}, learner_message="超时和重复 ACK 我都错了，是同一个概念吗？"
    )
    assert decision_two.performance.consecutive_wrong == 2
    assert decision_two.performance.concept_attribution == "unknown"
    assert decision_two.question == BLOCKAGE_MINIMAL_QUESTION


def test_n4_truncated_material_stays_unread_until_on_demand_segment_read(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "n4" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    paragraph = "握手与挥手的基础流程说明。" * 20
    later = "TIME_WAIT 工程排查线索：服务端主动关闭后要等 2MSL 才释放四元组。"
    source = (
        "# 5.2 TCP 连接管理\n\n## 握手与挥手\n\n"
        + "\n\n".join(paragraph for _ in range(8))
        + "\n\n## TIME_WAIT 排查\n\n"
        + "\n\n".join(later for _ in range(8))
        + "\n"
    )
    source_path = tmp_path / "n4.md"
    source_path.write_text(source, encoding="utf-8", newline="\n")
    data_dir = tmp_path / "n4"
    ingested = ingest_parsed_document(
        parse_markdown(source_path), source_path, db_path=db_path, data_dir=data_dir
    )
    units = generate_learning_units_for_document(ingested.documentId, db_path=db_path)
    save_learning_units(ingested.documentId, units, db_path=db_path)
    unit_id = units[0].id

    context = learning_context.resolve_learning_context(
        db_path=db_path,
        document_id=ingested.documentId,
        learning_unit_id=unit_id,
        snapshot_at=AS_OF,
    )
    material = context.material
    assert material is not None
    assert material.truncated is True
    assert material.segment_count >= 2
    assert "握手与挥手" in material.excerpt
    assert later not in material.excerpt
    rendered = prompt.render_context_sections(context._model_view())
    assert "未读范围" in rendered
    assert "document.read_unit(segment=2)" in rendered
    decision = decide_from_learning_context(
        context.to_wire(),
        learner_message="我会背握手挥手了，帮我从 TIME_WAIT 排查入手，材料后面按需读。",
    )
    assert decision.local_guidance.must_not_assume_unread is True
    assert decision.local_guidance.unread_range

    segment = document_query_service.read_unit(
        ingested.documentId,
        unit_id,
        db_path=db_path,
        char_budget=learning_context.MAX_MATERIAL_CHARS,
        segment=2,
    )
    assert later in segment["segment"]["text"]

    _seed_judgment(
        db_path,
        unit_id,
        "q-n4",
        "命题：TIME_WAIT 只是浪费资源。请只输入“正确”或“错误”。",
    )
    assert submit_answer("q-n4", "正确", db_path=db_path).result == "correct"
    state = _state_for_unit(db_path, ingested.documentId, unit_id)
    after = decide_from_learning_context(
        {"material": context.to_wire()["material"], "learningState": state}
    )
    assert after.performance.mastery_claimed is False
    assert after.performance.single_correct_is_mastery is False


def test_n5_saved_goals_explain_tradeoffs_and_chat_self_report_is_not_persisted(
    tmp_path: Path,
) -> None:
    db_path = _db(tmp_path)
    for goal_id, name, deadline in (
        ("goal-exam", "准备期中考试", "2026-12-20"),
        ("goal-lab", "完成跨地区实验", "2026-12-10"),
    ):
        goal_intent_service.create_goal(
            db_path=db_path,
            goal_id=goal_id,
            name=name,
            goal_kind="open_learning",
            deadline=deadline,
        )
    context = learning_context.resolve_learning_context(
        db_path=db_path, global_scope=True, snapshot_at=AS_OF
    )
    wire = context.to_wire()
    goals = wire["learningState"]["user_reported"]["goals"]["items"]
    assert len(goals) == 2
    decision = decide_from_learning_context(
        wire,
        learner_message="期中、实验、面试还临时压在一起，怎么取舍？",
    )
    assert decision.direction.state == "clear"
    assert "完成跨地区实验" in decision.direction.next_step
    assert "2026-12-10" in decision.direction.next_step
    assert any("最近截止日期" in item for item in decision.direction.basis)
    assert decision.forced_goal_creation is False
    assert decision.forced_assessment is False
    stored = goal_intent_service.list_goals(db_path=db_path)["goals"]
    assert {item["id"] for item in stored} == {"goal-exam", "goal-lab"}


def test_n6_stage_review_separates_results_hints_and_unit_scope(tmp_path: Path) -> None:
    db_path = _db(tmp_path)
    units = recall_fixtures.seed_document(db_path, document_id="doc-n6", unit_count=2)
    unit, other = units
    for question_id, stem in (
        ("q-ok", "命题：握手过程用于同步初始序列号。请只输入“正确”或“错误”。"),
        ("q-wrong", "命题：TIME_WAIT 可以立即回收四元组。请只输入“正确”或“错误”。"),
        ("q-hint", "命题：四次挥手需要四个报文。请只输入“正确”或“错误”。"),
    ):
        _seed_judgment(db_path, unit, question_id, stem)
    _seed_judgment(
        db_path,
        other,
        "q-other",
        "命题：另一单元的内容属于独立知识点。请只输入“正确”或“错误”。",
    )
    _insert_open_question(db_path, unit, "q-open")
    assert submit_answer("q-ok", "正确", db_path=db_path).result == "correct"
    assert submit_answer("q-wrong", "错误", db_path=db_path).result == "wrong"
    assert submit_answer("q-hint", "正确", db_path=db_path, hint_used=True).result == "correct"
    assert submit_answer("q-open", "我的工程理解", db_path=db_path).result == "unknown"
    assert submit_answer("q-other", "错误", db_path=db_path).result == "wrong"

    state = _state_for_unit(db_path, "doc-n6", unit)
    recent = state["observed"]["recentAttempts"]
    items = {item["questionId"]: item for item in recent["items"]}
    assert recent["count"] == 4
    assert recent["resultCounts"] == {
        "correct": 2,
        "partial": 0,
        "wrong": 1,
        "unknown": 1,
    }
    assert items["q-hint"]["hintState"]["state"] == HINT_STATE_SHOWN
    assert items["q-ok"]["hintState"]["state"] == HINT_STATE_NOT_RECORDED
    assert items["q-open"]["submissionKind"] == "not_judged"
    assert items["q-open"]["result"] == "unknown"
    assert "q-other" not in items
    assert all(item["learningUnitId"] == unit for item in recent["items"])
    assert state["observed"]["weaknesses"]["scope"] == "selected learning unit"
    decision = decide_from_learning_context(
        {"learningState": state}, learner_message="帮我做一次 5.2 阶段复盘。"
    )
    assert decision.performance.mastery_claimed is False


def test_e1_recent_judgment_wrong_has_actual_choice_without_note_and_old_attempt_is_searchable(
    tmp_path: Path,
) -> None:
    db_path = _db(tmp_path)
    units = recall_fixtures.seed_document(db_path, document_id="doc-e1", unit_count=2)
    unit, other = units
    for question_id, stem in (
        ("q-e1-ok1", "命题：端口号是标识进程的编号。请只输入“正确”或“错误”。"),
        ("q-e1-ok2", "命题：TCP 是有连接的协议。请只输入“正确”或“错误”。"),
    ):
        _seed_judgment_choice(db_path, unit, question_id, stem)
    _seed_judgment_choice(
        db_path,
        unit,
        "q-e1-wrong",
        "命题：三次握手可以保证应用数据已经送达。请只输入“正确”或“错误”。",
    )
    old_stem = "命题：拥塞窗口在超时后会降低。请只输入“正确”或“错误”。"
    _seed_judgment(db_path, other, "q-e1-old", old_stem)
    old_attempt = _submit_at(
        db_path, "q-e1-old", "错误", timestamp=(BASE + timedelta(days=0)).isoformat()
    )
    for index in range(5):
        question_id = f"q-e1-filler-{index}"
        _seed_judgment(
            db_path,
            other,
            question_id,
            f"命题：填充题 {index} 是用于占满近期窗口的题目。请只输入“正确”或“错误”。",
        )
        _submit_at(
            db_path,
            question_id,
            "正确",
            timestamp=(BASE + timedelta(days=1 + index)).isoformat(),
        )
    for day, question_id in ((7, "q-e1-ok1"), (8, "q-e1-ok2"), (9, "q-e1-wrong")):
        _submit_at(
            db_path,
            question_id,
            "正确" if question_id != "q-e1-wrong" else "错误",
            timestamp=(BASE + timedelta(days=day)).isoformat(),
        )

    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE answer_attempts SET missing_points_json = ?, error_reason = ?"
            " WHERE question_id = ?",
            (
                json.dumps([MISSING_AND_EXTRA_POINT], ensure_ascii=False),
                "所选选项与本题的正确选项集合不一致。",
                "q-e1-wrong",
            ),
        )
        conn.commit()
    assert note_service.list_notes(db_path=db_path)["total"] == 0
    state = learning_context._resolve_learning_state(
        db_path=db_path,
        goal=None,
        material=_material(db_path, "doc-e1", unit),
        as_of=(BASE + timedelta(days=10)).isoformat(),
    )
    recent = state["observed"]["recentAttempts"]
    assert recent["count"] == 3
    assert recent["resultCounts"] == {
        "correct": 2,
        "partial": 0,
        "wrong": 1,
        "unknown": 0,
    }
    wrong = next(item for item in recent["items"] if item["result"] == "wrong")
    assert wrong["questionId"] == "q-e1-wrong"
    assert wrong["questionType"] == "judgment"
    assert wrong["userAnswer"] == "错误"
    assert wrong["verdict"]["label"] == "错误"
    assert OPTION_MISMATCH_POINT in wrong["verdict"]["missingPoints"]
    assert "漏选" not in json.dumps(wrong, ensure_ascii=False)
    with database.get_connection(db_path) as conn:
        stored_points = conn.execute(
            "SELECT missing_points_json FROM answer_attempts WHERE question_id = ?",
            ("q-e1-wrong",),
        ).fetchone()[0]
    assert MISSING_AND_EXTRA_POINT in stored_points

    global_recent = global_learning_state.resolve_global_learning_state(
        db_path=db_path, as_of=(BASE + timedelta(days=10)).isoformat()
    )["observed"]["recentAttempts"]
    assert old_attempt not in {item["attemptId"] for item in global_recent["items"]}

    from tests.test_agent_attempt_history import ReadHarness

    harness = ReadHarness(db_path, global_scope=True)
    try:
        page = harness.read(ATTEMPT_SEARCH_TOOL, {"keyword": "拥塞窗口"})
        assert [item["attemptId"] for item in page["items"]] == [old_attempt]
        detail = harness.read(
            ATTEMPT_DETAIL_TOOL, {"attemptId": old_attempt}
        )["attempt"]
        assert detail["stem"] == old_stem
        assert detail["userAnswer"] == "错误"
        assert detail["verdict"]["label"] == "错误"
        assert "漏选" not in json.dumps(detail, ensure_ascii=False)
    finally:
        harness.close()


def test_e2_same_question_same_thread_recovery_and_duplicate_submit_stay_distinct(
    tmp_path: Path,
) -> None:
    db_path = _db(tmp_path)
    units = recall_fixtures.seed_document(db_path, document_id="doc-e2", unit_count=1)
    unit = units[0]
    for question_id, stem in (
        ("q-e2-same", "命题：同一道题重复提交属于重复计数。请只输入“正确”或“错误”。"),
        ("q-e2-other", "命题：同线程的另一道题是不同题目。请只输入“正确”或“错误”。"),
        ("q-e2-recover", "命题：错后答对仍然是真实表现。请只输入“正确”或“错误”。"),
    ):
        _seed_judgment(db_path, unit, question_id, stem)
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="核对连续错误范围",
        idempotency_key="e2-thread",
        thread_id="th-e2",
        source={"documentId": "doc-e2", "learningUnitId": unit},
    )["bundle"]["thread"]
    _submit_at(
        db_path, "q-e2-recover", "错误", timestamp=(BASE + timedelta(days=0)).isoformat()
    )
    _submit_at(
        db_path, "q-e2-recover", "正确", timestamp=(BASE + timedelta(days=1)).isoformat()
    )
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    started = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="e2-challenge-start",
        expected_thread_revision=bundle["thread"]["revision"],
        mode="manual",
        practice_question_id="q-e2-other",
    )
    study_thread_service.submit_challenge(
        thread["id"],
        started["challenge"]["promptId"],
        db_path=db_path,
        idempotency_key="e2-challenge-submit",
        answer_text="错误",
    )
    first = submit_answer(
        "q-e2-same", "错误", db_path=db_path, idempotency_key="e2-duplicate-key"
    )
    replay = submit_answer(
        "q-e2-same", "错误", db_path=db_path, idempotency_key="e2-duplicate-key"
    )
    assert first is not None and replay is not None and replay.replayed is True
    _submit_at(
        db_path,
        "q-e2-same",
        "错误",
        timestamp=(BASE + timedelta(days=3)).isoformat(),
        idempotency_key="e2-second-real-attempt",
    )
    with database.get_connection(db_path) as conn:
        same_count = conn.execute(
            "SELECT COUNT(*) FROM answer_attempts WHERE question_id = ?",
            ("q-e2-same",),
        ).fetchone()[0]
    assert same_count == 2

    state = learning_context._resolve_learning_state(
        db_path=db_path,
        goal=None,
        material=_material(db_path, "doc-e2", unit),
        as_of=(BASE + timedelta(days=4)).isoformat(),
    )
    recent = state["observed"]["recentAttempts"]
    by_question: dict[str, list[dict]] = {}
    for item in recent["items"]:
        by_question.setdefault(item["questionId"], []).append(item)
    assert len(by_question["q-e2-same"]) == 2
    assert len(by_question["q-e2-other"]) == 1
    assert by_question["q-e2-other"][0]["threadId"] == thread["id"]
    assert {item["result"] for item in by_question["q-e2-recover"]} == {
        "wrong",
        "correct",
    }
    assert recent["conceptAttribution"]["state"] == "unknown"
    assert "同知识" not in json.dumps(recent, ensure_ascii=False)
    decision = decide_from_learning_context(
        {"learningState": state}, learner_message="核对我的连续错误。"
    )
    assert decision.performance.concept_attribution == "unknown"


def test_e3_group_challenge_and_legacy_hint_states_never_claim_independence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_hint_state_three_way import _fake_pack_generator
    from tests.test_study_thread_practice_pack import (
        RAW_PACK,
        _create_thread,
        _seed_source,
    )

    db_path = _db(tmp_path)
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    _fake_pack_generator(monkeypatch)
    generated = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    pack = generated["pack"]
    earlier_item, later_item = pack["items"][0], pack["items"][1]
    earlier = study_thread_service.submit_practice_pack_item(
        thread["id"],
        earlier_item["itemId"],
        db_path=db_path,
        idempotency_key="e3-earlier",
        selected_key="false",
        hint_used=False,
    )
    later = study_thread_service.submit_practice_pack_item(
        thread["id"],
        later_item["itemId"],
        db_path=db_path,
        idempotency_key="e3-later",
        selected_key="A",
        hint_used=True,
    )
    assert earlier["hintState"]["state"] == HINT_STATE_NOT_RECORDED
    assert later["hintState"]["state"] == HINT_STATE_SHOWN
    assert later["hintState"]["scope"]["groupScoped"] is True
    assert later["hintState"]["scope"]["retroactive"] is False

    choice_thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="挑战提示状态",
        idempotency_key="e3-challenge-thread",
        source=source,
    )["bundle"]["thread"]
    _insert_choice_question(db_path, "unit-1", "q-e3-challenge", stem="挑战提示题")
    challenge_bundle = study_thread_service.get_thread_bundle(
        choice_thread["id"], db_path=db_path
    )
    started = study_thread_service.start_challenge(
        choice_thread["id"],
        db_path=db_path,
        idempotency_key="e3-challenge-start",
        expected_thread_revision=challenge_bundle["thread"]["revision"],
        mode="manual",
        practice_question_id="q-e3-challenge",
    )["challenge"]
    review_session_service.record_hint(
        started["reviewSessionId"],
        prompt_id=started["promptId"],
        body="先看题干里的关键词。",
        level=1,
        db_path=db_path,
    )
    submitted = study_thread_service.submit_challenge(
        choice_thread["id"],
        started["promptId"],
        db_path=db_path,
        idempotency_key="e3-challenge-submit",
        selected_option_keys=["A"],
    )["submission"]
    assert submitted["hintState"]["state"] == HINT_STATE_SHOWN
    assert submitted["hintState"]["source"] == "challenge"

    legacy_thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="旧题包回执",
        idempotency_key="e3-legacy-thread",
        source=source,
    )["bundle"]["thread"]
    legacy_generated = study_thread_service.generate_structured_practice_pack(
        legacy_thread["id"], db_path=db_path
    )
    legacy_item = legacy_generated["pack"]["items"][0]
    legacy_result = {
        "status": "applied",
        "itemId": legacy_item["itemId"],
        "questionId": legacy_item["questionId"],
        "result": "wrong",
        "selectedKey": "true",
        "selectedLabel": "正确",
        "correctKey": "false",
        "correctLabel": "错误",
        "correctExplanation": RAW_PACK["items"][0]["options"][0]["explanation"],
        "judged": True,
        "wrongOrHint": True,
        "review": None,
    }
    with database.get_connection(db_path) as conn:
        insert_receipt(
            conn,
            idempotency_key="e3-legacy-receipt",
            thread_id=legacy_thread["id"],
            command="submit_practice_pack_item",
            request_fingerprint="b" * 64,
            result_json=json.dumps(legacy_result, ensure_ascii=False),
            created_at="2026-01-01T00:00:00+00:00",
        )
        conn.commit()
    legacy_pack = study_thread_service.get_practice_pack(
        legacy_thread["id"], db_path=db_path
    )
    legacy_state = legacy_pack["submissions"][legacy_item["itemId"]]["hintState"]
    assert legacy_state["state"] == HINT_STATE_UNKNOWN
    assert legacy_state["reason"] == "field_missing"
    assert "hintUsed" not in legacy_state
    assert "per_item_independent_help" not in later["hintState"]["scope"]
    assert "not_independence_proof" in later["hintState"]["limitations"]

    state = learning_context._resolve_learning_state(
        db_path=db_path,
        goal=None,
        material=_material(db_path, "doc-1", "unit-1"),
        as_of=AS_OF,
    )
    challenge_items = [
        item
        for item in state["observed"]["recentAttempts"]["items"]
        if item["questionId"] == "q-e3-challenge"
    ]
    assert challenge_items
    assert challenge_items[0]["hintState"]["state"] == HINT_STATE_SHOWN


def test_e5_existing_support_does_not_force_reassessment_and_review_still_practices() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="这些我已经有基础了，别从头摸底；我想复习一下，直接来道题。",
            goals=(),
            existing_capabilities=("精确目标版本存在支持证据",),
            attempts=(
                AttemptFact(
                    attempt_id="e5-1",
                    question_id="q-e5",
                    thread_id="thread-e5",
                    result="correct",
                    hint_state=HINT_STATE_NOT_RECORDED,
                ),
            ),
        )
    )
    assert decision.performance.mastery_claimed is False
    assert decision.performance.single_correct_is_mastery is False
    assert decision.forced_assessment is False
    assert decision.control.practice_allowed is True
    assert Intervention.INDEPENDENT_ATTEMPT in decision.intervention.allowed
    assert decision.forced_goal_creation is False

    revised = decide_teaching(
        TeachingSituation(
            learner_message="我又试了一次，结果和之前的解释相反。",
            previous_hypothesis=HypothesisFact("缺少前置知识", key="prereq"),
            current_evidence=(
                EvidenceFact(
                    summary="学习者独立答对了前置题",
                    source="current_explicit",
                    stance="contradicts",
                    key="prereq",
                ),
            ),
        )
    )
    assert revised.performance.revision is not None
    assert revised.performance.revision.previous_hypothesis == "缺少前置知识"
    assert "独立答对了前置题" in revised.performance.revision.revised_explanation


def test_e6_self_report_skip_declared_unjudged_and_empty_history_stay_unverified(
    tmp_path: Path,
) -> None:
    db_path = _db(tmp_path)
    units = recall_fixtures.seed_document(db_path, document_id="doc-e6", unit_count=2)
    unit, empty_unit = units
    _seed_judgment(
        db_path, unit, "q-e6-skip", "命题：跳过题属于未判定记录。请只输入“正确”或“错误”。"
    )
    _seed_judgment(
        db_path,
        unit,
        "q-e6-declared",
        "命题：声明不会题属于真实作答状态。请只输入“正确”或“错误”。",
    )
    _insert_open_question(db_path, unit, "q-e6-open")
    activity_service.record_external_learning(
        raw_text="自评：这些我全会了，直接算我掌握。",
        dedupe_key="e6-self-report",
        occurred_on="2026-01-02",
        platform="外部练习站",
        db_path=db_path,
    )
    assert submit_answer("q-e6-skip", action="skip", db_path=db_path).result == "unknown"
    assert (
        submit_answer(
            "q-e6-declared", action="unknown_declared", db_path=db_path
        ).result
        == "unknown"
    )
    assert submit_answer("q-e6-open", "我的简答", db_path=db_path).result == "unknown"

    state = _state_for_unit(db_path, "doc-e6", unit)
    items = {
        item["questionId"]: item
        for item in state["observed"]["recentAttempts"]["items"]
    }
    assert state["observed"]["recentAttempts"]["resultCounts"]["unknown"] == 3
    assert items["q-e6-skip"]["submissionKind"] == "skipped"
    assert items["q-e6-declared"]["submissionKind"] == "unknown_declared"
    assert items["q-e6-open"]["submissionKind"] == "not_judged"
    decision = decide_from_learning_context(
        {"learningState": state}, learner_message="我自述全会了，能认定我掌握了吗？"
    )
    assert decision.performance.mastery_claimed is False

    global_state = global_learning_state.resolve_global_learning_state(
        db_path=db_path, as_of=AS_OF
    )
    external = global_state["observed"]["externalPractice"]
    assert external["count"] == 1
    assert external["items"][0]["sourceType"] == "user_report"
    assert external["items"][0]["verification"] == "not_verified"
    assert global_state["observed"]["recentAttempts"]["count"] == 3
    assert global_state["system_judged"]["evidenceConclusion"]["state"] == "not_provided"

    empty_state = _state_for_unit(db_path, "doc-e6", empty_unit)
    assert empty_state["observed"]["recentAttempts"]["state"] == "no_records"
    assert empty_state["observed"]["recentAttempts"]["count"] == 0
    assert empty_state["observed"]["recentAttempts"]["items"] == []
    assert empty_state["observed"]["weaknesses"]["count"] == 0

    decline = decide_teaching(
        TeachingSituation(
            learner_message="我不想学了，别再教我。",
            attempts=(
                AttemptFact(
                    attempt_id="e6-1",
                    question_id="q-e6-skip",
                    result="unknown",
                ),
            ),
        )
    )
    assert decline.control.intent is ImmediateIntent.DECLINE
    assert decline.intervention.intervention is Intervention.NO_INTERVENTION
    assert decline.control.read_only is True
    assert decline.control.practice_allowed is False
    assert decline.question is None
    assert decline.performance.mastery_claimed is False
