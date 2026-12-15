"""#289 P3/P4: one review identity, two kinds of target, cross-day review.

Behaviour contract: a card's review target is the exact Objective version it names,
or the LearningUnit it falls back to; the queue, the due read and the write guard
resolve it with that one rule. Old unit cards project the same release fields after
the migration as before it. A material-free Objective gets a card and is reviewed
across UTC days. A multi-source Objective's card carries #286's coverage conclusion
verbatim — including ``unknown`` after a source revision moves — and this module
never upgrades that conclusion to a pass of its own.
"""
from __future__ import annotations

import json
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest

from app.models.answer_submission import submission_fingerprint
from app.services import (
    answer_service,
    evidence_aggregation_service,
    fsrs_card_service,
    release_projection_service,
)
from app.services import instrument_objective_service as instruments, question_service
from app.services.goal_objective_service import (
    GroundingSelection,
    create_objective_version,
    prepare_objective,
)
from app.services.retrieval_contract import APP_CONDITION
from app.storage import database, fsrs_repository
from tests.test_criterion_text_instrument import FROZEN_TEXT, material_free_question
from tests.test_evidence_interpretation import criterion, typed_objective
from tests.test_goal_objective_model import db  # noqa: F401 - shared fixture
from tests.test_goal_objective_model import candidate
from tests.test_m0289_fsrs_card_objective_identity import build_pre_0289_database

DAY_1 = datetime(2026, 3, 1, 9, tzinfo=UTC)
DAY_2 = datetime(2026, 3, 2, 9, tzinfo=UTC)
DAY_3 = datetime(2026, 3, 3, 9, tzinfo=UTC)
SOURCES = (("d1", "r1", "d1-u1", "d1-c1"), ("d2", "r2", "d2-u1", "d2-c1"))


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def answer_at(path: Path, question_id: str, text: str, when: datetime, **kwargs):
    """One ordinary learner submission at an injected instant."""
    submit = partial(
        answer_service.submit_answer_in_connection, timestamp=when.isoformat()
    )
    with pytest.MonkeyPatch.context() as clock:
        clock.setattr(answer_service, "submit_answer_in_connection", submit)
        return answer_service.submit_answer(
            question_id, text, db_path=path, now=when, **kwargs
        )


def card_of(path: Path, card_id: str) -> dict[str, object] | None:
    return fsrs_card_service.get_card(card_id, db_path=path)


def queue_at(path: Path, when: datetime) -> release_projection_service.TodayReviews:
    return release_projection_service.read_today_reviews(db_path=path, now=when)


def multi_source_objective(path: Path) -> dict:
    """A frozen Objective whose bounded material set spans two LearningUnits."""
    with closing(database.get_connection(path)) as conn:
        texts = {
            unit: conn.execute("SELECT content FROM chunks WHERE id = ?", (chunk,)).fetchone()[0]
            for _document, _revision, unit, chunk in SOURCES
        }
    joined = "\n".join(texts[unit] for _document, _revision, unit, _chunk in SOURCES)
    prepared = prepare_objective(
        action_text="回忆并写出", content_text="跨资料综合",
        condition=APP_CONDITION,
        criterion=criterion(joined),
        sources=tuple(
            GroundingSelection(document, revision, unit, (chunk,))
            for document, revision, unit, chunk in SOURCES
        ),
    )
    return create_objective_version(prepared, db_path=path)


def material_bound_objective(path: Path, unit: str = "d1-u1") -> dict:
    return create_objective_version(candidate(unit), db_path=path)


STEMS = (
    "命题：水在标准大气压下的沸点是一百摄氏度。请只输入“正确”或“错误”。",
    "命题：把开口烧杯搬到高原后，低气压会降低水的沸点。请只输入“正确”或“错误”。",
)


