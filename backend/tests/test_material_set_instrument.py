"""#286 P3: a multi-source Objective compiles one bounded material set.

Behaviour contract: a material Objective whose frozen grounding spans several
LearningUnits compiles a ``material_set_v1`` Instrument over the whole bounded
material set, keeps every source's own identity in ``materialScope``, and declares
only the ``material_set_contract`` dimension. No single-LU delivery is fabricated
for it, and when any source revision moves the coverage is stale/unknown instead
of reusing the old evidence for a new conclusion.
"""
from __future__ import annotations

import json
from contextlib import closing

import pytest

from app.services import deterministic_policy_service as policy
from app.services import goal_objective_service as objectives
from app.services import instrument_objective_service as instruments
from app.services.evidence_aggregation_service import (
    read_claim_profile,
)
from app.services.retrieval_contract import (
    APP_CONDITION, MAX_CRITERION_TEXT_CHARS, retrieval_task,
)
from app.storage import database
from tests.test_deterministic_policy import make_basis, selected, target_candidate  # noqa: F401
from tests.test_evidence_interpretation import criterion
from tests.test_goal_objective_model import db  # noqa: F401 - shared fixture

SOURCES = (("d1", "r1", "d1-u1", "d1-c1"), ("d2", "r2", "d2-u1", "d2-c1"))


def material_texts(path):
    with closing(database.get_connection(path)) as conn:
        return {
            unit: conn.execute("SELECT content FROM chunks WHERE id = ?", (chunk,)).fetchone()[0]
            for _, _, unit, chunk in SOURCES
        }


def multi_source_objective(path, *, criterion_value=None):
    texts = material_texts(path)
    joined = "\n".join(texts[unit] for _, _, unit, _ in SOURCES)
    prepared = objectives.prepare_objective(
        action_text="回忆并写出", content_text="跨资料综合",
        condition=APP_CONDITION,
        criterion=criterion_value or criterion(joined),
        sources=tuple(
            objectives.GroundingSelection(document, revision, unit, (chunk,))
            for document, revision, unit, chunk in SOURCES
        ),
    )
    return objectives.create_objective_version(prepared, db_path=path)


def test_multi_source_objective_compiles_one_bounded_material_set(db):
    ov = multi_source_objective(db)
    task = retrieval_task(dict(ov))
    assert task["taskScope"] == "whole_grounded_text_material_set"
    assert [(s["learningUnitId"], s["documentId"], s["contentRevisionId"], s["chunkId"])
            for s in task["materialScope"]] == [
                (unit, document, revision, chunk) for document, revision, unit, chunk in SOURCES]
    texts = material_texts(db)
    assert task["criterion"]["requiredElements"][0]["acceptedTexts"] == [
        "\n".join(texts[unit] for _, _, unit, _ in SOURCES)
    ]


def test_material_set_coverage_declares_only_its_own_dimension(db):
    ov = multi_source_objective(db)
    profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    assert profile["claimScope"]["taskScope"] == "whole_grounded_text_material_set"
    assert profile["requiredDimensions"] == ["material_set_contract"]
    assert profile["unobservedDimensions"] == ["material_set_contract"]
    assert profile["relevantUnobserved"] is True
    assert profile["coverageStatus"] == "unobserved"
    assert profile["coverageReasonCodes"] == []
    assert "material_set_contract_observation_only" in profile["limitations"]
    assert profile["supported"] is False and profile["contested"] is False


def test_any_source_revision_change_makes_the_coverage_stale(db):
    ov = multi_source_objective(db)
    before = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE documents SET current_content_revision_id = 'r3' WHERE id = 'd2'")
    after = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    # The frozen contract is still readable, but it no longer supplies a
    # conclusion: nothing from the old evidence may be reused automatically.
    assert after["claimScope"] == before["claimScope"]
    assert after["coverageStatus"] == "unknown"
    assert after["coverageReasonCodes"] == ["material_set_source_revision_stale"]
    assert after["requiredDimensions"] is None
    assert after["unobservedDimensions"] is None
    assert after["relevantUnobserved"] is None
    assert (after["supported"], after["contested"]) == (False, False)


def test_material_set_generation_is_not_executable(db):
    ov = multi_source_objective(db)
    with pytest.raises(ValueError, match="not executable"):
        instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db)
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0


def test_a_single_unit_multi_chunk_objective_stays_whole_contract(db):
    texts = material_texts(db)
    with closing(database.get_connection(db)) as conn, conn:
        second = conn.execute("SELECT content FROM chunks WHERE id = 'd1-c2'").fetchone()[0]
        refs = json.loads(conn.execute(
            "SELECT source_refs_json FROM learning_units WHERE id = 'd1-u1'").fetchone()[0])
        refs.append({"chunkId": "d1-c2", "page": 2, "excerpt": second})
        conn.execute("UPDATE learning_units SET source_refs_json = ? WHERE id = 'd1-u1'",
                     (json.dumps(refs),))
    joined = texts["d1-u1"] + "\n" + second
    prepared = objectives.prepare_objective(
        action_text="回忆并写出", content_text="单元完整文本",
        condition=APP_CONDITION, criterion=criterion(joined),
        sources=(objectives.GroundingSelection("d1", "r1", "d1-u1", ("d1-c1", "d1-c2")),),
    )
    ov = objectives.create_objective_version(prepared, db_path=db)
    assert retrieval_task(dict(ov))["taskScope"] == "whole_grounded_text_single_lu"
    assert read_claim_profile(db_path=db, objective_version_id=ov["id"])[
        "requiredDimensions"] == ["whole_contract"]


def test_material_set_is_bounded_not_truncated():
    oversized = "x" * (MAX_CRITERION_TEXT_CHARS + 1)
    objective = {
        "id": "objective_version_test", "construct_family": "retrieval_access",
        "action_text": "回忆并写出", "content_text": "跨资料综合",
        "condition_json": json.dumps(APP_CONDITION),
        "criterion_json": json.dumps(criterion(oversized)),
        "grounding_snapshot_json": json.dumps({"formatVersion": 1, "sources": [
            {"documentId": "d1", "contentRevisionId": "r1", "learningUnitId": "u1",
             "chunkId": "c1", "pageStart": 1, "text": oversized},
        ]}),
    }
    with pytest.raises(ValueError, match="bounded instrument scope"):
        retrieval_task(objective)


def test_material_set_dimension_abstains_by_name(make_basis):
    _, (ov,), prepared = make_basis("counter")
    profile = prepared["basis"]["objectives"][0]["claimProfile"]
    profile["claimScope"] = {**profile["claimScope"], "taskScope": "whole_grounded_text_material_set"}
    profile["requiredDimensions"] = ["material_set_contract"]
    profile["unobservedDimensions"] = []
    result = policy.evaluate_policy(prepared["basis"])
    candidate = target_candidate(result, ov)
    assert candidate["allocation"] == "DEFER"
    assert result["candidateReasonCodes"][candidate["id"]] == [
        "material_set_contract_not_actionable_under_policy_v1",
    ]
    assert selected(result)["allocation"] == "STOP"
