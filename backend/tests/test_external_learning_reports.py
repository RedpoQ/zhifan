"""Deterministic external-learning parsing and manual recording (W5-06).

The parser is pure, so most of this file is ordinary table-driven testing. The
write tests use a real SQLite database because the point is that W1's single
write path stores the original words and the `user_report` label, and that a
retry cannot produce a second fact.
"""
from __future__ import annotations

from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from app.services import activity_service
from app.services.external_learning_service import (
    PARSER_VERSION,
    parse_external_learning_report,
    record_external_learning_report,
)
from app.storage import database


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


# ---------------------------------------------------------------------------
# Parsing: only what the words say
# ---------------------------------------------------------------------------


def test_percentage_report_keeps_sets_and_percentage_without_claiming_mastery() -> None:
    parsed = parse_external_learning_report("两套听力各约 65%")

    assert parsed["parserVersion"] == PARSER_VERSION
    assert parsed["quantities"] == [{"value": 2, "unit": "套", "span": "两套"}]
    assert parsed["accuracyPercent"] == 65
    assert parsed["reportedPercentages"] == [65.0]
    assert parsed["topics"] == ["听力"]
    assert parsed["durationMinutes"] is None
    assert parsed["occurredOn"] is None
    # The report stays a report.
    assert parsed["sourceType"] == "user_report"
    assert parsed["verification"] == "not_verified"
    assert parsed["capabilityClaim"] is None


def test_relative_date_uses_the_supplied_reference_and_says_so() -> None:
    parsed = parse_external_learning_report(
        "昨天练了30分钟听力", reference_date=date(2026, 11, 5)
    )

    assert parsed["occurredOn"] == "2026-11-04"
    assert parsed["occurredOnSource"] == "relative_date"
    assert any("relative_date_resolved" in item for item in parsed["assumptions"])
    assert parsed["durationMinutes"] == 30
    assert parsed["topics"] == ["听力"]


def test_relative_date_without_a_reference_stays_unknown() -> None:
    parsed = parse_external_learning_report("昨天练了听力")

    assert parsed["occurredOn"] is None
    assert "relative_date_without_reference" in parsed["ambiguities"]


@pytest.mark.parametrize(
    ("text", "expected_minutes"),
    [
        ("1小时30分钟 阅读", 90),
        ("半小时口语", 30),
        ("两小时写作", 120),
        ("40分钟 听力", 40),
    ],
)
def test_durations(text: str, expected_minutes: int) -> None:
    assert parse_external_learning_report(text)["durationMinutes"] == expected_minutes


def test_multiple_durations_are_summed_and_flagged() -> None:
    parsed = parse_external_learning_report("上午30分钟，下午20分钟 听力")

    assert parsed["durationMinutes"] == 50
    assert len(parsed["durationParts"]) == 2
    assert "durations_summed" in parsed["assumptions"]


def test_absolute_dates_are_local_calendar_dates() -> None:
    iso = parse_external_learning_report("2026-11-05 阅读 30分钟")
    chinese = parse_external_learning_report(
        "11月3日 听力", reference_date=date(2026, 11, 5)
    )

    assert iso["occurredOn"] == "2026-11-05"
    assert iso["occurredOnSource"] == "explicit_date"
    assert chinese["occurredOn"] == "2026-11-03"
    assert "calendar_date_year_from_reference" in chinese["assumptions"]


def test_invalid_and_conflicting_dates_are_not_guessed() -> None:
    invalid = parse_external_learning_report("2026-02-30 练了30分钟")
    conflicting = parse_external_learning_report("2026-11-05 和 2026-11-06 各练30分钟")

    assert invalid["occurredOn"] is None
    assert "invalid_iso_date" in invalid["ambiguities"]
    assert conflicting["occurredOn"] is None
    assert "multiple_dates_reported" in conflicting["ambiguities"]


def test_multiple_percentages_do_not_become_one_number() -> None:
    parsed = parse_external_learning_report("听力65%，阅读72%")

    assert parsed["accuracyPercent"] is None
    assert parsed["reportedPercentages"] == [65.0, 72.0]
    assert "multiple_percentages_reported" in parsed["ambiguities"]


def test_unknown_time_stays_null_instead_of_zero() -> None:
    parsed = parse_external_learning_report("练了会儿听力")

    assert parsed["durationMinutes"] is None
    assert parsed["durationParts"] == []


def test_unparsed_words_are_kept_readable() -> None:
    parsed = parse_external_learning_report("夏目漱石那篇阅读做了40分钟")

    assert parsed["durationMinutes"] == 40
    assert parsed["topics"] == ["阅读"]
    assert parsed["unparsedText"] == "夏目漱石那篇阅读"


