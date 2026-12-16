"""Replay regression for the V4 A04-1 learning-fact ownership matrix.

The matrix lives in ``docs/architecture/LEARNING_FACT_OWNERSHIP_MATRIX.md``.
These tests drive the real Application owners against isolated SQLite files and
assert that replaying one submission changes no Attempt, observation, judgment,
manual-session, FSRS or historical-task row. Cross-entry readers must still see
one fact, and the four formal Policy services must stay off API and UI surfaces.
"""

from __future__ import annotations

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services import (
    activity_service,
    answer_service,
    artifact_service,
    document_ingestion,
    document_parsers,
    evidence_aggregation_service,
    evidence_interpretation_service,
    fsrs_card_service,
    goal_objective_service,
    instrument_objective_service,
    learning_loop_projection_service,
    learning_unit_service,
    question_service,
    recall_service,
    release_projection_service,
    review_session_service,
    review_validation_service,
    study_thread_objective,
    study_thread_service,
)
from app.services.agent import learning_context
from app.services.answer_service import AnswerIdempotencyConflict
from app.services.review_task_service import LegacyWeaknessReviewTaskReadOnlyError
from app.services.study_thread_service import StudyThreadError
from app.storage import database, init_database
from app.storage.repositories import insert_question
from tests import legacy_review_fixtures

ROOT = Path(__file__).resolve().parents[2]
MATRIX_DOC = ROOT / "docs" / "architecture" / "LEARNING_FACT_OWNERSHIP_MATRIX.md"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
AS_OF = "2026-01-02T00:00:00+00:00"
POLICY_SERVICES = (
    "deterministic_policy_service",
    "decision_trace_service",
    "action_session_service",
    "learning_loop_projection_service",
)
COUNTED_TABLES = (
    "questions",
    "answer_attempts",
    "weakness_items",
    "answer_attempt_idempotency",
    "learning_activities",
    "learning_observations",
    "study_thread_receipts",
    "review_sessions",
    "review_session_prompts",
    "review_session_responses",
    "review_schedules",
    "review_tasks",
    "review_validation_attempts",
    "recall_submissions",
    "fsrs_cards",
    "fsrs_review_history",
    "release_review_attempts",
    "decision_traces",
    "action_events",
)


def _raw_pack() -> dict[str, object]:
    return {
        "hint": "先回想概念 A 与概念 B 的区别。",
        "items": [
            {
                "kind": "true_false",
                "prompt": "概念 A 与概念 B 是同一个理论框架。",
                "options": [
                    {
                        "key": "true",
                        "label": "正确",
                        "isCorrect": False,
                        "explanation": "两者是不同的理论框架。",
                    },
                    {
                        "key": "false",
                        "label": "错误",
                        "isCorrect": True,
                        "explanation": "两者有重要区别。",
                    },
                ],
                "noteTakeaway": "两者不是同一个框架。",
            },
            {
                "kind": "single_choice",
                "prompt": "概念 A 属于下面哪一类？",
                "options": [
                    {
                        "key": "A",
                        "label": "理论框架一",
                        "isCorrect": True,
                        "explanation": "概念 A 属于这一类。",
                    },
                    {
                        "key": "B",
                        "label": "理论框架二",
                        "isCorrect": False,
                        "explanation": "这是另一类。",
                    },
                    {
                        "key": "C",
                        "label": "理论框架三",
                        "isCorrect": False,
                        "explanation": "这也是另一类。",
                    },
                ],
                "noteTakeaway": "概念 A 属于理论框架一。",
            },
        ],
    }


def _db(data_root: Path) -> Path:
    return data_root / "index" / "zhifan.sqlite3"


@pytest.fixture()
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "data"
    (root / "index").mkdir(parents=True)
    db_path = root / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    init_database(db_path)
    return root


def _counts(db_path: Path) -> dict[str, int]:
    with closing(database.get_readonly_connection(db_path)) as conn:
        return {
            table: int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            for table in COUNTED_TABLES
        }


