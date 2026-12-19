"""#996: switch approach after repeated same misconception and check remediation.

L1 asserts the deterministic teaching-decision owner on structured attempt
evidence. L2 replays the same paths through the real Answer, learning-context,
prompt and conversation-run entry on controlled shallow-copy data, with no real
model provider and no learning-fact writes from read or decision paths.
"""

from __future__ import annotations

import json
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
    ImmediateIntent,
    Intervention,
    RemediationOutcome,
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
    concept_id: str | None = None,
    occurred_at: str | None = "2026-01-01T00:01:00+00:00",
) -> AttemptFact:
    return AttemptFact(
        attempt_id=attempt_id,
        question_id=question_id,
        concept_id=concept_id,
        thread_id="thread-1",
        result=result,
        occurred_at=occurred_at,
    )


SHALLOW_COPY_CONFUSION = "我还是把浅拷贝理解成内外层都复制了，改 b 不会影响 a。"


def test_two_ordered_same_misconceptions_point_out_limitation_and_switch_approach() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message=SHALLOW_COPY_CONFUSION,
            attempts=(
                _attempt("a-1", "wrong", occurred_at="2026-01-01T00:01:00+00:00"),
                _attempt("a-2", "wrong", occurred_at="2026-01-01T00:02:00+00:00"),
            ),
        )
    )
    explanation = decision.performance.explanation
    assert explanation.reviewed is True
    assert explanation.outcome is RemediationOutcome.SWITCH
    assert explanation.same_misconception_count == 2
    assert explanation.previous_approach == "direct"
    assert explanation.next_approach == "contrast"
    assert explanation.limitation is not None
    assert explanation.limitation.startswith("上一种解释的局限：")
    assert explanation.next_step is not None
    for marker in ("对象关系对照", "反例", "小实验", "预测", "不强制建卡"):
        assert marker in explanation.next_step
    assert decision.intervention.intervention is Intervention.CONTRAST
    assert decision.intervention.deferred is False
    assert decision.question_about == "explanation"
    assert decision.question is not None and "预测" in decision.question
    assert decision.forced_assessment is False
    assert decision.forced_setup == ()
    assert decision.performance.mastery_claimed is False
    rendered = render_teaching_decision(decision)
    assert "解释无效复核（换教法）" in rendered
    assert "上一种解释的局限" in rendered
    assert "对象关系对照" in rendered
    assert "预测" in rendered
    assert "不强制建卡" in rendered


def test_cross_question_errors_do_not_trigger_switch() -> None:
    cross_question = decide_teaching(
        TeachingSituation(
            learner_message="这两道题我都错了，帮我看看。",
            attempts=(
                _attempt(
                    "a-1",
                    "wrong",
                    question_id="q-1",
                    concept_id="shallow-copy",
                    occurred_at="2026-01-01T00:01:00+00:00",
                ),
                _attempt(
                    "a-2",
                    "wrong",
                    question_id="q-2",
                    concept_id="shallow-copy",
                    occurred_at="2026-01-01T00:02:00+00:00",
                ),
            ),
        )
    )
    assert cross_question.performance.explanation.reviewed is False
    assert cross_question.performance.explanation.outcome is None
    assert cross_question.question == BLOCKAGE_MINIMAL_QUESTION
    rendered = render_teaching_decision(cross_question)
    assert "解释无效复核" not in rendered
    assert "对象关系对照" not in rendered
    assert "不强制建卡" not in rendered


def test_same_batch_unordered_records_do_not_trigger_mechanical_switch() -> None:
    same_time = "2026-01-01T00:01:00+00:00"
    observations = []
    for first, second in (("a-1", "a-2"), ("a-2", "a-1")):
        decision = decide_teaching(
            TeachingSituation(
                learner_message=SHALLOW_COPY_CONFUSION,
                attempts=(
                    _attempt(first, "wrong", occurred_at=same_time),
                    _attempt(second, "wrong", occurred_at=same_time),
                ),
            )
        )
        assert decision.performance.explanation.reviewed is False
        assert decision.performance.explanation.outcome is None
        render = render_teaching_decision(decision)
        assert "解释无效复核" not in render
        assert "对象关系对照" not in render
        observations.append((decision.to_dict(), render))
    assert observations[0] == observations[1]