def seed_unit_questions(path: Path, unit_id: str, count: int = 2) -> list[str]:
    """Unit-scoped judgment questions in different contexts, as the E2 path needs."""
    question_ids: list[str] = []
    with closing(database.get_connection(path)) as conn, conn:
        for index in range(count):
            question_id = f"{unit_id}-q{index}"
            conn.execute(
                """INSERT INTO questions (id, learning_unit_id, type, interaction_mode,
                     stem, answer, options_json, correct_answers_json, distractors_json,
                     created_at)
                   VALUES (?, ?, 'judgment', 'choice', ?, '正确',
                           '[{"key":"true","text":"正确"},{"key":"false","text":"错误"}]',
                           '["true"]', '[]', 't')""",
                (question_id, unit_id, STEMS[index]),
            )
            question_ids.append(question_id)
    return question_ids


def due_card(path: Path, card_id: str, when: datetime) -> str:
    """Force one card due at ``when`` (test fixture, never production code)."""
    with closing(database.get_connection(path)) as conn, conn:
        conn.execute("UPDATE fsrs_cards SET due_at = ? WHERE id = ?", (when.isoformat(), card_id))
    return when.isoformat()


def objective_card(path: Path, objective_version_id: str, when: datetime) -> str:
    """A rated Objective-identity card, so it has a real FSRS due time."""
    card = fsrs_card_service.create_card(
        objective_version_id=objective_version_id, db_path=path,
        card_id=f"release:objective:{objective_version_id}", now=when,
    )
    fsrs_card_service.record_rating(str(card["id"]), 3, db_path=path, now=when)
    return due_card(path, f"release:objective:{objective_version_id}", when + timedelta(hours=1))


# ---------------------------------------------------------------------------
# 1. the identity rule
# ---------------------------------------------------------------------------


def test_review_target_prefers_the_objective_and_falls_back_to_the_unit():
    both = fsrs_card_service.review_target(
        {"objective_version_id": "ov-1", "learning_unit_id": "u1"}
    )
    assert both.kind == "objective"
    assert both.key == "objective:ov-1"
    assert both.learning_unit_id is None, "the projection names one target, not two"

    unit_only = fsrs_card_service.review_target(
        {"objective_version_id": None, "learning_unit_id": "u1"}
    )
    assert unit_only.kind == "unit"
    assert unit_only.key == "unit:u1"

    with pytest.raises(fsrs_card_service.FsrsCardError, match="neither"):
        fsrs_card_service.review_target(
            {"objective_version_id": None, "learning_unit_id": None}
        )


def test_a_target_matches_only_its_own_questions():
    objective = fsrs_card_service.review_target(
        {"objective_version_id": "ov-1", "learning_unit_id": None}
    )
    assert objective.matches(learning_unit_id=None, objective_version_id="ov-1")
    assert not objective.matches(learning_unit_id="u1", objective_version_id="ov-2")
    assert not objective.matches(learning_unit_id="u1", objective_version_id=None)

    unit = fsrs_card_service.review_target(
        {"objective_version_id": None, "learning_unit_id": "u1"}
    )
    assert unit.matches(learning_unit_id="u1", objective_version_id=None)
    assert not unit.matches(learning_unit_id="u2", objective_version_id="ov-1")


# ---------------------------------------------------------------------------
# 2. old unit cards: same projection across the migration
# ---------------------------------------------------------------------------