def _delta(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    return {
        key: after[key] - before[key]
        for key in before
        if after[key] != before[key]
    }


def _snapshot(db_path: Path) -> dict[str, list[tuple[object, ...]]]:
    with closing(database.get_readonly_connection(db_path)) as conn:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        return {
            table: sorted(
                [tuple(row) for row in conn.execute(f'SELECT * FROM "{table}"')],
                key=repr,
            )
            for table in tables
        }


def _latest_attempt_id(db_path: Path, question_id: str) -> str:
    with closing(database.get_readonly_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT id FROM answer_attempts WHERE question_id = ? "
            "ORDER BY rowid DESC LIMIT 1",
            (question_id,),
        ).fetchone()
    assert row is not None
    return str(row[0])


def _seed_unit(
    db_path: Path,
    *,
    document_id: str = "doc-1",
    unit_id: str = "unit-1",
    chunk_id: str = "chunk-1",
) -> None:
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents "
            "(id, title, file_name, file_path, page_count, status, "
            "created_at, updated_at, current_content_revision_id) "
            "VALUES (?, '资料', 'notes.md', '/tmp/notes.md', 1, 'ready', "
            "?, ?, 'rev-1')",
            (document_id, TIMESTAMP, TIMESTAMP),
        )
        conn.execute(
            "INSERT INTO chunks "
            "(id, document_id, page_start, page_end, section, content, "
            "token_count, created_at) "
            "VALUES (?, ?, 1, 1, '概念', '概念 A 与概念 B 是不同的理论框架。', 12, ?)",
            (chunk_id, document_id, TIMESTAMP),
        )
        conn.execute(
            "INSERT INTO learning_units "
            "(id, document_id, title, summary, key_points_json, difficulties_json, "
            "source_refs_json, content_revision_id, status, created_at, updated_at) "
            "VALUES (?, ?, '概念区分', '摘要', '[]', '[]', ?, 'rev-1', 'active', ?, ?)",
            (
                unit_id,
                document_id,
                json.dumps([{"chunkId": chunk_id}]),
                TIMESTAMP,
                TIMESTAMP,
            ),
        )
        conn.commit()


def _seed_judgment_question(
    db_path: Path,
    unit_id: str,
    question_id: str,
    *,
    stem: str = "命题：概念 A 与概念 B 是不同的理论框架。请只输入“正确”或“错误”。",
) -> None:
    with database.get_connection(db_path) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="judgment",
            stem=stem,
            answer="正确",
            explanation="标准要点。",
            source_refs_json="[]",
            difficulty=None,
            created_at=TIMESTAMP,
        )
        conn.commit()


def _seed_choice_question(db_path: Path, unit_id: str, question_id: str) -> None:
    options = [
        {"key": "A", "text": "甲导致乙"},
        {"key": "B", "text": "乙导致甲"},
    ]
    with database.get_connection(db_path) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="multiple_choice",
            interaction_mode="multiple_choice",
            stem="图 3 展示的因果方向是哪一个？",
            answer="甲导致乙",
            explanation="按箭头方向判断。",
            options_json=json.dumps(options, ensure_ascii=False),
            correct_answers_json=json.dumps(["A"]),
            source_refs_json="[]",
            difficulty="L2",
            created_at=TIMESTAMP,
        )
        conn.commit()


def _create_thread(
    db_path: Path, *, key: str, thread_source: dict[str, str] | None
) -> dict:
    request = {
        "db_path": db_path,
        "problem_statement": "讲清图 3 的因果方向",
        "idempotency_key": key,
    }
    if thread_source is not None:
        request["source"] = thread_source
    created = study_thread_service.create_thread(**request)
    return created["bundle"]["thread"]


