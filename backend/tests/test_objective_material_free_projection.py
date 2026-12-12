"""0285: the read projection of an Objective with no material source.

Behaviour contract: the Objective read projection says "no material source"
through the grounding snapshot and through ``freshness.overall = "not_applicable"``,
and every existing field of a material Objective's projection is unchanged.
"""
from __future__ import annotations

import pytest

from app.services import goal_objective_service as service
from tests.test_goal_objective_model import candidate, db, objective  # noqa: F401

PROJECTION_KEYS = {
    "id", "objective_id", "version_no", "action_text", "content_text", "condition_json",
    "criterion_json", "construct_family", "grounding_snapshot_json", "created_at", "sealed_at",
    "grounding", "learningUnitBindings", "freshness",
}


def no_material_objective(path):
    return service.create_objective_version(
        service.prepare_objective(
            action_text="回忆", content_text="三个必要条件",
            condition={"sourceAccess": "closed"}, criterion={"required": ["三个必要条件"]},
            sources=(),
        ),
        db_path=path,
    )


def test_material_free_objective_projection_shows_no_material_source(db):
    version = no_material_objective(db)
    projection = service.read_objective_version(db_path=db, version_id=version["id"])
    assert set(projection) == PROJECTION_KEYS
    assert projection["sealed_at"] is not None
    assert projection["grounding"]["sourceMode"] == "no_material"
    assert projection["grounding"]["sources"] == []
    assert projection["learningUnitBindings"] == []
    assert projection["freshness"] == {"sources": [], "overall": "not_applicable"}


def test_material_objective_projection_is_unchanged(db):
    version = objective(db)
    projection = service.read_objective_version(db_path=db, version_id=version["id"])
    assert set(projection) == PROJECTION_KEYS
    assert "sourceMode" not in projection["grounding"]
    assert len(projection["grounding"]["sources"]) == 1
    assert projection["freshness"]["overall"] == "current"
    assert [
        {key: binding[key] for key in ("document_id", "content_revision_id", "learning_unit_id")}
        for binding in projection["learningUnitBindings"]
    ] == [{"document_id": "d1", "content_revision_id": "r1", "learning_unit_id": "d1-u1"}]
    assert service.read_objective_version(db_path=db, version_id="missing") is None


def test_material_free_objective_joins_a_goal_by_version_identity(db):
    version = no_material_objective(db)
    material = service.create_objective_version(candidate(), db_path=db)
    # A material version is still never covered by an empty scope: that would seal
    # a Goal claiming no document while binding material from one (#285).
    with pytest.raises(ValueError) as refusal:
        service.create_goal_version(
            db_path=db, outcome_text="在考试中回忆核心定义", mode="exam",
            scope={"documentIds": []}, objective_version_ids=(material["id"],),
        )
    assert str(refusal.value) == "Objective material is outside the Goal scope"
    # A material-free version names no document (#719): the edge identity is the
    # exact version, not a material, so the empty scope is the true answer.
    goal = service.create_goal_version(
        db_path=db, outcome_text="在考试中回忆核心定义", mode="exam",
        scope={"documentIds": []}, objective_version_ids=(version["id"],),
    )
    assert [binding["objective_version_id"] for binding in
            service.read_goal_version(db_path=db, version_id=goal["id"])["objectiveBindings"]] == [
        version["id"],
    ]
