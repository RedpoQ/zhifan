"""Cross-projection consistency: one committed Attempt, two read models, one answer.

``read_evidence_ledger`` (Slice 2A) and ``read_claim_profile`` (Slice 2B) are
separate read models over the same committed Attempts. Each had its own tests;
nothing asserted that they agree about the same Attempt. A profile that silently
drops a ledger record, or counts one Attempt in two buckets, is a
business-correctness defect every per-projection test stays green on.

Every assertion below is set-theoretic over the two outputs. No contribution is
recomputed and no aggregation rule is repeated: a second copy of the rule in a
test would hide the divergence instead of catching it.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from app.services import instrument_objective_service as instruments, question_service
from app.services.evidence_aggregation_service import read_claim_profile
from app.services.evidence_interpretation_service import read_evidence_ledger
from app.services.retrieval_contract import INTERPRETATION_VERSION
from tests.historical_performance import seed_historical_performance
from tests.support.database_bytes import checkpointed_bytes
from tests.test_evidence_interpretation import typed_objective
from tests.test_goal_objective_model import candidate, db

BUCKETS = (
    ("supportingAttemptIds", "supporting"),
    ("counterAttemptIds", "counter"),
    ("unjudgeableRecords", "unjudgeable"),
    ("excludedRecords", "excluded"),
)


def partition(profile: dict) -> dict[str, str]:
    """Map every Attempt the profile mentions to the bucket that holds it."""
    seen: dict[str, str] = {}
    for key, contribution in BUCKETS:
        for entry in profile[key]:
            attempt_id = entry if isinstance(entry, str) else entry["attemptId"]
            assert attempt_id not in seen, (
                f"Attempt {attempt_id} appears in both {seen.get(attempt_id)} and {contribution}"
            )
            assert isinstance(entry, str) or entry["contribution"] == contribution, (
                f"Attempt {attempt_id} sits in {key} but declares {entry['contribution']}"
            )
            seen[attempt_id] = contribution
    return seen


def mixed_history(path: Path, ov: dict) -> dict[str, str]:
    """One supporting, one countering and one declared skip against one Objective."""
    question = instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=path)[0]
    question_service.save_questions([question], db_path=path)
    written = {}
    for contribution, response, action in (
        ("supporting", question.answer, "answer"),
        ("counter", "无关答案", "answer"),
        ("excluded", "", "skip"),
    ):
        submitted = seed_historical_performance(
            question.id, response, action=action, db_path=path,
        )
        written[submitted.attempt_id] = contribution
    return written


def ledger_contributions(path: Path, ov: dict) -> dict[str, str]:
    return {
        record["attemptId"]: record["contribution"]
        for record in read_evidence_ledger(db_path=path, objective_version_id=ov["id"])
        if record["interpretationVersion"] == INTERPRETATION_VERSION
    }


def test_profile_partitions_exactly_the_ledger_it_was_built_from(db):
    ov = typed_objective(db)
    written = mixed_history(db, ov)
    assert set(written.values()) == {"supporting", "counter", "excluded"}

    profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    assert partition(profile) == written
    assert set(written) == set(ledger_contributions(db, ov))


def test_every_ledger_record_lands_in_a_bucket_and_none_lands_twice(db):
    """No silent drop: the ledger and the profile describe the same Attempt set."""
    ov = typed_objective(db)
    mixed_history(db, ov)

    ledger = ledger_contributions(db, ov)
    profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    assert set(partition(profile)) == set(ledger)
    assert partition(profile) == ledger


def test_profile_flags_agree_with_the_buckets_it_reports(db):
    ov = typed_objective(db)
    mixed_history(db, ov)

    profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    assert profile["supported"] is bool(profile["supportingAttemptIds"])
    assert profile["contested"] is bool(profile["counterAttemptIds"])


def test_judgeable_records_carry_the_profile_scope(db):
    ov = typed_objective(db)
    mixed_history(db, ov)

    profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    assert profile["claimScope"] is not None
    for record in read_evidence_ledger(db_path=db, objective_version_id=ov["id"]):
        if record["contribution"] in {"supporting", "counter"}:
            assert record["claimScope"] == profile["claimScope"]


def test_reading_both_projections_twice_is_stable_and_writes_nothing(db):
    ov = typed_objective(db)
    mixed_history(db, ov)

    before = checkpointed_bytes(db)
    first = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    first_ledger = read_evidence_ledger(db_path=db, objective_version_id=ov["id"])
    second = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    second_ledger = read_evidence_ledger(db_path=db, objective_version_id=ov["id"])
    assert checkpointed_bytes(db) == before
    assert first == second
    assert first_ledger == second_ledger


def test_a_second_objective_version_does_not_shift_the_first_partition(db):
    first = typed_objective(db)
    first_written = mixed_history(db, first)
    second = typed_objective(db, replace(candidate(), content_text="资料中定义的另一个表述"))
    assert second["id"] != first["id"]
    second_written = mixed_history(db, second)
    assert set(first_written).isdisjoint(second_written)

    assert partition(read_claim_profile(db_path=db, objective_version_id=first["id"])) == first_written
    assert partition(read_claim_profile(db_path=db, objective_version_id=second["id"])) == second_written
    assert ledger_contributions(db, first) == first_written
    assert ledger_contributions(db, second) == second_written


def test_an_unsealed_or_missing_version_is_an_error_in_both_projections(db):
    ov = typed_objective(db)
    mixed_history(db, ov)
    missing = "objective-version-that-does-not-exist"
    with pytest.raises(ValueError):
        read_claim_profile(db_path=db, objective_version_id=missing)
    assert read_evidence_ledger(db_path=db, objective_version_id=missing) == []


def test_partition_rejects_a_record_that_sits_in_two_buckets():
    """Negative control: the invariant is not vacuous."""
    duplicated = {
        "supportingAttemptIds": ["a1"], "counterAttemptIds": ["a1"],
        "unjudgeableRecords": [], "excludedRecords": [],
    }
    with pytest.raises(AssertionError):
        partition(duplicated)


def test_partition_rejects_a_bucket_that_disagrees_with_its_contribution():
    """Negative control: a record filed under the wrong bucket is caught."""
    misfiled = {
        "supportingAttemptIds": [{"attemptId": "a1", "contribution": "counter"}],
        "counterAttemptIds": [], "unjudgeableRecords": [], "excludedRecords": [],
    }
    with pytest.raises(AssertionError):
        partition(misfiled)