def test_matrix_document_is_versioned_and_names_required_boundaries() -> None:
    text = MATRIX_DOC.read_text(encoding="utf-8")
    for required in (
        "zhifan_learning_fact_ownership_v1",
        "main@db42ee41",
        "矩阵版本",
        "题面 Question",
        "原答 AnswerAttempt",
        "作答观察 ObservationContext",
        "学习活动与观察",
        "Evidence Interpretation",
        "Warranted Claim Profile",
        "FSRS 卡与评分历史",
        "手动复习会话",
        "历史 ReviewTask",
        "产品目标与意图版本",
        "正式能力目标 ObjectiveVersion",
        "正式 GoalVersion",
        "旧单元退出队列",
        "DSH 读写授权",
        "A16",
        "暂不接 UI",
        "deterministic_policy_service",
        "decision_trace_service",
        "action_session_service",
        "learning_loop_projection_service",
        "answer_service",
        "question_service",
        "activity_service",
        "fsrs_card_service",
        "release_projection_service",
        "review_session_service",
        "goal_intent_service",
        "goal_objective_service",
        "backend/tests/test_learning_fact_ownership_matrix.py",
    ):
        assert required in text, f"matrix is missing required term: {required}"
    assert "不合表、不迁移、不新增业务入口" in text
    assert "重复写入不得被当成正确行为" in text
    assert "产品意图 ≠ 正式能力目标" in text


def test_policy_internal_services_have_no_api_or_frontend_entry() -> None:
    surfaces = (
        ROOT / "backend" / "app" / "api",
        ROOT / "frontend" / "src",
    )
    for surface in surfaces:
        for path in sorted(surface.rglob("*")):
            if path.suffix not in {".py", ".ts", ".tsx"} or not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            for service_name in POLICY_SERVICES:
                assert service_name not in text, (
                    f"{path.relative_to(ROOT)} references internal Policy service "
                    f"{service_name}; these services stay off API/UI"
                )
    for service_name in POLICY_SERVICES:
        assert (ROOT / "backend" / "app" / "services" / f"{service_name}.py").is_file()


def test_unit_question_replay_records_one_attempt_observation_and_fsrs_rating(
    data_root: Path,
) -> None:
    db_path = _db(data_root)
    _seed_unit(db_path)
    _seed_judgment_question(db_path, "unit-1", "q-unit")
    thread = _create_thread(
        db_path,
        key="thread-unit",
        thread_source={"documentId": "doc-1", "learningUnitId": "unit-1"},
    )
    before = _counts(db_path)
    first = answer_service.submit_answer(
        "q-unit", "正确", db_path=db_path, idempotency_key="unit-submit"
    )
    assert first is not None
    assert first.result == "correct"
    assert first.replayed is False
    after_first = _counts(db_path)
    assert _delta(before, after_first) == {
        "answer_attempts": 1,
        "answer_attempt_idempotency": 1,
        "fsrs_cards": 1,
        "fsrs_review_history": 1,
    }
    snapshot = _snapshot(db_path)

    replay = answer_service.submit_answer(
        "q-unit", "正确", db_path=db_path, idempotency_key="unit-submit"
    )
    assert replay is not None
    assert replay.replayed is True
    assert replay.attempt_id == first.attempt_id
    assert _counts(db_path) == after_first
    assert _snapshot(db_path) == snapshot

    with closing(database.get_readonly_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT observation_context_json FROM answer_attempts WHERE id = ?",
            (first.attempt_id,),
        ).fetchone()
    assert row is not None
    observation = json.loads(row["observation_context_json"])
    assert observation["observationKind"] == "performance"
    assert observation["performanceResult"] == "correct"
    assert observation["instrumentSnapshotId"]
    assert observation["rawSubmission"]["answer"] == "正确"

    detail = recall_service.get_attempt("doc-1", first.attempt_id, db_path=db_path)
    assert detail["attemptId"] == first.attempt_id
    assert detail["rawAnswer"] == "正确"
    assert detail["observationKind"] == "performance"
    history = recall_service.list_history("doc-1", db_path=db_path)
    assert [item["attemptId"] for item in history["attempts"]] == [first.attempt_id]

    release = release_projection_service.read_unit_release("unit-1", db_path=db_path)
    assert release is not None and release.learning_unit_id == "unit-1"
    card = fsrs_card_service.get_card("release:unit-1", db_path=db_path)
    assert card is not None and card["review_count"] == 1
    reviews = fsrs_card_service.list_reviews("release:unit-1", db_path=db_path)
    assert len(reviews) == 1
    assert reviews[0]["attempt_id"] == first.attempt_id
    assert reviews[0]["rating"] == 3

    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["thread"]["id"] == thread["id"]
    ledger = evidence_interpretation_service.read_evidence_ledger(db_path=db_path)
    assert [item["attemptId"] for item in ledger] == [first.attempt_id]

    with pytest.raises(AnswerIdempotencyConflict):
        answer_service.submit_answer(
            "q-unit", "错误", db_path=db_path, idempotency_key="unit-submit"
        )
    assert _snapshot(db_path) == snapshot


