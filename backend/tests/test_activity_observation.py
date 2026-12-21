"""Activities, observations, external records, and the legacy attempt adapter.

Contract: `docs/architecture/DESKTOP_V1_CONTRACTS.md` §2. An activity records
that something happened; an observation records one fact with an explicit
source; neither asserts capability, and neither updates weakness/review state.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services import activity_service
from app.services.activity_service import (
    ActivityError,
    complete_activity,
    get_activity,
    list_legacy_observation_refs,
    list_observations,
    record_external_learning,
    record_observation,
    start_activity,
)
from app.services.teaching_activity_service import (
    TeachingActivityLedger,
    abandon_teaching_activity,
    ensure_teaching_activity,
    teaching_activity_id,
)
from app.storage import database, init_database
from app.storage.repositories import (
    insert_answer_attempt,
    insert_document,
    insert_learning_unit,
    insert_question,
)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _seed_document(db_path: Path, document_id: str = "doc-1") -> str:
    with closing(database.get_connection(db_path)) as conn:
        insert_document(
            conn,
            id=document_id,
            title="测试资料",
            file_name="a.pdf",
            file_path="/a.pdf",
            page_count=1,
            status="ready",
            created_at=_now(),
            updated_at=_now(),
        )
        conn.commit()
        return conn.execute(
            "SELECT current_content_revision_id FROM documents WHERE id = ?", (document_id,)
        ).fetchone()[0]


def _seed_unit(db_path: Path, document_id: str = "doc-1", unit_id: str = "lu-1") -> str:
    revision = _seed_document(db_path, document_id)
    with closing(database.get_connection(db_path)) as conn:
        insert_learning_unit(
            conn,
            id=unit_id,
            document_id=document_id,
            title="单元",
            summary="摘要",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=_now(),
            updated_at=_now(),
        )
        conn.commit()
    return revision


def _seed_attempt(db_path: Path) -> str:
    _seed_unit(db_path)
    with closing(database.get_connection(db_path)) as conn:
        insert_question(
            conn,
            id="question-1",
            learning_unit_id="lu-1",
            type="concept_recall",
            stem="问题",
            answer="答案",
            explanation="",
            source_refs_json="[]",
            difficulty=None,
            created_at=_now(),
        )
        insert_answer_attempt(
            conn,
            id="attempt-1",
            question_id="question-1",
            user_answer="错误回答",
            result="wrong",
            missing_points_json="[]",
            error_reason="",
            source_refs_json="[]",
            created_at=_now(),
        )
        conn.commit()
    return "attempt-1"


def _seed_goal(db_path: Path, goal_id: str = "goal-1") -> str:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("INSERT INTO goals (id, created_at) VALUES (?, ?)", (goal_id, _now()))
        conn.commit()
    return goal_id


def _observation_count(db_path: Path) -> int:
    with closing(database.get_connection(db_path)) as conn:
        return conn.execute("SELECT COUNT(*) FROM learning_observations").fetchone()[0]


# ---------------------------------------------------------------------------
# Activities
# ---------------------------------------------------------------------------


def test_start_activity_links_resources_and_goals(db_path: Path) -> None:
    goal_id = _seed_goal(db_path)

    activity = start_activity(
        activity_kind="reading",
        title="阅读第 3 章",
        timezone="Asia/Shanghai",
        resources=[{"kind": "document", "id": "doc-1", "revision": "rev-a"}],
        goal_ids=[goal_id],
        db_path=db_path,
    )

    assert activity["activityKind"] == "reading"
    assert activity["status"] == "active"
    assert activity["endedAt"] is None
    assert activity["resources"] == [{"kind": "document", "id": "doc-1", "revision": "rev-a"}]
    assert activity["goalIds"] == [goal_id]
    assert get_activity(activity["id"], db_path=db_path) == activity


def test_unknown_goal_is_rejected_without_creating_the_activity(db_path: Path) -> None:
    with pytest.raises(ActivityError) as raised:
        start_activity(activity_kind="practice", goal_ids=["missing-goal"], db_path=db_path)

    assert (raised.value.code, raised.value.status) == ("RESOURCE_NOT_FOUND", 404)
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM learning_activities").fetchone()[0] == 0


def test_invalid_activity_kind_is_rejected(db_path: Path) -> None:
    with pytest.raises(ActivityError) as raised:
        start_activity(activity_kind="browsing", db_path=db_path)

    assert (raised.value.code, raised.value.status) == ("INVALID_ACTIVITY_KIND", 422)


def test_complete_activity_is_a_single_transition(db_path: Path) -> None:
    activity = start_activity(activity_kind="practice", db_path=db_path)

    closed = complete_activity(activity["id"], db_path=db_path)
    assert closed["status"] == "completed"
    assert closed["endedAt"] is not None

    with pytest.raises(ActivityError) as raised:
        complete_activity(activity["id"], db_path=db_path)
    assert (raised.value.code, raised.value.status) == ("REVISION_CONFLICT", 409)

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM learning_activities WHERE id = ?", (activity["id"],))


# ---------------------------------------------------------------------------
# Teaching Activity lifecycle (one Adaptive teaching run)
# ---------------------------------------------------------------------------


def test_teaching_activity_identity_is_deterministic_for_one_run() -> None:
    assert teaching_activity_id("run-1") == "activity-teaching-run-1"
    assert teaching_activity_id("run-1") == teaching_activity_id("run-1")
    assert teaching_activity_id("run-2") != teaching_activity_id("run-1")

    with pytest.raises(ActivityError) as raised:
        teaching_activity_id("   ")

    assert raised.value.code == "INVALID_RUN_REF"


def test_ensure_teaching_activity_links_resources_and_goals_once(db_path: Path) -> None:
    goal_id = _seed_goal(db_path)
    resources = [{"kind": "document", "id": "doc-1", "revision": "rev-1"}]

    first = ensure_teaching_activity(
        run_id="run-1",
        title="读懂 DNS",
        resources=resources,
        goal_ids=[goal_id],
        db_path=db_path,
    )
    replay = ensure_teaching_activity(
        run_id="run-1",
        title="读懂 DNS",
        resources=resources,
        goal_ids=[goal_id],
        db_path=db_path,
    )

    assert first["id"] == "activity-teaching-run-1"
    assert first["activityKind"] == "teaching"
    assert first["status"] == "active"
    assert first["endedAt"] is None
    assert first["resources"] == [
        {"kind": "document", "id": "doc-1", "revision": "rev-1"}
    ]
    assert first["goalIds"] == [goal_id]
    assert replay == first
    with closing(database.get_connection(db_path)) as conn:
        counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("learning_activities", "activity_resources", "activity_goals")
        }
    assert counts == {
        "learning_activities": 1,
        "activity_resources": 1,
        "activity_goals": 1,
    }
    with closing(database.get_connection(db_path)) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM learning_observations").fetchone()[0]
            == 0
        )


def test_ensure_teaching_activity_refuses_illegal_refs_atomically(
    db_path: Path,
) -> None:
    with pytest.raises(ActivityError) as raised:
        ensure_teaching_activity(
            run_id="run-1",
            resources=[{"kind": "document", "id": "doc-1"}],
            goal_ids=["missing-goal"],
            db_path=db_path,
        )

    assert (raised.value.code, raised.value.status) == ("RESOURCE_NOT_FOUND", 404)
    with closing(database.get_connection(db_path)) as conn:
        rows = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("learning_activities", "activity_resources")
        }
    assert rows == {"learning_activities": 0, "activity_resources": 0}


def test_abandon_teaching_activity_uses_the_existing_abandoned_state(
    db_path: Path,
) -> None:
    ensure_teaching_activity(run_id="run-1", db_path=db_path)

    abandoned = abandon_teaching_activity(run_id="run-1", db_path=db_path)

    assert abandoned is not None
    assert abandoned["status"] == "abandoned"
    assert abandoned["endedAt"] is not None
    assert abandon_teaching_activity(run_id="run-1", db_path=db_path) == abandoned
    assert abandon_teaching_activity(run_id="run-missing", db_path=db_path) is None


def test_teaching_activity_ledger_reuses_and_abandons_one_run(db_path: Path) -> None:
    ledger = TeachingActivityLedger(db_path)

    created = ledger.ensure(run_id="run-7")

    assert ledger.ensure(run_id="run-7") == created
    assert created["activityKind"] == "teaching"
    assert ledger.abandon(run_id="run-7")["status"] == "abandoned"


# ---------------------------------------------------------------------------
# Observations
# ---------------------------------------------------------------------------


def test_observation_requires_an_existing_activity(db_path: Path) -> None:
    with pytest.raises(ActivityError) as raised:
        record_observation(
            activity_id="activity-missing",
            resource={"kind": "document", "id": "doc-1"},
            source_type="app_observed",
            method="manual_answer",
            dedupe_key="key-1",
            db_path=db_path,
        )

    assert (raised.value.code, raised.value.status) == ("RESOURCE_NOT_FOUND", 404)


def test_degraded_activity_still_records_observation(db_path: Path) -> None:
    activity = start_activity(
        activity_kind="teaching",
        title="降级后的图示讲解",
        resources=[{"kind": "lesson", "id": "art_degraded_1", "revision": "1"}],
        db_path=db_path,
    )

    write = record_observation(
        activity_id=activity["id"],
        resource={"kind": "lesson", "id": "art_degraded_1", "revision": "1"},
        source_type="user_report",
        method="manual_note",
        dedupe_key="degraded-reading-1",
        body="我读完了文字替代内容",
        details={
            "degraded": True,
            "reason": "scene:relation:plot",
            "textAlternative": "区间每次折半。",
        },
        db_path=db_path,
    )

    assert write.status == "applied"
    assert write.observation["details"] == {
        "degraded": True,
        "reason": "scene:relation:plot",
        "textAlternative": "区间每次折半。",
    }
    assert write.observation["capabilityConclusion"] is None
    listed = list_observations(activity["id"], db_path=db_path)["observations"]
    assert [row["id"] for row in listed] == [write.observation["id"]]
    assert _observation_count(db_path) == 1


def test_invalid_source_type_and_method_are_rejected(db_path: Path) -> None:
    activity = start_activity(activity_kind="practice", db_path=db_path)

    with pytest.raises(ActivityError) as source_error:
        record_observation(
            activity_id=activity["id"],
            resource={"kind": "document", "id": "doc-1"},
            source_type="telepathy",
            method="manual_answer",
            dedupe_key="key-1",
            db_path=db_path,
        )
    assert source_error.value.code == "INVALID_SOURCE_TYPE"

    with pytest.raises(ActivityError) as method_error:
        record_observation(
            activity_id=activity["id"],
            resource={"kind": "document", "id": "doc-1"},
            source_type="app_observed",
            method="   ",
            dedupe_key="key-2",
            db_path=db_path,
        )
    assert method_error.value.code == "INVALID_OBSERVATION_METHOD"
    assert _observation_count(db_path) == 0


def test_all_four_source_types_are_accepted(db_path: Path) -> None:
    activity = start_activity(activity_kind="practice", db_path=db_path)

    for index, source_type in enumerate(
        ("user_report", "app_observed", "imported_artifact", "model_inference")
    ):
        write = record_observation(
            activity_id=activity["id"],
            resource={"kind": "document", "id": "doc-1"},
            source_type=source_type,
            method="manual_answer",
            dedupe_key=f"key-{index}",
            db_path=db_path,
        )
        assert write.status == "applied"
        assert write.observation["sourceType"] == source_type


def test_replay_returns_the_original_and_a_changed_payload_conflicts(db_path: Path) -> None:
    activity = start_activity(activity_kind="practice", db_path=db_path)
    request = dict(
        activity_id=activity["id"],
        resource={"kind": "document", "id": "doc-1"},
        source_type="app_observed",
        method="manual_answer",
        dedupe_key="submit-1",
        body="我的回答",
        hint_used=True,
        db_path=db_path,
    )

    first = record_observation(**request)
    replay = record_observation(**request)

    assert first.status == "applied"
    assert replay.status == "already_applied"
    assert replay.observation["id"] == first.observation["id"]
    assert _observation_count(db_path) == 1

    with pytest.raises(ActivityError) as raised:
        record_observation(**{**request, "body": "另一份回答"})
    assert (raised.value.code, raised.value.status) == ("IDEMPOTENCY_CONFLICT", 409)
    assert _observation_count(db_path) == 1


def test_observation_records_are_facts_not_capability_claims(db_path: Path) -> None:
    activity = start_activity(activity_kind="practice", db_path=db_path)

    write = record_observation(
        activity_id=activity["id"],
        resource={"kind": "document", "id": "doc-1"},
        source_type="app_observed",
        method="manual_answer",
        dedupe_key="key-1",
        body="答对了",
        details={"scorer": "manual"},
        db_path=db_path,
    )

    assert write.observation["capabilityConclusion"] is None
    with closing(database.get_connection(db_path)) as conn:
        for table in ("weakness_items", "review_tasks", "answer_attempts", "attempt_self_assessments"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_supersedes_appends_a_correction_and_never_updates_the_original(db_path: Path) -> None:
    activity = start_activity(activity_kind="practice", db_path=db_path)
    original = record_observation(
        activity_id=activity["id"],
        resource={"kind": "document", "id": "doc-1"},
        source_type="user_report",
        method="self_report",
        dedupe_key="key-1",
        body="大概 60%",
        db_path=db_path,
    ).observation
    with closing(database.get_connection(db_path)) as conn:
        before = dict(
            conn.execute(
                "SELECT * FROM learning_observations WHERE id = ?", (original["id"],)
            ).fetchone()
        )

    corrected = record_observation(
        activity_id=activity["id"],
        resource={"kind": "document", "id": "doc-1"},
        source_type="user_report",
        method="self_report",
        dedupe_key="key-2",
        body="实际 65%",
        supersedes_id=original["id"],
        db_path=db_path,
    )

    assert corrected.status == "applied"
    assert corrected.observation["supersedesId"] == original["id"]
    with closing(database.get_connection(db_path)) as conn:
        after = dict(
            conn.execute(
                "SELECT * FROM learning_observations WHERE id = ?", (original["id"],)
            ).fetchone()
        )
    assert after == before, "the superseded row must stay byte-for-byte unchanged"
    listed = list_observations(activity["id"], db_path=db_path)["observations"]
    assert {row["id"] for row in listed} == {original["id"], corrected.observation["id"]}


def test_superseding_an_already_superseded_observation_conflicts(db_path: Path) -> None:
    activity = start_activity(activity_kind="practice", db_path=db_path)
    first = record_observation(
        activity_id=activity["id"],
        resource={"kind": "document", "id": "doc-1"},
        source_type="user_report",
        method="self_report",
        dedupe_key="key-1",
        db_path=db_path,
    ).observation
    record_observation(
        activity_id=activity["id"],
        resource={"kind": "document", "id": "doc-1"},
        source_type="user_report",
        method="self_report",
        dedupe_key="key-2",
        supersedes_id=first["id"],
        db_path=db_path,
    )

    with pytest.raises(ActivityError) as raised:
        record_observation(
            activity_id=activity["id"],
            resource={"kind": "document", "id": "doc-1"},
            source_type="user_report",
            method="self_report",
            dedupe_key="key-3",
            supersedes_id=first["id"],
            db_path=db_path,
        )

    assert (raised.value.code, raised.value.status) == ("REVISION_CONFLICT", 409)


def test_superseding_an_unknown_observation_is_rejected(db_path: Path) -> None:
    activity = start_activity(activity_kind="practice", db_path=db_path)

    with pytest.raises(ActivityError) as raised:
        record_observation(
            activity_id=activity["id"],
            resource={"kind": "document", "id": "doc-1"},
            source_type="user_report",
            method="self_report",
            dedupe_key="key-1",
            supersedes_id="observation-missing",
            db_path=db_path,
        )

    assert (raised.value.code, raised.value.status) == ("RESOURCE_NOT_FOUND", 404)


def test_observation_rows_reject_update_and_delete(db_path: Path) -> None:
    activity = start_activity(activity_kind="practice", db_path=db_path)
    observation = record_observation(
        activity_id=activity["id"],
        resource={"kind": "document", "id": "doc-1"},
        source_type="app_observed",
        method="manual_answer",
        dedupe_key="key-1",
        db_path=db_path,
    ).observation

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(
                "UPDATE learning_observations SET body = 'rewritten' WHERE id = ?",
                (observation["id"],),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM learning_observations WHERE id = ?", (observation["id"],))


def test_observation_requires_the_activity_to_be_linked_to_the_resource(db_path: Path) -> None:
    """The composite foreign key makes an unlinked resource impossible."""
    activity = start_activity(activity_kind="practice", db_path=db_path)

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO learning_observations (
                  id, activity_id, resource_kind, resource_id, source_type, method,
                  hint_used, occurred_at, body, details_json, dedupe_key,
                  request_fingerprint, created_at
                ) VALUES ('obs-x', ?, 'document', 'doc-9', 'app_observed', 'm',
                          0, 't', '', '{}', 'k', ?, 't');
                """,
                (activity["id"], "0" * 64),
            )


