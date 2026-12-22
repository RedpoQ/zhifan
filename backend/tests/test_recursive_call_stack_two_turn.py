"""#1147 L1 two-turn acceptance: recursion call stack teaching loop.

The same tmp_path database backs both turns. Turn one reads existing Attempt
Evidence, selects a structured visual scaffold through the real guidance owner
and creates one teaching Activity that asks the learner to predict the next
state. The learner's submission becomes a real Observation on that Activity.
Turn two reads recentObservations, changes the turn plan and Activity identity
based on the Observation, keeps both Activities distinct, and completes one
Activity without claiming Objective mastery or writing Evidence.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import (
    activity_service,
    answer_service,
    goal_intent_service,
    goal_progress_service,
)
from app.services.agent import learning_context
from app.services.agent.adaptive_teaching import TeachingHarness
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import RunState
from app.services.agent.teaching import TeachingMode
from app.services.teaching_activity_service import teaching_activity_id
from app.storage import database
from app.storage.database import init_database
from app.storage.repositories import insert_question
from tests.agent_support import default_profile, make_services

DOCUMENT_ID = "doc-1147"
UNIT_ID = "unit-1147"
REVISION = "rev-1147"
CHUNK_ID = "chunk-1147"
QUESTION_ID = "q-1147"
GOAL_ID = "goal-1147"
CONVERSATION_ID = "conv-1147"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
BASE = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
EXCERPT = "递归函数 fact(n) 先调用 fact(n-1)，返回后再乘以 n。"
LEARNER_MESSAGE = "我递归听了三遍还是写不出阶乘，概念没理解。"
OBSERVATION_AT = (BASE + timedelta(minutes=15)).isoformat(timespec="seconds")
OBSERVATION_BODY = "fact(3) 先等 fact(2) 返回，再把返回值乘上 3。"


def _seed_recursion_database(db_path: Path) -> tuple[str, str]:
    init_database(db_path)
    with database.connection(db_path) as conn:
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
            " VALUES (?,?,?,?,'[]','[]',?,?,'active',?,?)",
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
        insert_question(
            conn,
            id=QUESTION_ID,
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
    goal_intent_service.create_goal(
        db_path=db_path,
        goal_id=GOAL_ID,
        name="看懂递归调用栈",
        goal_kind="open_learning",
    )
    attempt_ids: list[str] = []
    with database.connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        for index in (1, 2):
            submitted = answer_service.submit_answer_in_connection(
                conn,
                QUESTION_ID,
                "错误",
                timestamp=(BASE + timedelta(seconds=60 * index)).isoformat(
                    timespec="seconds"
                ),
            )
            attempt_ids.append(str(submitted.attempt_id))
        conn.commit()
    return attempt_ids[0], attempt_ids[1]


def _table_counts(db_path: Path) -> dict[str, int]:
    tables = (
        "answer_attempts",
        "weakness_items",
        "review_sessions",
        "review_schedules",
        "fsrs_cards",
        "learning_observations",
    )
    with database.connection(db_path) as conn:
        return {
            table: int(
                conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            )
            for table in tables
        }


def _resolve(db_path: Path, *, at: datetime) -> learning_context.LearningContext:
    return learning_context.resolve_learning_context(
        db_path=db_path,
        goal_id=GOAL_ID,
        document_id=DOCUMENT_ID,
        learning_unit_id=UNIT_ID,
        snapshot_at=at.isoformat(timespec="seconds"),
    )


def _reading_stub(document_id: str, unit_id: str, *, db_path: object) -> dict:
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


def test_recursive_call_stack_two_turn_changes_activity_from_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    attempt_one, attempt_two = _seed_recursion_database(db_path)
    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", _reading_stub
    )
    monkeypatch.setattr(database, "get_default_data_dir", lambda: tmp_path)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    before_counts = _table_counts(db_path)
    assert before_counts["learning_observations"] == 0
    assert before_counts["answer_attempts"] == 2

    runtime_one = FakeRuntime()
    services, _store, _clock = make_services(
        runtime=runtime_one,
        db_path=db_path,
        profile=default_profile(),
    )
    services.conversations.create(
        title="递归调用栈", conversation_id=CONVERSATION_ID
    )

    first_learning = _resolve(db_path, at=BASE + timedelta(minutes=10))
    first_record = start_conversation_run(
        services=services,
        adapter=runtime_one,
        conversation_id=CONVERSATION_ID,
        user_input=LEARNER_MESSAGE,
        teaching_mode=TeachingMode.GUIDED.value,
        teaching_harness=TeachingHarness.ADAPTIVE,
        learning=first_learning,
    )
    assert first_record.state is RunState.COMPLETED
    first_trace = runtime_one.start_requests[-1].context["adaptiveTrace"]
    first_guidance = first_trace["teachingTurnGuidance"]
    first_expected = first_trace["expectedObservation"]
    activity_a = teaching_activity_id(first_record.id)

    assert first_trace["recentObservations"]["state"] == "no_records"
    assert first_trace["workspaceProjection"]["state"] == "not_provided"
    assert first_trace["workspaceProjection"]["revision"] is None
    assert first_learning.to_wire()["workspaceProjection"]["state"] == "not_provided"
    assert first_trace["basisSource"] == "learningState.observed.recentAttempts"
    assert first_trace["basisObservationIds"] == []
    assert first_trace["basisAttemptIds"] == [attempt_one, attempt_two]
    assert first_trace["priorActivityId"] is None
    assert first_guidance["kind"] == "plan"
    assert first_guidance["recorded"] is False
    assert first_guidance["writtenAsObservation"] is False
    assert first_guidance["helpLevel"] == "key_knowledge"
    assert first_guidance["mediaForm"] == "static_svg"
    assert first_guidance["learnerOutputKind"] == "prediction"
    assert first_guidance["requireOutputBeforeReveal"] is True
    assert first_guidance["withholdAnswer"] is True
    assert first_guidance["independenceClaimed"] is False
    assert "blockage_cause_key_knowledge" in first_guidance["reasonCodes"]
    assert "learner_output_required_before_reveal" in first_guidance["reasonCodes"]
    assert first_trace["visualRoute"] == first_guidance["visualRoute"]
    assert first_trace["visualRoute"]["capabilityId"] == "explainer.static_svg"
    assert first_trace["visualRoute"]["learnerOutputKind"] == "prediction"
    assert first_trace["visualRoute"]["fallbackUsed"] is False
    assert first_trace["assistanceDecision"]["kind"] == "plan"
    assert first_trace["assistanceDecision"]["policyOwner"] == (
        "app.services.assistance_policy.evaluate_assistance_policy"
    )
    assert first_trace["assistanceDecision"]["writtenAsObservation"] is False
    assert first_expected["kind"] == "plan"
    assert first_expected["activityId"] == activity_a
    assert first_expected["expectation"] == "learner_output_before_reveal"
    assert first_expected["requireOutputBeforeReveal"] is True
    assert first_expected["learnerOutputKind"] == "prediction"
    assert first_expected["visualCapabilityId"] == "explainer.static_svg"
    assert first_trace["activity"]["id"] == activity_a
    assert first_trace["activity"]["claimsObjectiveMastery"] is False
    assert first_trace["activity"]["writesEvidence"] is False

    stored_a = activity_service.get_activity(activity_a, db_path=db_path)
    assert stored_a["activityKind"] == "teaching"
    assert stored_a["status"] == "active"
    assert stored_a["endedAt"] is None
    assert stored_a["goalIds"] == [GOAL_ID]
    assert stored_a["resources"] == [
        {"kind": "document", "id": DOCUMENT_ID, "revision": REVISION},
        {"kind": "reading", "id": UNIT_ID, "revision": REVISION},
    ]
    assert _table_counts(db_path) == before_counts

    client = TestClient(app)
    observation_response = client.post(
        f"/api/activities/{activity_a}/observations",
        json={
            "resourceRef": {"kind": "reading", "id": UNIT_ID},
            "sourceType": "app_observed",
            "method": "prediction_submission",
            "dedupeKey": "prediction-turn-1",
            "occurredAt": OBSERVATION_AT,
            "hintUsed": False,
            "body": OBSERVATION_BODY,
            "details": {
                "result": "correct",
                "judged": True,
                "unitId": UNIT_ID,
            },
        },
    )
    assert observation_response.status_code == 200, observation_response.text
    observation = observation_response.json()["observation"]
    observation_id = observation["id"]
    assert observation["activityId"] == activity_a
    assert observation["sourceType"] == "app_observed"
    assert observation["details"]["result"] == "correct"
    assert observation["capabilityConclusion"] is None

    before_completion = goal_progress_service.read_goal_progress(
        GOAL_ID, db_path=db_path
    )["progress"]
    complete_response = client.post(
        f"/api/activities/{activity_a}/complete",
        json={"status": "completed"},
    )
    assert complete_response.status_code == 200, complete_response.text
    assert complete_response.json()["status"] == "completed"
    assert complete_response.json()["endedAt"] is not None
    after_completion = goal_progress_service.read_goal_progress(
        GOAL_ID, db_path=db_path
    )["progress"]
    assert after_completion["evidenceConclusion"]["status"] == "not_established"
    assert after_completion["evidenceConclusion"]["combinedPercentage"] is None
    assert before_completion["evidenceConclusion"]["status"] == "not_established"
    with database.connection(db_path) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM goals WHERE id = ?", (GOAL_ID,))
            .fetchone()[0]
            == 1
        )

    second_learning = _resolve(db_path, at=BASE + timedelta(minutes=20))
    second_wire = second_learning.to_wire()
    assert second_wire["recentObservations"]["state"] == "records"
    assert [
        item["id"] for item in second_wire["recentObservations"]["items"]
    ] == [observation_id]

    runtime_two = FakeRuntime()
    second_record = start_conversation_run(
        services=services,
        adapter=runtime_two,
        conversation_id=CONVERSATION_ID,
        user_input=LEARNER_MESSAGE,
        teaching_mode=TeachingMode.GUIDED.value,
        teaching_harness=TeachingHarness.ADAPTIVE,
        learning=second_learning,
    )
    assert second_record.state is RunState.COMPLETED
    second_trace = runtime_two.start_requests[-1].context["adaptiveTrace"]
    second_guidance = second_trace["teachingTurnGuidance"]
    second_expected = second_trace["expectedObservation"]
    activity_b = teaching_activity_id(second_record.id)

    assert second_trace["recentObservations"]["state"] == "records"
    assert second_trace["workspaceProjection"]["state"] == "not_provided"
    assert second_trace["workspaceProjection"]["stamp"] is None
    assert second_trace["recentObservations"]["count"] == 1
    assert second_trace["recentObservations"]["source"] == (
        "storage.activity_repository.list_recent_observations"
    )
    assert second_trace["recentObservations"]["observationIds"] == [
        observation_id
    ]
    assert second_trace["observationIds"] == [observation_id]
    assert second_trace["basisSource"] == "recentObservations"
    assert second_trace["basisObservationIds"] == [observation_id]
    assert second_trace["basisAttemptIds"] == []
    assert second_trace["priorActivityId"] == activity_a
    assert second_guidance["kind"] == "plan"
    assert second_guidance["recorded"] is False
    assert second_guidance["writtenAsObservation"] is False
    assert second_guidance["helpLevel"] == "wait"
    assert second_guidance["mediaForm"] == "none"
    assert second_guidance["learnerOutputKind"] is None
    assert second_guidance["requireOutputBeforeReveal"] is False
    assert second_guidance["withholdAnswer"] is True
    assert second_guidance["independenceClaimed"] is False
    assert "fade_after_correct_unaided_or_no_hint" in second_guidance["reasonCodes"]
    assert second_guidance["visualRoute"] is None
    assert second_trace["visualRoute"] is None
    assert first_guidance["helpLevel"] != second_guidance["helpLevel"]
    assert first_guidance["mediaForm"] != second_guidance["mediaForm"]
    assert first_guidance["learnerOutputKind"] != second_guidance["learnerOutputKind"]
    assert first_expected["expectation"] != second_expected["expectation"]
    assert second_expected["kind"] == "plan"
    assert second_expected["activityId"] == activity_b
    assert second_expected["expectation"] == "learner_next_turn_observation"
    assert second_expected["requireOutputBeforeReveal"] is False
    assert second_expected["learnerOutputKind"] is None
    assert second_expected["visualCapabilityId"] is None

    assert activity_b != activity_a
    assert second_trace["activity"]["id"] == activity_b
    assert second_trace["activity"]["runId"] == second_record.id
    assert second_trace["activity"]["status"] == "active"
    assert second_trace["activity"]["claimsObjectiveMastery"] is False
    assert second_trace["activity"]["writesEvidence"] is False
    assert second_trace["plan"]["writtenToLearningObservations"] is False
    assert second_trace["plan"]["writtenAsEvidence"] is False
    assert second_trace["observed"]["kind"] == "observed_learner_performance"
    assert set(second_trace["observed"]["fields"]) == {
        "basisAttemptIds",
        "basisObservationIds",
        "observationIds",
        "priorActivityId",
        "recentObservations",
    }

    stored_a_after = activity_service.get_activity(activity_a, db_path=db_path)
    stored_b = activity_service.get_activity(activity_b, db_path=db_path)
    assert stored_a_after["status"] == "completed"
    assert stored_a_after["endedAt"] is not None
    assert stored_a_after["goalIds"] == [GOAL_ID]
    assert stored_b["activityKind"] == "teaching"
    assert stored_b["status"] == "active"
    assert stored_b["endedAt"] is None
    assert stored_b["goalIds"] == [GOAL_ID]
    assert stored_b["resources"] == stored_a_after["resources"]
    assert [
        row["id"]
        for row in activity_service.list_observations(
            activity_a, db_path=db_path
        )["observations"]
    ] == [observation_id]
    assert (
        activity_service.list_observations(activity_b, db_path=db_path)[
            "observations"
        ]
        == []
    )
    first_stored_trace = services.runs.get_run(first_record.id).context[
        "adaptiveTrace"
    ]
    second_stored_trace = services.runs.get_run(second_record.id).context[
        "adaptiveTrace"
    ]
    assert first_stored_trace["activity"]["id"] == activity_a
    assert second_stored_trace["activity"]["id"] == activity_b
    assert second_stored_trace["priorActivityId"] == activity_a

    after_counts = _table_counts(db_path)
    assert after_counts["learning_observations"] == 1
    for table in (
        "answer_attempts",
        "weakness_items",
        "review_sessions",
        "review_schedules",
        "fsrs_cards",
    ):
        assert after_counts[table] == before_counts[table], table
    final_progress = goal_progress_service.read_goal_progress(
        GOAL_ID, db_path=db_path
    )["progress"]
    assert final_progress["evidenceConclusion"]["status"] == "not_established"
    assert final_progress["evidenceConclusion"]["combinedPercentage"] is None