def test_practice_pack_item_replay_is_one_attempt_observation_and_fsrs(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db(data_root)
    _seed_unit(db_path)
    thread = _create_thread(
        db_path,
        key="thread-pack",
        thread_source={"documentId": "doc-1", "learningUnitId": "unit-1"},
    )
    monkeypatch.setattr(
        study_thread_service,
        "_pack_model_generation",
        lambda *_args, **_kwargs: json.loads(json.dumps(_raw_pack())),
    )
    generated = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert generated["status"] == "applied"
    item = next(
        entry for entry in generated["pack"]["items"] if entry["kind"] == "true_false"
    )
    wrong_key = "true"
    correct_key = "false"

    before = _counts(db_path)
    first = study_thread_service.submit_practice_pack_item(
        thread["id"],
        item["itemId"],
        db_path=db_path,
        idempotency_key="pack-submit",
        selected_key=wrong_key,
    )
    assert first["status"] == "applied"
    assert first["result"] == "wrong"
    after_first = _counts(db_path)
    assert _delta(before, after_first) == {
        "answer_attempts": 1,
        "answer_attempt_idempotency": 1,
        "weakness_items": 1,
        "learning_activities": 1,
        "learning_observations": 1,
        "study_thread_receipts": 1,
        "fsrs_cards": 1,
        "fsrs_review_history": 1,
    }
    snapshot = _snapshot(db_path)

    replay = study_thread_service.submit_practice_pack_item(
        thread["id"],
        item["itemId"],
        db_path=db_path,
        idempotency_key="pack-submit",
        selected_key=wrong_key,
    )
    assert replay["status"] == "already_applied"
    assert replay["itemId"] == first["itemId"]
    assert replay["observationId"] == first["observationId"]
    assert replay["weaknessItemId"] == first["weaknessItemId"]
    assert _counts(db_path) == after_first
    assert _snapshot(db_path) == snapshot

    read = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert read["status"] == "ready"
    assert list(read["submissions"]) == [item["itemId"]]
    assert read["submissions"][item["itemId"]]["review"]["cardId"] == "release:unit-1"
    observations = activity_service.list_observations(
        f"activity-pack-{thread['id']}", db_path=db_path
    )
    assert [entry["id"] for entry in observations["observations"]] == [
        first["observationId"]
    ]
    reviews = fsrs_card_service.list_reviews("release:unit-1", db_path=db_path)
    assert len(reviews) == 1
    assert reviews[0]["rating"] == 1
    attempt_id = _latest_attempt_id(db_path, item["questionId"])
    assert recall_service.get_attempt("doc-1", attempt_id, db_path=db_path)[
        "attemptId"
    ] == attempt_id
    history = recall_service.list_history("doc-1", db_path=db_path)
    assert [entry["attemptId"] for entry in history["attempts"]] == [attempt_id]

    with pytest.raises(StudyThreadError) as conflict:
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            item["itemId"],
            db_path=db_path,
            idempotency_key="pack-submit",
            selected_key=correct_key,
        )
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"
    with pytest.raises(StudyThreadError) as duplicate:
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            item["itemId"],
            db_path=db_path,
            idempotency_key="pack-other",
            selected_key=wrong_key,
        )
    assert duplicate.value.code == "PRACTICE_PACK_ITEM_ALREADY_SUBMITTED"
    assert _snapshot(db_path) == snapshot


