"""B03 #880: Objective targets are the application activity in the selection."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.services import goal_intent_service, study_selection_service
from tests.test_goal_objective_model import db  # noqa: F401 - shared fixture
from tests.test_review_identity_objective import (
    material_bound_objective,
    objective_card,
)
from tests.test_study_selection import _assert_no_weight_keys

WHEN = datetime(2026, 3, 1, 9, tzinfo=UTC)


def test_exam_selection_prefers_application_when_the_objective_target_is_due(db):
    objective = material_bound_objective(db)
    card_id = f"release:objective:{objective['id']}"
    objective_card(db, objective["id"], WHEN - timedelta(days=1))
    goal = goal_intent_service.create_goal(
        db_path=db,
        name="期末考试",
        goal_kind="exam",
        deadline=(WHEN + timedelta(days=3)).date().isoformat(),
    )

    selection = study_selection_service.read_study_selection(
        db_path=db, now=WHEN, goal_id=goal["id"]
    )

    assert selection["mode"] == "exam_sprint"
    assert selection["choice"] == "application"
    assert selection["items"][0]["activity_kind"] == "application"
    assert selection["items"][0]["card_id"] == card_id
    assert "objective_target_application" in selection["items"][0]["reason_codes"]
    _assert_no_weight_keys(selection)