def test_missing_timestamp_records_do_not_trigger_mechanical_switch() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message=SHALLOW_COPY_CONFUSION,
            attempts=(
                _attempt("a-1", "wrong", occurred_at=None),
                _attempt("a-2", "wrong", occurred_at=None),
            ),
        )
    )
    assert decision.performance.explanation.reviewed is False
    assert "解释无效复核" not in render_teaching_decision(decision)


def test_remediation_correct_and_still_wrong_paths_have_distinct_next_steps() -> None:
    first_two = (
        _attempt("a-1", "wrong", occurred_at="2026-01-01T00:01:00+00:00"),
        _attempt("a-2", "wrong", occurred_at="2026-01-01T00:02:00+00:00"),
    )
    correct = decide_teaching(
        TeachingSituation(
            learner_message="我照新讲法再试一次。",
            attempts=(
                *first_two,
                _attempt("a-3", "correct", occurred_at="2026-01-01T00:03:00+00:00"),
            ),
        )
    )
    still_wrong = decide_teaching(
        TeachingSituation(
            learner_message="我还是不懂，又答错了。",
            attempts=(
                *first_two,
                _attempt("a-3", "wrong", occurred_at="2026-01-01T00:03:00+00:00"),
            ),
        )
    )
    correct_explanation = correct.performance.explanation
    wrong_explanation = still_wrong.performance.explanation
    assert correct_explanation.outcome is RemediationOutcome.CORRECT
    assert wrong_explanation.outcome is RemediationOutcome.STILL_WRONG
    assert correct_explanation.next_step is not None
    assert wrong_explanation.next_step is not None
    assert "补救后答对" in correct_explanation.next_step
    assert "补救后仍答错" in wrong_explanation.next_step
    assert correct_explanation.next_step != wrong_explanation.next_step
    assert correct.question is None
    assert correct.question_about is None
    assert correct.intervention.intervention is Intervention.NO_INTERVENTION
    assert still_wrong.question_about == "explanation"
    assert still_wrong.question is not None and "预测" in still_wrong.question
    assert still_wrong.intervention.intervention is Intervention.CONTRAST
    correct_render = render_teaching_decision(correct)
    wrong_render = render_teaching_decision(still_wrong)
    assert "补救后答对" in correct_render
    assert "补救后仍答错" not in correct_render
    assert "补救后仍答错" in wrong_render
    assert "反例" in wrong_render and "小实验" in wrong_render
    assert "保留未知" in wrong_render
    assert correct_render != wrong_render
    assert correct_explanation.next_approach == wrong_explanation.previous_approach
    assert wrong_explanation.next_approach == "counterexample"


@pytest.mark.parametrize(
    ("message", "intent", "intervention"),
    [
        ("我不做题，只讲讲。", ImmediateIntent.NO_PRACTICE, Intervention.EXPLANATION),
        ("先暂停一下。", ImmediateIntent.PAUSE_OR_STOP, Intervention.NO_INTERVENTION),
        ("不想学了，别再教我。", ImmediateIntent.DECLINE, Intervention.NO_INTERVENTION),
    ],
)
def test_refusal_or_stop_suppresses_prediction_and_card_push(
    message: str,
    intent: ImmediateIntent,
    intervention: Intervention,
) -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message=message,
            attempts=(
                _attempt("a-1", "wrong", occurred_at="2026-01-01T00:01:00+00:00"),
                _attempt("a-2", "wrong", occurred_at="2026-01-01T00:02:00+00:00"),
            ),
        )
    )
    assert decision.control.intent is intent
    assert decision.control.read_only is True
    assert decision.control.practice_allowed is False
    assert decision.intervention.intervention is intervention
    assert Intervention.INDEPENDENT_ATTEMPT not in decision.intervention.allowed
    assert Intervention.HINT not in decision.intervention.allowed
    assert decision.question is None
    assert decision.forced_assessment is False
    assert decision.forced_setup == ()
    rendered = render_teaching_decision(decision)
    assert "本轮只读" in rendered
    assert "解释无效复核" not in rendered
    assert "上一种解释的局限" not in rendered
    assert "对象关系对照" not in rendered
    assert "预测一个新结果" not in rendered
    assert "建卡" not in rendered
    assert "下一步路径" not in rendered