def test_challenge_replay_records_one_attempt_response_and_fsrs_rating(
    data_root: Path,
) -> None:
    db_path = _db(data_root)
    _seed_unit(db_path)
    _seed_choice_question(db_path, "unit-1", "q-choice")
    thread = _create_thread(
        db_path,
        key="thread-challenge",
        thread_source={"documentId": "doc-1", "learningUnitId": "unit-1"},
    )
    started = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="challenge-start",
        expected_thread_revision=thread["revision"],
        mode="manual",
        practice_question_id="q-choice",
    )
    challenge = started["challenge"]
    assert challenge["practiceQuestionId"] == "q-choice"
    assert challenge["reviewSessionId"]

    before = _counts(db_path)
    first = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="challenge-submit",
        selected_option_keys=["B"],
    )
    judgement = first["submission"]["formalJudgement"]
    assert judgement["source"] == "app_judged"
    assert judgement["result"] == "wrong"
    attempt_id = judgement["attemptId"]
    after_first = _counts(db_path)
    assert _delta(before, after_first) == {
        "answer_attempts": 1,
        "answer_attempt_idempotency": 1,
        "weakness_items": 1,
        "study_thread_receipts": 1,
        "review_session_responses": 1,
        "fsrs_cards": 1,
        "fsrs_review_history": 1,
    }
    snapshot = _snapshot(db_path)

    replay = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="challenge-submit",
        selected_option_keys=["B"],
    )
    assert replay["submission"]["formalJudgement"]["attemptId"] == attempt_id
    assert replay["submission"]["responseId"] == first["submission"]["responseId"]
    assert _counts(db_path) == after_first
    assert _snapshot(db_path) == snapshot

    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["latestSubmission"]["formalJudgement"]["attemptId"] == attempt_id
    assert len(bundle["checkpoints"]) == 1
    assert recall_service.get_attempt("doc-1", attempt_id, db_path=db_path)[
        "attemptId"
    ] == attempt_id
    session = review_session_service.get_session(
        challenge["reviewSessionId"], db_path=db_path
    )
    assert len(session["records"]["responses"]) == 1
    reviews = fsrs_card_service.list_reviews("release:unit-1", db_path=db_path)
    assert len(reviews) == 1
    assert reviews[0]["attempt_id"] == attempt_id
    assert reviews[0]["rating"] == 1

    with pytest.raises(StudyThreadError) as submitted:
        study_thread_service.submit_challenge(
            thread["id"],
            challenge["promptId"],
            db_path=db_path,
            idempotency_key="challenge-other",
            selected_option_keys=["B"],
        )
    assert submitted.value.code == "CHALLENGE_ALREADY_SUBMITTED"
    assert _snapshot(db_path) == snapshot