def test_an_empty_report_is_refused() -> None:
    with pytest.raises(activity_service.ActivityError) as error:
        parse_external_learning_report("   ")

    assert error.value.code == "INVALID_EXTERNAL_RECORD"


# ---------------------------------------------------------------------------
# Writing: exactly one row through W1's activity service
# ---------------------------------------------------------------------------


def test_recording_keeps_the_original_words_and_the_user_report_label(db_path: Path) -> None:
    raw = "昨天两套听力各约 65%，练了30分钟"
    write = record_external_learning_report(
        raw_text=raw,
        dedupe_key="report-1",
        db_path=db_path,
        reported_at="2026-11-05T20:00:00+00:00",
    )

    assert write.status == "applied"
    record = write.record
    assert record["rawText"] == raw
    assert record["sourceType"] == "user_report"
    assert record["verification"] == "not_verified"
    assert record["occurredOn"] == "2026-11-04"
    assert write.activity["activityKind"] == "external"
    assert write.parse["accuracyPercent"] == 65

    with closing(database.get_connection(db_path)) as conn:
        stored = conn.execute(
            "SELECT raw_text, parsed_json, occurred_on FROM external_learning_records"
        ).fetchone()
        assert stored["raw_text"] == raw
        assert '"accuracyPercent": 65' in stored["parsed_json"]
        assert '"parserVersion"' in stored["parsed_json"]
        # A self report is not evidence, an observation or a sealed contract.
        assert conn.execute("SELECT COUNT(*) FROM learning_observations").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM objective_versions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM goal_versions").fetchone()[0] == 0


def test_a_retried_report_is_recorded_once(db_path: Path) -> None:
    first = record_external_learning_report(
        raw_text="两套听力各约 65%", dedupe_key="report-1", db_path=db_path
    )
    replay = record_external_learning_report(
        raw_text="两套听力各约 65%", dedupe_key="report-1", db_path=db_path
    )

    assert first.status == "applied"
    assert replay.status == "already_applied"
    assert replay.record["id"] == first.record["id"]
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM external_learning_records").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM learning_activities").fetchone()[0] == 1


def test_recording_into_an_existing_activity_keeps_its_goal_link(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("INSERT INTO goals (id, created_at) VALUES ('goal-1', 't')")
        conn.commit()
    activity = activity_service.start_activity(
        activity_kind="external", db_path=db_path, goal_ids=["goal-1"]
    )

    write = record_external_learning_report(
        raw_text="昨晚听力 20分钟",
        dedupe_key="report-2",
        db_path=db_path,
        activity_id=activity["id"],
        reported_at="2026-11-06T08:00:00+00:00",
    )

    assert write.record["activityId"] == activity["id"]
    assert write.record["occurredOn"] == "2026-11-05"
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM activity_goals WHERE activity_id = ? AND goal_id = 'goal-1'",
            (activity["id"],),
        ).fetchone()[0] == 1


def test_manual_fields_override_the_parsed_ones(db_path: Path) -> None:
    write = record_external_learning_report(
        raw_text="练了会儿听力",
        dedupe_key="report-3",
        db_path=db_path,
        duration_minutes=45,
        topics=["听力", "跟读"],
    )

    stored_parse = write.parse
    assert stored_parse["durationMinutes"] is None  # the parser really found nothing
    with closing(database.get_connection(db_path)) as conn:
        import json

        parsed = json.loads(
            conn.execute("SELECT parsed_json FROM external_learning_records").fetchone()[0]
        )
    assert parsed["durationMinutes"] == 45
    assert parsed["topics"] == ["听力", "跟读"]
    assert parsed["manualFields"] == {"durationMinutes": 45, "topics": ["听力", "跟读"]}


def test_manual_duration_must_be_positive(db_path: Path) -> None:
    with pytest.raises(activity_service.ActivityError) as error:
        record_external_learning_report(
            raw_text="听力", dedupe_key="report-4", db_path=db_path, duration_minutes=0
        )

    assert error.value.code == "INVALID_EXTERNAL_RECORD"


def test_explicit_report_date_wins_over_the_parsed_relative_word(db_path: Path) -> None:
    write = record_external_learning_report(
        raw_text="昨天听力 30分钟",
        dedupe_key="report-5",
        db_path=db_path,
        occurred_on="2026-01-02",
    )

    assert write.record["occurredOn"] == "2026-01-02"