def test_concurrent_identical_writes_create_exactly_one_observation(db_path: Path) -> None:
    """BEGIN IMMEDIATE plus the dedupe unique index must survive a retry storm."""
    from concurrent.futures import ThreadPoolExecutor

    activity = start_activity(activity_kind="practice", db_path=db_path)

    def submit() -> str:
        return record_observation(
            activity_id=activity["id"],
            resource={"kind": "document", "id": "doc-1"},
            source_type="app_observed",
            method="manual_answer",
            dedupe_key="race-1",
            body="同一份回答",
            db_path=db_path,
        ).observation["id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = {future.result() for future in [pool.submit(submit) for _ in range(4)]}

    assert len(ids) == 1
    assert _observation_count(db_path) == 1


# ---------------------------------------------------------------------------
# expectedRevision
# ---------------------------------------------------------------------------


def test_expected_revision_matches_the_server_revision(db_path: Path) -> None:
    revision = _seed_document(db_path)
    activity = start_activity(activity_kind="reading", db_path=db_path)

    write = record_observation(
        activity_id=activity["id"],
        resource={"kind": "document", "id": "doc-1"},
        source_type="app_observed",
        method="manual_answer",
        dedupe_key="key-1",
        expected_revision=revision,
        observed_revision=revision,
        db_path=db_path,
    )

    assert write.status == "applied"
    assert write.observation["observedRevision"] == revision


def test_expected_revision_mismatch_conflicts_before_writing(db_path: Path) -> None:
    _seed_document(db_path)
    activity = start_activity(activity_kind="reading", db_path=db_path)

    with pytest.raises(ActivityError) as raised:
        record_observation(
            activity_id=activity["id"],
            resource={"kind": "document", "id": "doc-1"},
            source_type="app_observed",
            method="manual_answer",
            dedupe_key="key-1",
            expected_revision="revision_superseded",
            db_path=db_path,
        )

    assert (raised.value.code, raised.value.status) == ("REVISION_CONFLICT", 409)
    assert _observation_count(db_path) == 0


def test_expected_revision_for_a_reading_uses_the_unit_revision(db_path: Path) -> None:
    revision = _seed_unit(db_path)
    activity = start_activity(activity_kind="reading", db_path=db_path)

    write = record_observation(
        activity_id=activity["id"],
        resource={"kind": "reading", "id": "lu-1"},
        source_type="app_observed",
        method="manual_answer",
        dedupe_key="key-1",
        expected_revision=revision,
        db_path=db_path,
    )

    assert write.status == "applied"
    assert write.observation["resourceRef"] == {"kind": "reading", "id": "lu-1", "revision": None}


def test_expected_revision_on_an_unverifiable_source_is_refused(db_path: Path) -> None:
    activity = start_activity(activity_kind="practice", db_path=db_path)

    with pytest.raises(ActivityError) as raised:
        record_observation(
            activity_id=activity["id"],
            resource={"kind": "note", "id": "note-1"},
            source_type="app_observed",
            method="manual_answer",
            dedupe_key="key-1",
            expected_revision="3",
            db_path=db_path,
        )

    assert (raised.value.code, raised.value.status) == ("SOURCE_UNAVAILABLE", 409)


def test_expected_revision_on_a_missing_resource_is_not_found(db_path: Path) -> None:
    activity = start_activity(activity_kind="practice", db_path=db_path)

    with pytest.raises(ActivityError) as raised:
        record_observation(
            activity_id=activity["id"],
            resource={"kind": "document", "id": "doc-missing"},
            source_type="app_observed",
            method="manual_answer",
            dedupe_key="key-1",
            expected_revision="revision_1",
            db_path=db_path,
        )

    assert (raised.value.code, raised.value.status) == ("RESOURCE_NOT_FOUND", 404)


# ---------------------------------------------------------------------------
# External learning records
# ---------------------------------------------------------------------------


def test_external_record_keeps_raw_words_and_replays(db_path: Path) -> None:
    request = dict(
        raw_text="今天两套听力，各对 65% 左右",
        parsed={"listening_sets": 2, "accuracy_percent": 65},
        occurred_on="2026-11-05",
        timezone="Asia/Shanghai",
        dedupe_key="external-1",
        db_path=db_path,
    )

    first = record_external_learning(**request)
    replay = record_external_learning(**request)

    assert first.status == "applied"
    assert first.record["rawText"] == request["raw_text"]
    assert first.record["parsed"] == request["parsed"]
    assert first.record["sourceType"] == "user_report"
    assert first.record["verification"] == "not_verified"
    assert first.activity["activityKind"] == "external"
    assert replay.status == "already_applied"
    assert replay.record["id"] == first.record["id"]

    with pytest.raises(ActivityError) as raised:
        record_external_learning(**{**request, "parsed": {"accuracy_percent": 70}})
    assert (raised.value.code, raised.value.status) == ("IDEMPOTENCY_CONFLICT", 409)

    # A user report never changes learner state on its own.
    with closing(database.get_connection(db_path)) as conn:
        for table in ("weakness_items", "review_tasks", "learning_observations"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_external_record_rejects_a_non_calendar_date(db_path: Path) -> None:
    with pytest.raises(ActivityError) as raised:
        record_external_learning(
            raw_text="听着练了半小时",
            occurred_on="2026-02-30",
            dedupe_key="external-1",
            db_path=db_path,
        )

    assert (raised.value.code, raised.value.status) == ("INVALID_EXTERNAL_RECORD", 422)
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM learning_activities").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# Legacy adapter
# ---------------------------------------------------------------------------


def test_legacy_refs_point_at_attempts_without_copying_them(db_path: Path) -> None:
    attempt_id = _seed_attempt(db_path)
    before = db_path.read_bytes()

    result = list_legacy_observation_refs("doc-1", db_path=db_path)

    assert result["copied"] is False
    assert len(result["refs"]) == 1
    ref = result["refs"][0]
    assert ref["observationRef"]["kind"] == "legacy_attempt"
    assert ref["observationRef"]["attemptId"] == attempt_id
    assert ref["observationRef"]["learningUnitId"] == "lu-1"
    assert ref["sourceType"] == "app_observed"
    assert ref["systemEvaluation"]["result"] == "wrong"
    assert _observation_count(db_path) == 0
    assert db_path.read_bytes() == before, "the adapter is read-only"


def test_legacy_refs_for_an_unknown_document_are_not_found(db_path: Path) -> None:
    with pytest.raises(ActivityError) as raised:
        list_legacy_observation_refs("doc-missing", db_path=db_path)

    assert (raised.value.code, raised.value.status) == ("RESOURCE_NOT_FOUND", 404)


def test_activity_service_exposes_the_default_database_path() -> None:
    """The API layer may not import app.storage (G10); it asks the service."""
    assert activity_service.default_db_path() == database.get_default_database_path()