def test_capability_goal_question_replay_keeps_one_attempt_and_derived_verdict(
    data_root: Path,
) -> None:
    db_path = _db(data_root)
    thread = _create_thread(db_path, key="thread-objective", thread_source=None)
    criterion = {
        "type": "retrieval_text_set_v1",
        "responseMode": "text",
        "completion": "all_required",
        "requiredElements": [
            {"id": "r1", "acceptedTexts": ["定义域、对应法则、值域"]}
        ],
    }
    sealed = study_thread_objective.seal_objective_version(
        thread["id"],
        db_path=db_path,
        idempotency_key="seal-objective",
        action_text="回忆并写出",
        content_text="函数定义的三个必要条件",
        criterion=criterion,
    )
    version_id = sealed["objectiveVersion"]["id"]
    generated = instrument_objective_service.generate_questions_for_objective(
        version_id, db_path=db_path, max_questions=1
    )
    question_service.save_questions(generated, db_path=db_path)
    question_id = generated[0].id
    goal = goal_objective_service.create_goal_version(
        db_path=db_path,
        outcome_text="在考试中回忆函数定义",
        mode="exam",
        scope={"documentIds": []},
        objective_version_ids=(version_id,),
    )
    before_projection = learning_loop_projection_service.read_learning_loop_projection(
        db_path=db_path, goal_version_id=goal["id"]
    )
    assert before_projection["state"] == "no_active_action"
    assert (
        "criterion_text_contract_not_actionable_under_policy_v1"
        in before_projection["reasonCodes"]
    )

    before = _counts(db_path)
    first = answer_service.submit_answer(
        question_id,
        "定义域、对应法则、值域",
        db_path=db_path,
        idempotency_key="objective-submit",
    )
    assert first is not None
    assert first.result == "correct"
    after_first = _counts(db_path)
    assert _delta(before, after_first) == {
        "answer_attempts": 1,
        "answer_attempt_idempotency": 1,
        "fsrs_cards": 1,
        "fsrs_review_history": 1,
    }
    ledger = evidence_interpretation_service.read_evidence_ledger(
        db_path=db_path, objective_version_id=version_id
    )
    assert len(ledger) == 1
    assert ledger[0]["attemptId"] == first.attempt_id
    assert ledger[0]["contribution"] == "supporting"
    profile = evidence_aggregation_service.read_claim_profile(
        db_path=db_path, objective_version_id=version_id
    )
    assert profile["supported"] is True
    assert profile["contested"] is False
    assert profile["supportingAttemptIds"] == [first.attempt_id]
    snapshot = _snapshot(db_path)

    replay = answer_service.submit_answer(
        question_id,
        "定义域、对应法则、值域",
        db_path=db_path,
        idempotency_key="objective-submit",
    )
    assert replay is not None
    assert replay.replayed is True
    assert replay.attempt_id == first.attempt_id
    assert _counts(db_path) == after_first
    assert _snapshot(db_path) == snapshot
    assert (
        evidence_aggregation_service.read_claim_profile(
            db_path=db_path, objective_version_id=version_id
        )
        == profile
    )

    context = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread["id"], snapshot_at=AS_OF
    )
    assert context.learning_state is not None
    evidence = context.learning_state["observed"]["objectiveEvidence"]
    assert evidence["supportingAttemptIds"] == [first.attempt_id]
    assert evidence["supportingCount"] == 1
    after_projection = learning_loop_projection_service.read_learning_loop_projection(
        db_path=db_path, goal_version_id=goal["id"]
    )
    assert after_projection == before_projection
    final_counts = _counts(db_path)
    assert final_counts["decision_traces"] == 0
    assert final_counts["action_events"] == 0
    assert _snapshot(db_path) == snapshot


def test_openui_artifact_replay_records_one_observation_manual_session_and_fsrs_rating(
    data_root: Path,
) -> None:
    db_path = _db(data_root)
    _seed_unit(db_path)
    _seed_judgment_question(db_path, "unit-1", "q-openui")
    artifact = artifact_service.create_artifact(
        kind="openui",
        title="交互探测卡",
        document=[
            {
                "id": "component-1",
                "component": "shortAnswer",
                "props": {"prompt": "请判断命题是否正确。"},
            }
        ],
        raw="[]",
        sources=[],
        catalog_version=1,
        schema_version=1,
        practice_question_id="q-openui",
        db_path=db_path,
    )
    artifact_id = artifact["artifactId"]

    before = _counts(db_path)
    first = artifact_service.submit_artifact_answer(
        artifact_id=artifact_id,
        expected_revision=1,
        component_id="component-1",
        answer={"kind": "short-answer", "text": "错误"},
        hint_used=False,
        submitted_at="2026-01-02T00:00:00Z",
        db_path=db_path,
    )
    assert first["status"] == "applied"
    feedback = first["feedback"]
    assert feedback["judgement"]["result"] == "wrong"
    assert feedback["judgement"]["attemptId"]
    attempt_id = feedback["judgement"]["attemptId"]
    assert first["observation"]["body"] == "错误"
    after_first = _counts(db_path)
    assert _delta(before, after_first) == {
        "answer_attempts": 1,
        "answer_attempt_idempotency": 1,
        "weakness_items": 1,
        "learning_activities": 1,
        "learning_observations": 1,
        "review_sessions": 1,
        "review_session_responses": 1,
        "review_schedules": 1,
        "fsrs_cards": 1,
        "fsrs_review_history": 1,
    }
    assert after_first["release_review_attempts"] == before["release_review_attempts"]
    snapshot = _snapshot(db_path)

    replay = artifact_service.submit_artifact_answer(
        artifact_id=artifact_id,
        expected_revision=1,
        component_id="component-1",
        answer={"kind": "short-answer", "text": "错误"},
        hint_used=False,
        submitted_at="2026-01-02T00:00:00Z",
        db_path=db_path,
    )
    assert replay["status"] == "already_applied"
    assert replay["observation"]["id"] == first["observation"]["id"]
    assert replay["feedback"]["judgement"]["attemptId"] == attempt_id
    assert _counts(db_path) == after_first
    assert _snapshot(db_path) == snapshot

    observations = activity_service.list_observations(
        first["activityId"], db_path=db_path
    )
    assert [entry["id"] for entry in observations["observations"]] == [
        first["observation"]["id"]
    ]
    session_id = feedback["review"]["sessionId"]
    session = review_session_service.get_session(session_id, db_path=db_path)
    assert len(session["records"]["responses"]) == 1
    assert (
        session["records"]["responses"][0]["observationId"]
        == first["observation"]["id"]
    )
    schedules = review_session_service.list_schedules(
        session_id=session_id, db_path=db_path
    )
    assert len(schedules) == 1
    detail = recall_service.get_attempt("doc-1", attempt_id, db_path=db_path)
    assert detail["attemptId"] == attempt_id
    assert detail["rawAnswer"] == "错误"
    history = recall_service.list_history("doc-1", db_path=db_path)
    assert [entry["attemptId"] for entry in history["attempts"]] == [attempt_id]
    view = artifact_service.get_artifact(artifact_id, db_path=db_path)
    assert view["practiceQuestionId"] == "q-openui"