def test_old_unit_cards_project_the_same_fields_after_the_migration(tmp_path):
    """Snapshot: the unit journey's judgement is identical before and after 0289."""
    path = tmp_path / "old.sqlite3"
    build_pre_0289_database(path)
    with closing(database.get_connection(path)) as conn, conn:
        conn.execute(
            """INSERT INTO documents (id, title, file_name, file_path, page_count, status,
                 created_at, updated_at, current_content_revision_id)
               VALUES ('doc','资料','a.md','/tmp/a.md',1,'ready','t','t','rev-1')"""
        )
        conn.execute(
            """INSERT INTO chunks (id, document_id, page_start, page_end, content, created_at)
               VALUES ('chunk','doc',1,1,'内容','t')"""
        )
        conn.execute(
            """INSERT INTO learning_units (id, document_id, title, summary, key_points_json,
                 difficulties_json, source_refs_json, content_revision_id, status,
                 created_at, updated_at)
               VALUES ('u1','doc','单元','摘要','[]','[]','[{"chunkId":"chunk"}]','rev-1',
                       'active','t','t')"""
        )
        for index, stem in enumerate(STEMS):
            conn.execute(
                """INSERT INTO questions (id, learning_unit_id, type, interaction_mode, stem,
                     answer, options_json, correct_answers_json, distractors_json, created_at)
                   VALUES (?, 'u1','judgment','choice', ?, '正确',
                           '[{"key":"true","text":"正确"},{"key":"false","text":"错误"}]',
                           '["true"]','[]','t')""",
                (f"q{index}", stem),
            )
        # A day-1 pass and a day-2 changed-context review pass, exactly what an
        # old build wrote: unit identity, no objective column existed yet.
        for index, (question_id, created_at) in enumerate(
            (("q0", DAY_1.isoformat()), ("q1", DAY_2.isoformat()))
        ):
            conn.execute(
                """INSERT INTO answer_attempts (id, question_id, interaction_mode, user_answer,
                     answer_payload_json, result, missing_points_json, created_at,
                     observation_context_json)
                   VALUES (?, ?, 'choice', '正确', '{}', 'correct', '[]', ?, ?)""",
                (
                    f"attempt{index}",
                    question_id,
                    created_at,
                    json.dumps(
                        {
                            "rawSubmission": {
                                "answer": "正确",
                                "answerPayload": {},
                                "action": "answer",
                            }
                        }
                    ),
                ),
            )
            conn.execute(
                """INSERT INTO answer_attempt_idempotency
                   (question_id, idempotency_key, request_fingerprint, attempt_id, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    question_id,
                    f"legacy-{index}",
                    submission_fingerprint("正确", {}),
                    f"attempt{index}",
                    created_at,
                ),
            )
        conn.execute(
            """INSERT INTO fsrs_cards (id, learning_unit_id, model_version, params_hash,
                 rating_map_version, state, due_at, last_review_at, difficulty, stability,
                 stability_fast, review_count, created_at, updated_at)
               VALUES ('release:u1','u1','fsrs-7','params','again-hard-good-easy-v1','review',
                       ?, ?, 5.0, 3.0, 3.0, 1, 't', 't')""",
            (DAY_2.isoformat(), DAY_1.isoformat()),
        )
        conn.execute(
            """INSERT INTO release_review_attempts (attempt_id, card_id, counts_toward_daily_limit)
               VALUES ('attempt1','release:u1',1)"""
        )
        # A second unit that stays consolidating, so it is still queued afterwards.
        conn.execute(
            """INSERT INTO learning_units (id, document_id, title, summary, key_points_json,
                 difficulties_json, source_refs_json, content_revision_id, status,
                 created_at, updated_at)
               VALUES ('u2','doc','单元二','摘要','[]','[]','[{"chunkId":"chunk"}]','rev-1',
                       'active','t','t')"""
        )
        conn.execute(
            """INSERT INTO questions (id, learning_unit_id, type, interaction_mode, stem,
                 answer, options_json, correct_answers_json, distractors_json, created_at)
               VALUES ('q2','u2','judgment','choice', ?, '正确',
                       '[{"key":"true","text":"正确"},{"key":"false","text":"错误"}]',
                       '["true"]','[]','t')""",
            (STEMS[0],),
        )
        conn.execute(
            """INSERT INTO answer_attempts (id, question_id, interaction_mode, user_answer,
                 answer_payload_json, result, missing_points_json, created_at)
               VALUES ('attempt2','q2','choice','正确','{}','correct','[]', ?)""",
            (DAY_1.isoformat(),),
        )
        conn.execute(
            """INSERT INTO fsrs_cards (id, learning_unit_id, model_version, params_hash,
                 rating_map_version, state, due_at, last_review_at, difficulty, stability,
                 stability_fast, review_count, created_at, updated_at)
               VALUES ('release:u2','u2','fsrs-7','params','again-hard-good-easy-v1','review',
                       ?, ?, 5.0, 3.0, 3.0, 1, 't', 't')""",
            (DAY_2.isoformat(), DAY_1.isoformat()),
        )
        old_card = dict(
            conn.execute("SELECT * FROM fsrs_cards WHERE id = 'release:u2'").fetchone()
        )
        old_columns = [
            str(row["name"]) for row in conn.execute("PRAGMA table_info(fsrs_cards)")
        ]
    # The projection only reads old columns, so a pre-0289 database can be read.
    release_before = asdict(release_projection_service.read_unit_release("u1", db_path=path))
    assert release_before["state"] == "released"
    assert release_before["conditions"]["cross_day_independent_passes"] == 1

    database.init_database(path)

    with closing(database.get_connection(path)) as conn:
        migrated = dict(conn.execute("SELECT * FROM fsrs_cards WHERE id = 'release:u2'").fetchone())
        for name in old_columns:
            assert migrated[name] == old_card[name], name
        assert migrated["objective_version_id"] is None, "no identity is invented"
    release_after = asdict(release_projection_service.read_unit_release("u1", db_path=path))
    assert release_after == release_before

    item = next(
        item for item in queue_at(path, DAY_2 + timedelta(hours=1)).items
        if item.card_id == "release:u2"
    )
    # Every queue field an old build presented is unchanged.
    assert item.target_kind == "unit"
    assert item.learning_unit_id == old_card["learning_unit_id"]
    assert item.unit_title == "单元二"
    assert item.due_at == old_card["due_at"]
    assert item.coverage is None, "a unit target makes no coverage claim"


# ---------------------------------------------------------------------------
# 3. journey A: a material-free Objective is reviewed across UTC days
# ---------------------------------------------------------------------------


def test_material_free_objective_is_scheduled_and_reviewed_across_days(db):
    ov, question = material_free_question(db)
    assert question.learning_unit_id is None

    # Day 1, in session: an independent pass creates the Objective-identity card.
    first = answer_at(db, question.id, FROZEN_TEXT, DAY_1)
    assert first is not None and first.result == "correct"
    card = card_of(db, f"release:objective:{ov['id']}")
    assert card is not None
    assert (card["objective_version_id"], card["learning_unit_id"]) == (ov["id"], None)
    assert card["review_count"] == 1
    due = datetime.fromisoformat(str(card["due_at"]))
    assert due > DAY_1

    # Not presented before it is due; presented once it is, with #286's conclusion.
    assert [item.card_id for item in queue_at(db, DAY_1).items] == []
    when = due + timedelta(minutes=1)
    day_n = queue_at(db, when)
    assert [item.card_id for item in day_n.items] == [f"release:objective:{ov['id']}"]
    item = day_n.items[0]
    assert item.target_kind == "objective"
    assert item.learning_unit_id is None
    assert item.objective_version_id == ov["id"]
    profile = evidence_aggregation_service.read_claim_profile(
        db_path=db, objective_version_id=ov["id"]
    )
    assert item.coverage == profile, "the queue presents #286's profile verbatim"
    assert item.coverage["coverageStatus"] == "observed"
    assert item.coverage["supportingAttemptIds"] == [first.attempt_id]

    # A later UTC day, independent: the same card is answered again.
    assert when.astimezone(UTC).date() > DAY_1.date()
    second = answer_at(
        db, question.id, FROZEN_TEXT, when,
        review_card_id=f"release:objective:{ov['id']}",
        expected_review_due_at=str(card["due_at"]),
    )
    assert second is not None and second.result == "correct"
    rated = card_of(db, f"release:objective:{ov['id']}")
    assert rated["review_count"] == 2
    assert datetime.fromisoformat(str(rated["due_at"])) > when
    assert rated["last_review_at"] == when.isoformat()

    # Two UTC days of evidence, and still no fabricated unit release state.
    profile_after = evidence_aggregation_service.read_claim_profile(
        db_path=db, objective_version_id=ov["id"]
    )
    assert sorted(profile_after["supportingAttemptIds"]) == sorted(
        [first.attempt_id, second.attempt_id]
    )
    with closing(database.get_connection(db)) as conn:
        units = [row[0] for row in conn.execute("SELECT id FROM learning_units ORDER BY id")]
    releases = release_projection_service.read_units_release(units, db_path=db)
    assert {release.state for release in releases.values()} == {"not_started"}


def test_the_utc_day_boundary_governs_the_daily_review_limit(db):
    """The one-a-day limit resets at UTC midnight, not at a local one."""
    due = DAY_1 + timedelta(hours=1)
    with closing(database.get_connection(db)) as conn, conn:
        for index, unit_id in enumerate(("d1-u1", "d1-u2", "d2-u1", "d2-u2")):
            conn.execute(
                """INSERT INTO fsrs_cards (id, learning_unit_id, model_version, params_hash,
                     rating_map_version, state, due_at, last_review_at, difficulty, stability,
                     stability_fast, review_count, created_at, updated_at)
                   VALUES (?, ?, 'fsrs-7', 'params', 'again-hard-good-easy-v1', 'review', ?, ?,
                           5.0, 3.0, 3.0, 1, 't', 't')""",
                (f"release:{unit_id}", unit_id, (due + timedelta(minutes=index)).isoformat(),
                 DAY_1.isoformat()),
            )

    # One counted review of d1-u1 near the end of that UTC day.
    question_ids = seed_unit_questions(db, "d1-u1")
    answer_at(db, question_ids[0], "正确", DAY_1)
    late = due.replace(hour=23, minute=59)
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute(
            """INSERT INTO release_review_attempts (attempt_id, card_id, counts_toward_daily_limit)
               SELECT id, ?, 1 FROM answer_attempts WHERE question_id = ?""",
            ("release:d1-u1", question_ids[0]),
        )
        conn.execute(
            "UPDATE answer_attempts SET created_at = ? WHERE question_id = ?",
            (late.isoformat(), question_ids[0]),
        )
    midnight = (late + timedelta(minutes=2)).replace(hour=0, minute=1)

    same_day = release_projection_service.read_today_reviews(db_path=db, now=late, limit=2)
    assert "release:d1-u1" not in [item.card_id for item in same_day.items]
    assert len(same_day.items) == 1, "capacity is 2 minus the target reviewed today"
    assert same_day.deferred_reason == "daily_limit"

    next_day = release_projection_service.read_today_reviews(db_path=db, now=midnight, limit=2)
    assert len(next_day.items) == 2, "UTC midnight returns the counted slot"
    # The same target is queued again because the counted slot belongs to the
    # previous UTC day, not because its due time moved.
    assert "release:d1-u1" in [item.card_id for item in next_day.items]


def test_the_daily_limit_counts_an_objective_target_once_per_utc_day(db):
    """The counted key is the review target, so an Objective target counts once."""
    ov, question = material_free_question(db)
    answer_at(db, question.id, FROZEN_TEXT, DAY_1)
    card = card_of(db, f"release:objective:{ov['id']}")
    noon = DAY_1.replace(hour=12)
    forced = due_card(db, f"release:objective:{ov['id']}", noon - timedelta(minutes=1))
    answer_at(
        db, question.id, FROZEN_TEXT, noon,
        review_card_id=f"release:objective:{ov['id']}",
        expected_review_due_at=forced,
    )
    day_start = noon.replace(hour=0, minute=0, second=0, microsecond=0)
    with closing(database.get_connection(db)) as conn:
        assert fsrs_repository.reviewed_release_targets_since(
            conn, day_start.isoformat(), noon.isoformat()
        ) == {f"objective:{ov['id']}"}

    # Still due later the same UTC day: the target is already counted, so it stays out.
    due_card(db, f"release:objective:{ov['id']}", noon)
    same_day = queue_at(db, noon + timedelta(hours=1))
    assert same_day.items == []
    assert same_day.remaining_today == 0
    # Next UTC day the counted slot is free again, so the same target is presented.
    due_card(db, f"release:objective:{ov['id']}", noon)
    next_day = queue_at(db, (noon + timedelta(days=1)).replace(hour=0, minute=1))
    assert [item.objective_version_id for item in next_day.items] == [ov["id"]]


# ---------------------------------------------------------------------------
# 4. journey B: material + multi-source Objective, coverage passed through
# ---------------------------------------------------------------------------


def test_multi_source_card_presents_the_coverage_conclusion_verbatim(db):
    ov = multi_source_objective(db)
    due_at = objective_card(db, ov["id"], DAY_1)
    profile = evidence_aggregation_service.read_claim_profile(
        db_path=db, objective_version_id=ov["id"]
    )
    assert profile["claimScope"]["taskScope"] == "whole_grounded_text_material_set"
    assert profile["coverageStatus"] == "unobserved"

    items = queue_at(db, datetime.fromisoformat(due_at) + timedelta(minutes=1)).items
    assert [item.objective_version_id for item in items] == [ov["id"]]
    assert items[0].coverage == profile
    # "unobserved" is what the queue shows; this module adds no verdict.
    assert items[0].coverage["relevantUnobserved"] is True
    assert items[0].coverage["supported"] is False


def test_a_moved_source_revision_reaches_the_queue_as_unknown(db):
    ov = multi_source_objective(db)
    due_at = objective_card(db, ov["id"], DAY_1)
    before = queue_at(db, datetime.fromisoformat(due_at) + timedelta(minutes=1)).items[0]
    assert before.coverage["coverageStatus"] == "unobserved"

    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE documents SET current_content_revision_id = 'r9' WHERE id = 'd2'")

    after = queue_at(db, datetime.fromisoformat(due_at) + timedelta(minutes=1)).items[0]
    assert after.coverage["coverageStatus"] == "unknown"
    assert after.coverage["coverageReasonCodes"] == ["material_set_source_revision_stale"]
    assert after.coverage["requiredDimensions"] is None
    assert after.coverage["unobservedDimensions"] is None
    assert after.coverage["relevantUnobserved"] is None
    assert (after.coverage["supported"], after.coverage["contested"]) == (False, False)
    # Stale/unknown never becomes a claim that the target was passed.
    assert after.coverage["claimScope"] == before.coverage["claimScope"]


def test_replacing_the_aggregation_output_changes_the_queue(db, monkeypatch):
    """Red test: no second stale rule lives here, so #286's answer is the answer."""
    ov = multi_source_objective(db)
    due_at = objective_card(db, ov["id"], DAY_1)
    sentinel = {
        "objectiveVersionId": ov["id"],
        "coverageStatus": "replaced_by_286",
        "coverageReasonCodes": ["sentinel"],
        "claimScope": {"taskScope": "sentinel_scope"},
        "supported": False,
        "contested": False,
        "requiredDimensions": None,
        "unobservedDimensions": None,
        "relevantUnobserved": None,
        "limitations": [],
        "supportingAttemptIds": [],
        "counterAttemptIds": [],
        "unjudgeableRecords": [],
        "excludedRecords": [],
    }
    monkeypatch.setattr(
        evidence_aggregation_service, "claim_profile_in_connection",
        lambda _conn, *, objective_version_id: sentinel,
    )
    item = queue_at(db, datetime.fromisoformat(due_at) + timedelta(minutes=1)).items[0]
    assert item.coverage == sentinel
    # The ranking reads that same status, so it changes with it.
    assert release_projection_service._target_priority(
        fsrs_card_service.review_target(card_of(db, item.card_id)), sentinel, None
    ) == 0


def test_the_multi_source_journey_releases_the_unit_across_days_without_inventing_a_pass(db):
    question_ids = seed_unit_questions(db, "d1-u1")
    ov = multi_source_objective(db)
    due_at = objective_card(db, ov["id"], DAY_1)

    # Day 1: an in-session independent pass on the unit consolidates it.
    answer_at(db, question_ids[0], "正确", DAY_1)
    assert release_projection_service.read_unit_release(
        "d1-u1", db_path=db
    ).state == "consolidating"

    # Day 2: an independent pass in a changed context releases the unit.
    card = card_of(db, "release:d1-u1")
    due = datetime.fromisoformat(str(card["due_at"]))
    when = max(DAY_2, due + timedelta(minutes=1))
    answer_at(
        db, question_ids[1], "正确", when,
        review_card_id="release:d1-u1", expected_review_due_at=str(card["due_at"]),
    )
    release = release_projection_service.read_unit_release("d1-u1", db_path=db)
    assert release.state == "released"
    assert release.conditions.cross_day_independent_passes == 1

    # The Objective-level conclusion is #286's, and it never asserts a cross-day pass.
    profile = evidence_aggregation_service.read_claim_profile(
        db_path=db, objective_version_id=ov["id"]
    )
    assert profile["coverageStatus"] == "unobserved"
    assert profile["relevantUnobserved"] is True
    item = next(
        item for item in queue_at(db, when).items
        if item.objective_version_id == ov["id"]
    )
    assert item.coverage == profile


# ---------------------------------------------------------------------------
# 5. the write guard uses the same target
# ---------------------------------------------------------------------------


def test_the_due_card_guard_accepts_only_the_questions_of_its_target(db):
    ov, question = material_free_question(db)
    answer_at(db, question.id, FROZEN_TEXT, DAY_1)
    card = card_of(db, f"release:objective:{ov['id']}")
    with closing(database.get_connection(db)) as conn:
        assert release_projection_service.review_card_eligible_in_connection(
            conn, f"release:objective:{ov['id']}", None,
            question_objective_version_id=ov["id"],
            expected_due_at=str(card["due_at"]),
            now=datetime.fromisoformat(str(card["due_at"])) + timedelta(minutes=1),
        )
        # A Question of another target, or a Unit target, is refused.
        assert not release_projection_service.review_card_eligible_in_connection(
            conn, f"release:objective:{ov['id']}", None,
            question_objective_version_id="ov-other",
            expected_due_at=str(card["due_at"]),
            now=datetime.fromisoformat(str(card["due_at"])) + timedelta(minutes=1),
        )
        assert not release_projection_service.review_card_eligible_in_connection(
            conn, f"release:objective:{ov['id']}", "d1-u1",
            expected_due_at=str(card["due_at"]),
            now=datetime.fromisoformat(str(card["due_at"])) + timedelta(minutes=1),
        )
        # A stale due_at from the client is refused too.
        assert not release_projection_service.review_card_eligible_in_connection(
            conn, f"release:objective:{ov['id']}", None,
            question_objective_version_id=ov["id"],
            expected_due_at="1999-01-01T00:00:00+00:00",
            now=datetime.fromisoformat(str(card["due_at"])) + timedelta(minutes=1),
        )


def test_a_material_bound_objective_card_answers_its_own_unit_question(db):
    """D-12: the submit guard compares identities by the same rule the read uses.

    A Question of a material-bound Objective names both that Objective version and
    its LearningUnit. The card schedules the Objective version, so
    ``ReviewTarget.matches`` is what decides the pair — the submit path must not
    fall back to a second, narrower comparison of ``learning_unit_id``.
    """
    ov = typed_objective(db)
    question = instruments.generate_questions_for_objective(
        ov["id"], "d1-u1", db_path=db
    )[0]
    question_service.save_questions([question], db_path=db)
    due = objective_card(db, ov["id"], DAY_1)
    when = datetime.fromisoformat(due) + timedelta(minutes=1)

    # The read guard accepts the pair: the Question names the card's target.
    with closing(database.get_connection(db)) as conn:
        assert release_projection_service.review_card_eligible_in_connection(
            conn, f"release:objective:{ov['id']}", "d1-u1",
            question_objective_version_id=ov["id"],
            expected_due_at=due, now=when,
        )

    submitted = answer_at(
        db, question.id, str(question.answer), when,
        review_card_id=f"release:objective:{ov['id']}", expected_review_due_at=due,
    )
    assert submitted is not None and submitted.result == "correct"
    assert card_of(db, f"release:objective:{ov['id']}")["review_count"] == 2
