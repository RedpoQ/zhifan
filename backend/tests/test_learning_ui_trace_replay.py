"""Learning UI trace replay: synthetic fixtures through real owners.

These cases prove the eight Learning UI trace scenarios replay through the real
selection, contract, renderer, controlled HTML, artifact revision and
activity/observation owners on isolated SQLite files. Fixtures are synthetic
replay data, never model quality or learner-effect evaluation results.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import activity_service, artifact_service
from app.storage import init_database
from tests.support.learning_ui_trace_replay import (
    FIXTURE_DIR,
    SCENARIOS,
    LearningUITraceFixtureError,
    fixture_paths,
    load_fixture,
    replay_learning_ui_trace,
    validate_fixture_metadata,
)

FIXTURES = fixture_paths()
FIXTURE_IDS = [path.stem for path in FIXTURES]


@pytest.mark.parametrize("fixture_path", FIXTURES, ids=FIXTURE_IDS)
def test_fixture_replays_through_real_owners_and_matches_declared_expectations(
    fixture_path: Path, tmp_path: Path
) -> None:
    fixture = load_fixture(fixture_path)
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)

    result = replay_learning_ui_trace(fixture, db_path=db_path)

    assert result["synthetic"] is True
    assert result["notEvaluation"] is True
    assert "合成回放数据" in result["provenance"]
    assert "不是评测结果" in result["provenance"]
    for key, expected in fixture["expect"].items():
        assert key in result, f"{fixture['id']} missing result field: {key}"
        assert result[key] == expected, f"{fixture['id']}.{key}"

    context = fixture["context"]
    selection = result["selectionDocument"]
    assert result["workspaceRevision"] == context["workspaceRevision"]
    assert result["projectionStamp"] == selection["projection"]["stamp"]
    assert selection["objective"]["objectiveVersionId"] == context["objectiveId"]
    assert selection["activity"]["activityId"] == context["activityId"]
    assert context["source"]["contentRevisionId"] in result["sourceRevisionIds"]
    assert result["contractObjectiveId"] == context["objectiveId"]
    assert result["contractActivityId"] == context["activityId"]
    assert result["activityEffect"] == "none"
    assert selection["activityEffect"] == "none"
    assert selection["masteryClaim"] == "none"
    assert selection["readOnly"] is True
    assert selection["renderer"] == result["selectionRenderer"]
    assert selection["selectedCapability"] == result["selectedCapability"]
    assert selection["fallbackUsed"] == result["selectionFallbackUsed"]

    provenance = result["artifactProvenance"]
    assert any(
        entry["kind"] == "study_thread" and entry["id"]
        for entry in provenance
    )
    assert any(
        entry["kind"] == "learning_unit"
        and entry["contentRevisionId"] == context["source"]["contentRevisionId"]
        and entry["documentId"] == context["source"]["documentId"]
        for entry in provenance
    )

    artifact = artifact_service.get_artifact(
        fixture["artifact"]["artifactId"], db_path=db_path
    )
    assert artifact["revision"] == result["artifactRevision"]
    assert artifact["kind"] == result["artifactKind"]
    assert len(artifact["sources"]) == len(provenance)
    assert artifact["sources"][1]["contentRevisionId"] == context["source"][
        "contentRevisionId"
    ]

    renderer_trace = result["rendererTrace"]
    assert renderer_trace["activityId"] == context["activityId"]
    assert renderer_trace["artifactId"] == fixture["artifact"]["artifactId"]
    assert renderer_trace["contractRevision"] == result["artifactRevision"]
    assert renderer_trace["renderer"] == result["renderer"]
    assert renderer_trace["mount"] == result["rendererMount"]
    assert renderer_trace["capabilityId"] == result["rendererCapabilityId"]
    assert result["rendererDocument"]["activityEffect"] == "none"
    assert (
        result["rendererDocument"]["fallback"] is None
        if result["rendererFallbackReason"] is None
        else result["rendererDocument"]["fallback"]["reason"]
        == result["rendererFallbackReason"]
    )
    if result["rendererFallbackReason"] is not None:
        assert result["rendererFallbackReason"] in renderer_trace["reasonCodes"]

    if result["observationCount"] == 0:
        assert result["observationStatus"] == "none"
        assert result["observationRows"] == []
    else:
        rows = result["observationRows"]
        assert len(rows) == result["observationCount"]
        for row in rows:
            assert row["sourceType"] == "app_observed"
            assert row["method"] == "openui_submission"
            assert row["observedRevision"] == "1"
            assert row["capabilityConclusion"] is None
            assert row["activityId"] == result["submissionActivityId"]
            assert row["resourceRef"]["kind"] == "openui"
            assert row["resourceRef"]["id"] == fixture["artifact"]["artifactId"]
        activity = activity_service.get_activity(
            result["submissionActivityId"], db_path=db_path
        )
        assert activity["status"] == "active"
        owner_rows = activity_service.list_observations(
            result["submissionActivityId"], db_path=db_path
        )["observations"]
        assert len(owner_rows) == len(rows)


def test_fixture_inventory_covers_all_eight_scenarios_without_shrinking() -> None:
    assert len(FIXTURES) == len(SCENARIOS) == 8
    scenarios = [load_fixture(path)["scenario"] for path in FIXTURES]
    assert sorted(scenarios) == sorted(SCENARIOS)
    assert (FIXTURE_DIR / "README.md").is_file()
    for path in FIXTURES:
        text = path.read_text(encoding="utf-8")
        document = json.loads(text)
        validate_fixture_metadata(document)
        assert document["synthetic"] is True
        assert document["notEvaluation"] is True
        assert "合成回放数据" in document["provenance"]
        assert "不是评测结果" in document["provenance"]


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"schema": "visualization_trace_v1"}, "schema must be"),
        ({"synthetic": False}, "synthetic must be true"),
        ({"notEvaluation": False}, "notEvaluation must be true"),
        ({"provenance": "desensitized model trace"}, "provenance must mark"),
        ({"scenario": "unknown_scenario"}, "unknown scenario"),
    ],
)
def test_non_synthetic_or_unknown_fixtures_are_rejected(
    overrides: dict[str, object], message: str
) -> None:
    base = load_fixture(FIXTURES[0])
    with pytest.raises(LearningUITraceFixtureError, match=message):
        validate_fixture_metadata({**base, **overrides})


def test_openui_param_activity_stays_local_and_never_writes_an_observation(
    tmp_path: Path,
) -> None:
    fixture = load_fixture(FIXTURE_DIR / "openui_param_activity.json")
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    result = replay_learning_ui_trace(fixture, db_path=db_path)
    assert result["conditionOutcome"] == {
        "hidden": [],
        "disabled": ["answer-q1"],
        "undetermined": [],
    }
    assert result["eventCodes"] == ["local"]
    assert result["observationCount"] == 0
    assert result["contractDocument"]["revision"]["revision"] == 1
    assert result["contractDocument"]["activity"]["objectiveId"] == fixture["context"][
        "objectiveId"
    ]


def test_html_circuit_survives_validation_and_keeps_contract_blocks(
    tmp_path: Path,
) -> None:
    fixture = load_fixture(FIXTURE_DIR / "html_circuit_activity.json")
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    result = replay_learning_ui_trace(fixture, db_path=db_path)
    document = result["circuitDocument"]
    assert result["circuitStatus"] == "valid"
    assert result["circuitCapabilityId"] == "explainer.circuit_network"
    assert result["circuitHtmlPreserved"] is True
    assert document["activity"] == {
        "activityId": fixture["context"]["activityId"],
        "activityKind": fixture["context"]["activityKind"],
        "objectiveId": fixture["context"]["objectiveId"],
    }
    assert document["revision"] == {
        "artifactId": fixture["artifact"]["artifactId"],
        "revision": 1,
    }
    assert document["learnerAction"]["submissionOwner"] == "app.services.artifact_service"
    assert document["fallback"]["textCapabilityId"] == "text.markdown"
    assert result["observationCount"] == 0


def test_renderer_fallback_records_why_it_degraded_without_writing_a_fact(
    tmp_path: Path,
) -> None:
    fixture = load_fixture(FIXTURE_DIR / "renderer_fallback.json")
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    result = replay_learning_ui_trace(fixture, db_path=db_path)
    assert result["renderer"] == "text"
    assert result["rendererCapabilityId"] == "text.markdown"
    assert result["rendererFallbackReason"] == "renderer-failed"
    assert result["rendererFallbackUsed"] is True
    steps = result["rendererSteps"]
    assert steps[0]["status"] == "skipped"
    assert steps[0]["reason"] == "renderer-failed"
    assert any(step["status"] == "selected" for step in steps)
    assert result["rendererDocument"]["activityEffect"] == "none"
    assert result["observationCount"] == 0


def test_revision_mismatch_refuses_stale_write_and_restores_read_only(
    tmp_path: Path,
) -> None:
    fixture = load_fixture(FIXTURE_DIR / "revision_mismatch.json")
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    result = replay_learning_ui_trace(fixture, db_path=db_path)
    assert result["artifactRevision"] == 2
    assert result["contractRevision"] == 1
    assert result["failureCode"] == "REVISION_CONFLICT"
    assert result["restoreReason"] == "revision-mismatch"
    assert result["restoreReadOnly"] is True
    assert result["revision1Submissions"] == 1
    assert result["revision2Submissions"] == 0
    assert result["observationCount"] == 1


def test_activity_abandonment_never_becomes_mastery_or_an_observation(
    tmp_path: Path,
) -> None:
    fixture = load_fixture(FIXTURE_DIR / "activity_abandoned.json")
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    result = replay_learning_ui_trace(fixture, db_path=db_path)
    activity = activity_service.get_activity(
        fixture["context"]["activityId"], db_path=db_path
    )
    assert activity["status"] == "abandoned"
    assert activity["endedAt"]
    assert result["activityEffect"] == "none"
    assert result["masteryClaim"] == "none"
    assert result["observationCount"] == 0
    assert "mastered" not in json.dumps(
        result["selectionDocument"], ensure_ascii=False
    )


def test_observation_write_failure_and_recovery_leave_only_successful_rows(
    tmp_path: Path,
) -> None:
    for name in ("observation_write_failure", "recovery_after_failure"):
        fixture = load_fixture(FIXTURE_DIR / f"{name}.json")
        db_path = tmp_path / f"{name}.sqlite3"
        init_database(db_path)
        result = replay_learning_ui_trace(fixture, db_path=db_path)
        assert result["failureCode"] == "IDEMPOTENCY_CONFLICT"
        assert result["submissionActivityStatus"] == "active"
        assert result["observationStatus"] == "applied"
        assert result["observationCount"] == len(result["observationRows"])
        assert len(result["observationBodies"]) == result["observationCount"]
        assert result["observationCount"] == (
            1 if name == "observation_write_failure" else 2
        )
        rows = activity_service.list_observations(
            result["submissionActivityId"], db_path=db_path
        )["observations"]
        assert len(rows) == result["observationCount"]
        assert sorted(row["body"] for row in rows) == sorted(
            result["observationBodies"]
        )