DOCUMENT_ID = "doc-996"
UNIT_ID = "unit-996"
REVISION = "rev-996"
CHUNK_ID = "chunk-996"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
BASE = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
EXCERPT = (
    "赋值让两个变量指向同一个列表。浅拷贝 b = a.copy() 只创建新的外层列表，"
    "嵌套列表仍共享；修改 b[0] 会同时改变 a[0]。"
)
STEM = (
    "命题：执行 a=[[1]]; b=a.copy(); b[0].append(2) 后，"
    "a 的值仍是 [[1]]。请只输入“正确”或“错误”。"
)


def _learning_table_counts(db_path: Path) -> dict[str, int]:
    tables = (
        "answer_attempts",
        "answer_attempt_idempotency",
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "artifacts",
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


def _create_questions_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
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
        insert_question(
            conn,
            id="q-996-1",
            learning_unit_id=UNIT_ID,
            type="judgment",
            stem=STEM,
            answer="错误",
            explanation=EXCERPT,
            source_refs_json="[]",
            difficulty="L2",
            created_at=TIMESTAMP,
        )
        insert_question(
            conn,
            id="q-996-2",
            learning_unit_id=UNIT_ID,
            type="judgment",
            stem="命题：浅拷贝只复制外层列表，嵌套列表仍与原来的内层列表相同。请只输入“正确”或“错误”。",
            answer="正确",
            explanation=EXCERPT,
            source_refs_json="[]",
            difficulty="L2",
            created_at=TIMESTAMP,
        )
        conn.commit()


def _submit(db_path: Path, question_id: str, answer: str, seconds: int) -> None:
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        answer_service.submit_answer_in_connection(
            conn,
            question_id,
            answer,
            timestamp=(BASE + timedelta(seconds=seconds)).isoformat(timespec="seconds"),
        )
        conn.commit()


def _seed_db(db_path: Path) -> None:
    _create_questions_db(db_path)
    _submit(db_path, "q-996-1", "正确", 60)
    _submit(db_path, "q-996-1", "正确", 120)


@pytest.fixture()
def l2_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    _seed_db(db_path)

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


def _run_entry_prompt(
    db_path: Path,
    learning,
    *,
    conversation_id: str,
    message: str,
) -> str:
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(title=conversation_id, conversation_id=conversation_id)
    runtime = _scripted_runtime("按教学决策回应。")
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=conversation_id,
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    return build_prompt(runtime.start_requests[-1])


def test_l2_same_misconception_replay_switches_approach_without_learning_writes(
    l2_database: Path,
) -> None:
    db_path = l2_database
    before = _learning_table_counts(db_path)
    learning = _resolve(db_path)
    assert _learning_table_counts(db_path) == before

    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(title="996-a", conversation_id="conv-996-a")
    runtime = _scripted_runtime("先换对象关系对照，再请你预测新结果。")
    record = start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id="conv-996-a",
        user_input=SHALLOW_COPY_CONFUSION,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    prompt = build_prompt(runtime.start_requests[-1])
    assert "解释无效复核（换教法）" in prompt
    assert "上一种解释的局限" in prompt
    assert "对象关系对照" in prompt
    assert "反例" in prompt and "小实验" in prompt
    assert "预测" in prompt
    assert "不强制建卡" in prompt
    assert "本轮干预：对照" in prompt
    assert record.id
    assert _learning_table_counts(db_path) == before

    decision = decide_from_learning_context(
        learning.to_wire(), learner_message=SHALLOW_COPY_CONFUSION
    )
    assert decision.performance.explanation.outcome is RemediationOutcome.SWITCH
    assert decision.intervention.intervention is Intervention.CONTRAST


def test_l2_cross_question_records_do_not_trigger_switch(
    l2_database: Path,
) -> None:
    db_path = l2_database.parent.parent / "cross" / "index" / "zhifan.sqlite3"
    _create_questions_db(db_path)
    _submit(db_path, "q-996-1", "正确", 60)
    _submit(db_path, "q-996-2", "错误", 120)
    learning = _resolve(db_path)
    decision = decide_from_learning_context(
        learning.to_wire(), learner_message=SHALLOW_COPY_CONFUSION
    )
    assert decision.performance.explanation.reviewed is False
    prompt = render_prompt(
        user_input=SHALLOW_COPY_CONFUSION, learning_context=learning.to_wire()
    )
    assert "解释无效复核" not in prompt
    assert "对象关系对照" not in prompt
    assert decision.question == BLOCKAGE_MINIMAL_QUESTION
    entry_prompt = _run_entry_prompt(
        db_path,
        learning,
        conversation_id="conv-996-cross",
        message=SHALLOW_COPY_CONFUSION,
    )
    assert "解释无效复核" not in entry_prompt
    assert "对象关系对照" not in entry_prompt


def test_l2_same_batch_records_do_not_trigger_switch(l2_database: Path) -> None:
    db_path = (
        l2_database.parent.parent / "same-batch" / "index" / "zhifan.sqlite3"
    )
    _create_questions_db(db_path)
    _submit(db_path, "q-996-1", "正确", 60)
    _submit(db_path, "q-996-1", "正确", 60)
    learning = _resolve(db_path)
    items = learning.to_wire()["learningState"]["observed"]["recentAttempts"]["items"]
    assert len(items) == 2
    assert len({item["occurredAt"] for item in items}) == 1
    decision = decide_from_learning_context(
        learning.to_wire(), learner_message=SHALLOW_COPY_CONFUSION
    )
    assert decision.performance.explanation.reviewed is False
    prompt = render_prompt(
        user_input=SHALLOW_COPY_CONFUSION, learning_context=learning.to_wire()
    )
    assert "解释无效复核" not in prompt
    assert "对象关系对照" not in prompt
    entry_prompt = _run_entry_prompt(
        db_path,
        learning,
        conversation_id="conv-996-same-batch",
        message=SHALLOW_COPY_CONFUSION,
    )
    assert "解释无效复核" not in entry_prompt
    assert "对象关系对照" not in entry_prompt


@pytest.mark.parametrize(
    ("answer", "outcome", "marker", "forbid"),
    [
        ("错误", RemediationOutcome.CORRECT, "补救后答对", "补救后仍答错"),
        ("正确", RemediationOutcome.STILL_WRONG, "补救后仍答错", "补救后答对"),
    ],
)
def test_l2_remediation_correct_and_wrong_branches_diverge(
    l2_database: Path,
    answer: str,
    outcome: RemediationOutcome,
    marker: str,
    forbid: str,
) -> None:
    db_path = l2_database
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        answer_service.submit_answer_in_connection(
            conn,
            "q-996-1",
            answer,
            timestamp=(BASE + timedelta(seconds=180)).isoformat(timespec="seconds"),
        )
        conn.commit()
    learning = _resolve(db_path)
    decision = decide_from_learning_context(
        learning.to_wire(), learner_message="我照新讲法再试一次。"
    )
    assert decision.performance.explanation.outcome is outcome
    rendered = render_teaching_decision(decision)
    assert marker in rendered
    assert forbid not in rendered
    entry_prompt = _run_entry_prompt(
        db_path,
        learning,
        conversation_id=f"conv-996-remediation-{outcome.value}",
        message="我照新讲法再试一次。",
    )
    assert marker in entry_prompt
    assert forbid not in entry_prompt
    if outcome is RemediationOutcome.CORRECT:
        assert decision.question is None
        assert decision.intervention.intervention is Intervention.NO_INTERVENTION
    else:
        assert decision.question_about == "explanation"
        assert decision.question is not None and "预测" in decision.question
        assert "保留未知" in rendered


@pytest.mark.parametrize(
    "message",
    ["我不做题，只讲讲。", "先暂停一下，别再推进了。", "不想学了，结束吧。"],
)
def test_l2_refusal_or_stop_stops_without_prediction_card_or_writes(
    l2_database: Path,
    message: str,
) -> None:
    db_path = l2_database
    before = _learning_table_counts(db_path)
    learning = _resolve(db_path)
    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    services.conversations.create(
        title="996-stop", conversation_id=f"conv-996-stop-{abs(hash(message))}"
    )
    runtime = _scripted_runtime("好，按你的要求停下，不再追问或推卡片。")
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=f"conv-996-stop-{abs(hash(message))}",
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    prompt = build_prompt(runtime.start_requests[-1])
    assert "本轮只读" in prompt
    assert "解释无效复核" not in prompt
    assert "上一种解释的局限" not in prompt
    assert "对象关系对照" not in prompt
    assert "预测一个新结果" not in prompt
    assert "建卡" not in prompt
    assert "下一步路径" not in prompt
    assert _learning_table_counts(db_path) == before
    decision = decide_from_learning_context(
        learning.to_wire(), learner_message=message
    )
    assert decision.control.read_only is True
    assert decision.control.practice_allowed is False
    assert decision.question is None
    assert decision.forced_assessment is False
    assert decision.forced_setup == ()