def test_source_bound_recall_replay_records_one_attempt_and_no_review_side_effects(
    data_root: Path,
) -> None:
    db_path = _db(data_root)
    source = data_root / "recall-source.md"
    source.write_text(
        "# 概念\n\n概念 A 是某种特定的理论框架。它与概念 B 有重要区别。\n",
        encoding="utf-8",
        newline="\n",
    )
    ingested = document_ingestion.ingest_parsed_document(
        document_parsers.parse_markdown(source),
        source,
        db_path=db_path,
        data_dir=data_root,
    )
    units = learning_unit_service.generate_learning_units_for_document(
        ingested.documentId, db_path=db_path, chunks_per_unit=1
    )
    learning_unit_service.save_learning_units(
        ingested.documentId, units, db_path=db_path
    )
    task = recall_service.create_recall(
        ingested.documentId, units[0].id, db_path=db_path
    )
    assert task["generationPath"] == "source_bound_recall_v1"

    before = _counts(db_path)
    first = recall_service.submit_recall(
        task["questionId"],
        answer="用自己的话复述",
        action="answer",
        idempotency_key="recall-submit",
        db_path=db_path,
    )
    after_first = _counts(db_path)
    assert _delta(before, after_first) == {
        "answer_attempts": 1,
        "recall_submissions": 1,
    }
    assert after_first["weakness_items"] == before["weakness_items"]
    assert after_first["fsrs_cards"] == before["fsrs_cards"]
    assert after_first["fsrs_review_history"] == before["fsrs_review_history"]
    snapshot = _snapshot(db_path)

    replay = recall_service.submit_recall(
        task["questionId"],
        answer="用自己的话复述",
        action="answer",
        idempotency_key="recall-submit",
        db_path=db_path,
    )
    assert replay["attemptId"] == first["attemptId"]
    assert _counts(db_path) == after_first
    assert _snapshot(db_path) == snapshot

    detail = recall_service.get_attempt(
        ingested.documentId, first["attemptId"], db_path=db_path
    )
    assert detail["rawAnswer"] == "用自己的话复述"
    assert detail["observationKind"] == "unknown"
    assert detail["systemEvaluation"]["scorerRan"] is False
    history = recall_service.list_history(ingested.documentId, db_path=db_path)
    assert [entry["attemptId"] for entry in history["attempts"]] == [first["attemptId"]]


