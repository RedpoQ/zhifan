"""Read-side contract for frozen instrument snapshots."""
from __future__ import annotations

import json

import pytest

from app.models.instrument_snapshot import read_instrument_snapshot
from app.services.due_review_submission import (
    due_review_variant_matches_card,
    is_due_review_variant_question,
)
from app.services.recall_service import RecallError, delivery
from app.storage.history import is_self_checked_task, is_source_bound_recall


@pytest.mark.parametrize("raw,state", [
    (None, "missing"),
    ("", "missing"),
    ("{bad", "malformed"),
    ("[]", "malformed"),
    ("null", "malformed"),
    ("42", "malformed"),
    ('{"id": "instrument:q1:v2"}', "ok"),
    ({"id": "instrument:q1:v2"}, "ok"),
])
def test_read_instrument_snapshot_states(raw, state):
    snapshot = read_instrument_snapshot(raw)
    assert snapshot.state == state
    assert snapshot.ok is (state == "ok")


@pytest.mark.parametrize("snapshot,expected", [
    ({"generation": {"path": "source_bound_recall_v1"}}, "source_bound_recall_v1"),
    ({"generation": json.dumps({"path": "grounded_ai_learning_v1"})}, "grounded_ai_learning_v1"),
    ({"generation": {"path": ""}}, None),
    ({"generation": {"path": 3}}, None),
    ({"generation": "not-json"}, None),
    ({"generation": []}, None),
    ({}, None),
])
def test_generation_path_is_typed(snapshot, expected):
    read = read_instrument_snapshot(json.dumps(snapshot))
    assert read.generation_path == expected


def test_question_generation_flags_ignore_damaged_snapshots():
    for raw in ("{bad", "[]", "null", json.dumps({"generation": "broken"})):
        row = {"id": "q1", "instrument_snapshot_json": raw}
        assert is_source_bound_recall(row) is False
        assert is_self_checked_task(row) is False
    valid = {"id": "q1", "instrument_snapshot_json": json.dumps({
        "generation": {"path": "source_bound_recall_v1", "version": "source_bound_recall_v1"},
    })}
    assert is_source_bound_recall(valid) is True
    assert is_self_checked_task(valid) is True


@pytest.mark.parametrize("snapshot", [
    None,
    "{bad",
    "[]",
    json.dumps({}),
    json.dumps({"id": "instrument:q1:v2", "documentId": "d1", "contentRevisionId": "r1",
                "generation": {"path": "source_bound_recall_v1"}, "delivery": {"stem": "复述"}}),
    json.dumps({"id": "instrument:q1:v2", "learningUnitId": "u1", "documentId": "d1",
                "contentRevisionId": "r1", "generation": {"path": "source_bound_recall_v1"},
                "delivery": {}}),
    json.dumps({"id": "instrument:q1:v2", "learningUnitId": "u1", "documentId": "d1",
                "contentRevisionId": "r1", "generation": {}, "delivery": {"stem": "复述"}}),
    json.dumps({"id": "instrument:q1:v2", "learningUnitId": "u1", "documentId": "d1",
                "contentRevisionId": "r1", "generation": {"path": ""}, "delivery": {"stem": "复述"}}),
    json.dumps({"id": "instrument:q1:v2", "learningUnitId": "u1", "documentId": "d1",
                "contentRevisionId": "r1", "generation": {"path": "source_bound_recall_v1"},
                "delivery": {"stem": "   "}}),
])
def test_delivery_rejects_unusable_snapshot_with_contract_error(snapshot):
    question = {"id": "q1", "instrument_snapshot_json": snapshot}
    with pytest.raises(RecallError) as raised:
        delivery(question)
    assert raised.value.code == "RECALL_SNAPSHOT_UNAVAILABLE"


def test_delivery_reads_valid_snapshot_shape():
    snapshot = {
        "id": "instrument:q1:v2",
        "learningUnitId": "u1",
        "documentId": "d1",
        "contentRevisionId": "r1",
        "generation": {"path": "source_bound_recall_v1", "version": "source_bound_recall_v1", "source": "capture"},
        "delivery": {"stem": "不看原文，用自己的话复述。"},
    }
    question = {"id": "q1", "instrument_snapshot_json": json.dumps(snapshot)}
    assert delivery(question) == {
        "questionId": "q1",
        "learningUnitId": "u1",
        "documentId": "d1",
        "contentRevisionId": "r1",
        "instrumentSnapshotId": "instrument:q1:v2",
        "generationPath": "source_bound_recall_v1",
        "generationProvenance": {"source": "capture"},
        "stem": "不看原文，用自己的话复述。",
        "interactionMode": "text",
    }


@pytest.mark.parametrize("raw", [None, "{bad", "[]", json.dumps({"generation": "broken"})])
def test_due_review_helpers_ignore_damaged_snapshots(raw):
    row = {"id": "q1", "instrument_snapshot_json": raw}
    assert is_due_review_variant_question(row) is False
    assert due_review_variant_matches_card(row, "card-1", "2026-12-19T00:00:00+00:00") is True