def test_due_review_card_replay_records_one_release_attempt_and_one_rating(
    data_root: Path,
) -> None:
    db_path = _db(data_root)
    _seed_unit(db_path)
    _seed_judgment_question(db_path, "unit-1", "q-due")
    now = datetime.now(UTC)
    past = now - timedelta(days=10)
    card_id = "release:unit-1"
    fsrs_card_service.create_card("unit-1", db_path=db_path, card_id=card_id, now=past)
    fsrs_card_service.record_rating(card_id, 1, db_path=db_path, now=past)
    queue = release_projection_service.read_today_reviews(db_path=db_path, now=now)
    item = next(entry for entry in queue.items if entry.card_id == card_id)

    before = _counts(db_path)
    first = answer_service.submit_answer(
        "q-due",
        "正确",
        db_path=db_path,
        idempotency_key="due-submit",
        review_card_id=card_id,
        expected_review_due_at=item.due_at,
        now=now,
    )
    assert first is not None
    assert first.result == "correct"
    after_first = _counts(db_path)
    assert _delta(before, after_first) == {
        "answer_attempts": 1,
        "answer_attempt_idempotency": 1,
        "fsrs_review_history": 1,
        "release_review_attempts": 1,
    }
    snapshot = _snapshot(db_path)

    replay = answer_service.submit_answer(
        "q-due",
        "正确",
        db_path=db_path,
        idempotency_key="due-submit",
        review_card_id=card_id,
        expected_review_due_at=item.due_at,
        now=now,
    )
    assert replay is not None
    assert replay.replayed is True
    assert replay.attempt_id == first.attempt_id
    assert _counts(db_path) == after_first
    assert _snapshot(db_path) == snapshot

    reviews = fsrs_card_service.list_reviews(card_id, db_path=db_path)
    assert [review["rating"] for review in reviews] == [1, 3]
    assert reviews[-1]["attempt_id"] == first.attempt_id
    with closing(database.get_readonly_connection(db_path)) as conn:
        release_row = conn.execute(
            "SELECT card_id, counts_toward_daily_limit FROM release_review_attempts "
            "WHERE attempt_id = ?",
            (first.attempt_id,),
        ).fetchone()
    assert release_row is not None
    assert release_row["card_id"] == card_id
    assert release_row["counts_toward_daily_limit"] == 1
    queue_after = release_projection_service.read_today_reviews(
        db_path=db_path, now=now
    )
    assert all(entry.card_id != card_id for entry in queue_after.items)
    detail = recall_service.get_attempt("doc-1", first.attempt_id, db_path=db_path)
    assert detail["attemptId"] == first.attempt_id


def test_legacy_weakness_review_task_validation_replay_is_read_only_history(
    data_root: Path,
) -> None:
    db_path = _db(data_root)
    _seed_unit(db_path)
    _seed_judgment_question(db_path, "unit-1", "q-legacy")
    wrong = answer_service.submit_answer(
        "q-legacy", "错误", db_path=db_path, idempotency_key="legacy-wrong"
    )
    assert wrong is not None and wrong.weakness_item_id is not None
    with database.get_connection(db_path) as conn:
        task_id = legacy_review_fixtures.seed_task(
            conn, wrong.weakness_item_id, task_id="legacy-task"
        )
        conn.commit()
    legacy_review_fixtures.seed_validation(
        db_path,
        task_id,
        answer="正确",
        key="legacy-validation",
        result="correct",
    )
    snapshot = _snapshot(db_path)
    replay = review_validation_service.submit_review_validation(
        task_id,
        answer="正确",
        answer_payload=None,
        idempotency_key="legacy-validation",
        db_path=db_path,
    )
    assert replay is not None
    assert replay.replayed is True
    assert replay.result == "correct"
    assert _snapshot(db_path) == snapshot
    with pytest.raises(LegacyWeaknessReviewTaskReadOnlyError):
        review_validation_service.submit_review_validation(
            task_id,
            answer="正确",
            answer_payload=None,
            idempotency_key="legacy-new-validation",
            db_path=db_path,
        )
    assert _snapshot(db_path) == snapshot
    counts = _counts(db_path)
    assert counts["review_tasks"] == 1
    assert counts["review_validation_attempts"] == 1
